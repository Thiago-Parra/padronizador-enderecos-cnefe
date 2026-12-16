"""Valida o aviso nas dez sugestões efetivamente devolvidas por consulta."""

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from compare_national_rankers import raw_score
from threadpoolctl import threadpool_limits

from address_standardizer.artifacts import sha256, write_json
from address_standardizer.datasets import PARTITION_FILES, read_jsonl
from address_standardizer.evaluation import wilson


def suggestions(root, model, part):
    records = []
    for folder in sorted((root / "pairs" / part).iterdir()):
        samples = read_jsonl(Path("data/national-synthetic-200k") / folder.name / PARTITION_FILES[part])
        families = {row["id"]: row["familia"] for row in samples}
        for path in sorted(folder.glob("*.parquet")):
            queries = json.loads(path.with_suffix(".json").read_text())
            frame = pd.read_parquet(path)
            if frame.empty:
                continue
            scores = raw_score(model["ranqueador"], frame[model["features"]].to_numpy())
            frame["p"] = model["calibrador"].predict_proba(scores.reshape(-1, 1))[:, 1]
            frame["score"] = np.where(frame.exact, 2 + (frame.bairro_edicao + frame.cep_exato) / 2, frame.p)
            ordered = frame.sort_values("score", ascending=False, kind="stable")
            ordered["rank"] = ordered.groupby("query").cumcount() + 1
            approx = ordered.loc[
                (ordered.exact == 0) & (ordered["rank"] <= 10), ["query", "p", "local_ok", "rank"]
            ].copy()
            approx["familia"] = [families[queries[i][0]] for i in approx["query"]]
            records.append(approx)
    return pd.concat(records, ignore_index=True)


def measure(rows, threshold):
    accepted = rows[rows.p >= threshold]
    n = len(accepted)
    groups = accepted.groupby("familia").local_ok.agg(["sum", "size"]).to_numpy()
    metrics = {
        "limiar": threshold,
        "sugestoes": len(rows),
        "aceitas": n,
        "familias": len(groups),
        "precisao": float(accepted.local_ok.mean()) if n else None,
        "wilson": wilson(int(accepted.local_ok.sum()), n),
        "bootstrap": None,
        "atende": False,
    }
    if len(groups) >= 30 and metrics["wilson"][0] >= 0.95:
        rng = np.random.default_rng(42)
        rates = []
        for _ in range(500):
            hits, count = groups[rng.integers(len(groups), size=len(groups))].sum(axis=0)
            rates.append(hits / count)
        metrics["bootstrap"] = np.quantile(rates, [0.025, 0.975]).tolist()
        metrics["atende"] = metrics["bootstrap"][0] >= 0.95
    return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("results/national-rankers-v2"))
    parser.add_argument("--sem-mlflow", action="store_true")
    parser.add_argument("--model", choices=["logistica", "random_forest"], default="logistica")
    args = parser.parse_args()
    root = args.root
    suffix = "-random-forest" if args.model == "random_forest" else ""
    path = root / f"{args.model}.joblib"
    model = joblib.load(path)
    validation = suggestions(root, model, "validacao")
    report = {"modelo_sha256": sha256(path), "limiar": None}
    for percent in range(50, 101):
        metrics = measure(validation, percent / 100)
        if metrics["atende"]:
            report.update(limiar=percent / 100, validacao=metrics)
            break
    write_json(root / f"threshold-selection{suffix}.json", report)
    if report["limiar"] is not None:
        test = suggestions(root, model, "teste")
        report["teste"] = measure(test, report["limiar"])
        report["teste_primeira_sugestao"] = measure(test[test["rank"] == 1], report["limiar"])
    write_json(root / f"threshold{suffix}.json", report)
    print(json.dumps(report))
    if not args.sem_mlflow:
        from tracking import threshold

        threshold(root / f"threshold{suffix}.json")


if __name__ == "__main__":
    with threadpool_limits(limits=1):
        main()
