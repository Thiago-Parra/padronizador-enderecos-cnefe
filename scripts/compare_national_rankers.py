"""Treina e calibra três ranqueadores com as mesmas partições nacionais."""

import argparse
import json
import subprocess
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from address_standardizer.artifacts import sha256, write_json
from address_standardizer.datasets import PARTITION_FILES
from address_standardizer.evaluation import wilson
from address_standardizer.features import FEATURE_NAMES


def raw_score(model, features):
    if hasattr(model, "decision_function"):
        return model.decision_function(features)
    p = np.clip(model.predict_proba(features)[:, 1], 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def blocks(root, part):
    for path in sorted((root / part).glob("*/*.parquet")):
        queries = json.loads(path.with_suffix(".json").read_text(encoding="utf8"))
        yield pd.read_parquet(path), np.array([q[1] for q in queries], dtype=bool)


def evaluate(models, root, part):
    totals = {
        name: dict(
            queries=0,
            known=0,
            top1_street=0,
            top1_location=0,
            recall10_street=0,
            returned10_location=0,
            known_approximate=0,
            top1_approximate=0,
            approximate_pairs=0,
            brier_sum=0.0,
            scoring_seconds=0.0,
        )
        for name in models
    }
    for frame, known in blocks(root, part):
        exact = frame.exact.to_numpy(dtype=bool)
        features = frame[FEATURE_NAMES].to_numpy()
        for name, (model, calibrator) in models.items():
            stats = totals[name]
            stats["queries"] += len(known)
            stats["known"] += int(known.sum())
            start = time.perf_counter()
            scores = 2.0 + 0.5 * (features[:, 10] + features[:, 13])
            if (~exact).any():
                p = calibrator.predict_proba(raw_score(model, features[~exact]).reshape(-1, 1))[:, 1]
                scores[~exact] = p
                stats["approximate_pairs"] += len(p)
                stats["brier_sum"] += float(np.sum((p - frame.local_ok.to_numpy()[~exact]) ** 2))
            stats["scoring_seconds"] += time.perf_counter() - start
            ordered = frame.assign(score=scores).sort_values(
                ["query", "score"], ascending=[True, False], kind="stable"
            )
            first = ordered.drop_duplicates("query")
            stats["top1_street"] += int(first.street_ok.sum())
            stats["top1_location"] += int(first.local_ok.sum())
            resolved = first.loc[first.exact == 1, "query"].to_numpy()
            stats["known_approximate"] += int(known.sum() - known[resolved].sum())
            stats["top1_approximate"] += int(first.loc[first.exact == 0, "street_ok"].sum())
            returned = ordered.groupby("query").head(10)
            stats["returned10_location"] += int(returned.groupby("query").local_ok.max().sum())
            streets = ordered.drop_duplicates(["query", "street"]).groupby("query").head(10)
            stats["recall10_street"] += int(streets.groupby("query").street_ok.max().sum())
    for stats in totals.values():
        stats["brier"] = stats.pop("brier_sum") / stats["approximate_pairs"]
        stats["ic95_wilson_top1_logradouro"] = wilson(stats["top1_street"], stats["known"])
        stats["top1_approximate"] /= stats["known_approximate"]
        for key in ("top1_street", "top1_location", "recall10_street", "returned10_location"):
            stats[key] /= stats["known"]
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("results/national-rankers-v2"))
    parser.add_argument("--samples", type=Path, default=Path("data/national-synthetic-200k"))
    parser.add_argument("--sem-mlflow", action="store_true")
    models = parser.add_mutually_exclusive_group()
    models.add_argument("--logistic-only", action="store_true", help="Retreina apenas a regressão logística.")
    models.add_argument("--random-forest-only", action="store_true", help="Treina apenas o Random Forest.")
    args = parser.parse_args()
    if not args.sem_mlflow:
        from tracking import record

    commit = subprocess.run(["git", "rev-parse", "HEAD"], text=True, capture_output=True)
    sources = [
        Path(__file__),
        Path("scripts/generate_national_samples.py"),
        Path("scripts/extract_national_pairs.py"),
        Path("src/address_standardizer/features.py"),
        Path("src/address_standardizer/datasets.py"),
    ]
    root = args.root / "pairs"
    # Verifica a completude antes de treinar, inclusive o último bloco de cada UF.
    for manifest in sorted(args.samples.glob("*/manifest.json")):
        for part, count in json.loads(manifest.read_text(encoding="utf8"))["contagens"].items():
            paths = sorted((root / part / manifest.parent.name).glob("*.parquet"))
            ids = [q[0] for path in paths for q in json.loads(path.with_suffix(".json").read_text())]
            with (manifest.parent / PARTITION_FILES[part]).open(encoding="utf8") as stream:
                if ids != [json.loads(line)["id"] for line in stream] or len(ids) != count:
                    raise ValueError(f"Extração incompleta: {part}/{manifest.parent.name}")

    def arrays(part):
        frames = [f.loc[f.exact == 0, [*FEATURE_NAMES, "local_ok"]] for f, _ in blocks(root, part)]
        df = pd.concat(frames, ignore_index=True)
        return df[FEATURE_NAMES].to_numpy(), df.local_ok.to_numpy()

    x, y = arrays("treino")
    methods = {
        "logistica": make_pipeline(StandardScaler(), LogisticRegression(max_iter=400, random_state=42)),
        "random_forest": RandomForestClassifier(
            n_estimators=64, max_depth=16, min_samples_leaf=5, n_jobs=3, random_state=42
        ),
        "gradient_boosting": HistGradientBoostingClassifier(
            max_iter=120, max_leaf_nodes=31, early_stopping=False, random_state=42
        ),
    }
    if args.logistic_only:
        methods = {"logistica": methods["logistica"]}
    if args.random_forest_only:
        methods = {"random_forest": methods["random_forest"]}
    suffix = "-random-forest" if args.random_forest_only else ""
    report = {
        "commit_treino": commit.stdout.strip() or "desconhecido",
        "codigo_sha256": {p.name: sha256(p) for p in sources},
        "modelos_sha256": {},
        "pares_treino": len(y),
        "manifesto_amostras": sha256(args.samples / "manifest.json"),
        "treino_segundos": {},
    }
    for name, model in methods.items():
        start = time.monotonic()
        with threadpool_limits(limits=3):
            model.fit(x, y)
        report["treino_segundos"][name] = time.monotonic() - start
        print(name, report["treino_segundos"][name], flush=True)
    del x, y
    # Só um escalar por par de calibração precisa ficar em memória.
    scores = {name: [] for name in methods}
    labels = []
    for frame, _ in blocks(root, "calibracao"):
        approx = frame[frame.exact == 0]
        if len(approx):
            labels.append(approx.local_ok.to_numpy())
            for name, model in methods.items():
                scores[name].append(raw_score(model, approx[FEATURE_NAMES].to_numpy()))
    models = {}
    for name, model in methods.items():
        calibrator = LogisticRegression().fit(
            np.concatenate(scores[name]).reshape(-1, 1), np.concatenate(labels)
        )
        if calibrator.coef_[0, 0] <= 0:
            raise ValueError(f"Calibração invertida: {name}")
        models[name] = (model, calibrator)
        joblib.dump(
            {
                "ranqueador": model,
                "calibrador": calibrator,
                "features": FEATURE_NAMES,
                "amostras_sha256": report["manifesto_amostras"],
            },
            args.root / f"{name}.joblib",
            compress=3,
        )
        report["modelos_sha256"][name] = sha256(args.root / f"{name}.joblib")
    report["validacao"] = evaluate(models, root, "validacao")
    report["selecionado"] = max(
        models,
        key=lambda name: tuple(
            report["validacao"][name][k] for k in ("top1_street", "recall10_street", "top1_location")
        ),
    )
    write_json(args.root / f"selection{suffix}.json", report)
    report["teste"] = evaluate(models, root, "teste")
    write_json(args.root / f"comparison{suffix}.json", report)
    lines = [
        "# Comparação de ranqueadores nacionais",
        "",
        (
            f"Modelo avaliado: `{report['selecionado']}`."
            if len(models) == 1
            else f"A validação selecionou `{report['selecionado']}`."
        )
        + f" O treino utilizou {report['pares_treino']} pares.",
        "",
        "Métricas no teste sintético reservado. Os acertos usam consultas com correspondente conhecido, "
        "incluindo falhas de recuperação no denominador. O Brier usa todos os pares aproximados.",
        "",
        "| Modelo | Top 1 logradouro | Top 1 aproximado | Recall@10 ruas distintas | Top 1 localização | Localização nas 10 sugestões | Brier ↓ |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, stats in report["teste"].items():
        metrics = [
            stats[k]
            for k in (
                "top1_street",
                "top1_approximate",
                "recall10_street",
                "top1_location",
                "returned10_location",
            )
        ]
        lines.append(
            "| " + name + " | " + " | ".join(f"{v:.2%}" for v in metrics) + f" | {stats['brier']:.6f} |"
        )
    (args.root / f"comparison{suffix}.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    print(json.dumps(report, indent=2))
    if not args.sem_mlflow:
        record(args.root / f"comparison{suffix}.json", args.samples, origin="treinamento")


if __name__ == "__main__":
    main()
