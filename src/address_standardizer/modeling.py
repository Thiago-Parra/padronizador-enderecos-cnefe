"""Ranqueamento supervisionado e calibração em partições independentes."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from address_standardizer.artifacts import code_fingerprint, sha256, write_json, write_manifest
from address_standardizer.evaluation import (
    is_compatible,
    measure,
    validate_labels,
    validate_partitions,
    wilson,
)
from address_standardizer.features import FEATURE_NAMES
from address_standardizer.schemas import AddressInput
from address_standardizer.search import SearchEngine

LOG = logging.getLogger(__name__)


def ensure_mutable(artifact_dir: Path) -> None:
    if (artifact_dir / "freeze.json").exists():
        raise ValueError("Versão congelada: prepare outra pasta para novos experimentos")


def build_pairs(engine: SearchEngine, records: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Mantém todos os negativos recuperados, inclusive consultas sem resposta.

    A calibração usa a prevalência observada na recuperação, sem balanceamento
    artificial. Casos resolvidos por regras não entram no modelo probabilístico.
    """
    features, targets = [], []
    validate_labels(engine, records)
    with threadpool_limits(limits=1):
        for number, r in enumerate(records, 1):
            candidates, _, _ = engine.retrieve_internal(AddressInput(**r["entrada"]))
            for c in candidates:
                if not c["exato"]:
                    features.append(c["atributos"])
                    targets.append(int(is_compatible(c, r)))
            if number % 1000 == 0:
                LOG.info("pares_extraidos consultas=%d total=%d pares=%d", number, len(records), len(targets))
    if len(set(targets)) != 2:
        raise ValueError("Partição precisa recuperar pares positivos e negativos; aumente a amostra")
    return np.asarray(features, dtype=np.float32), np.asarray(targets)


def select_threshold(rows: list[dict], precision: float = 0.95) -> dict:
    # Considera todas as sugestões devolvidas, inclusive entradas sem resposta.
    # O piso evita chamar uma probabilidade mínima de alta confiança.
    eligible = [row for row in rows if row["probabilidade"] >= 0.5]
    for threshold in sorted({0.5} | {row["probabilidade"] for row in eligible}):
        accepted = [row for row in eligible if row["probabilidade"] >= threshold]
        hits = sum(row["compativel"] for row in accepted)
        interval = wilson(hits, len(accepted))
        if len(accepted) >= 30 and interval and interval[0] >= precision:
            # Famílias, não linhas correlacionadas, são unidades do bootstrap.
            groups = {}
            for i, row in enumerate(accepted):
                groups.setdefault(row.get("familia", str(i)), []).append(row["compativel"])
            if len(groups) < 30:
                continue
            sums = np.array([sum(g) for g in groups.values()])
            sizes = np.array([len(g) for g in groups.values()])
            rng = np.random.default_rng(42)
            means = []
            for _ in range(500):
                ids = rng.integers(0, len(groups), size=len(groups))
                means.append(float(sums[ids].sum() / sizes[ids].sum()))
            bootstrap = np.quantile(means, [0.025, 0.975]).tolist()
            if bootstrap[0] < precision:
                continue
            return {
                "limiar": threshold,
                "n": len(accepted),
                "precisao": hits / len(accepted),
                "ic95_wilson": interval,
                "ic95_bootstrap_familias": bootstrap,
                "criterio": "p >= 0.5; limites inferiores Wilson e bootstrap >= 0.95; >=30 famílias",
            }
    return {"limiar": None, "n": 0, "criterio": "evidência insuficiente; todos os aproximados recebem aviso"}


def train(
    artifact_dir: Path, samples: Path, strategy: str, reports: Path, *, mlflow_uri: str | None = None
) -> dict:
    ensure_mutable(artifact_dir)
    data = validate_partitions(artifact_dir, samples)
    engine = SearchEngine(artifact_dir, strategy, load_model=False)
    x, y = build_pairs(engine, data["treino"])
    LOG.info("ajustando_ranqueador estrategia=%s pares=%d", strategy, len(y))
    ranker = make_pipeline(
        StandardScaler(), LogisticRegression(max_iter=1000, random_state=42, class_weight="balanced")
    )
    with threadpool_limits(limits=1):
        ranker.fit(x, y)
    xc, yc = build_pairs(engine, data["calibracao"])
    scores = ranker.decision_function(xc).reshape(-1, 1)
    calibrator = LogisticRegression(max_iter=1000, random_state=42)
    calibrator.fit(scores, yc)
    # Uma calibração invertida muda a ordenação e indica falha de generalização.
    if calibrator.coef_[0, 0] <= 0:
        raise ValueError("Calibração não monotônica: investigue dados e ranqueador")
    model = {
        "versao": f"{strategy}-" + sha256(samples / "manifest.json")[:12] + f"-f{len(FEATURE_NAMES)}",
        "estrategia": strategy,
        "atributos": FEATURE_NAMES,
        "ranqueador": ranker,
        "calibrador": calibrator,
        "limiar": None,
        "referencia_sha256": sha256(artifact_dir / "reference.sqlite"),
        "amostras_sha256": sha256(samples / "manifest.json"),
        "pares_treino": len(y),
        "positivos_treino": int(y.sum()),
        "pares_calibracao": len(yc),
        "positivos_calibracao": int(yc.sum()),
    }
    engine.model = model
    engine.versions["ranqueador"] = model["versao"]
    validation = measure(engine, data["validacao"])
    criterion = select_threshold(validation["sugestoes_aproximadas"])
    model["limiar"] = criterion["limiar"]
    # Atualiza os avisos sem reexecutar inferência ou olhar o teste final.
    for row in validation["linhas"]:
        if not row["exato"]:
            row["sugestao_sem_aviso"] = bool(
                criterion["limiar"] is not None
                and row["probabilidade_top1"] is not None
                and row["probabilidade_top1"] >= criterion["limiar"]
            )
    from address_standardizer.evaluation import summarize_rows

    validation["metricas"] = summarize_rows(validation["linhas"])
    validation["por_tipo_erro"] = {
        kind: summarize_rows([row for row in validation["linhas"] if row["tipo_erro"] == kind])
        for kind in sorted({row["tipo_erro"] for row in validation["linhas"]})
    }
    validation["codigo_sha256"] = code_fingerprint()
    validation["limiar_baixa_confianca"] = criterion
    validation["particao"] = "validacao"
    validation["amostras_sha256"] = model["amostras_sha256"]
    validation["referencia_sha256"] = model["referencia_sha256"]
    joblib.dump(model, artifact_dir / f"ranker-{strategy}.joblib")
    validation["versoes"]["ranqueador_sha256"] = sha256(artifact_dir / f"ranker-{strategy}.joblib")
    write_json(
        artifact_dir / f"model-{strategy}.json",
        {
            "atributos": FEATURE_NAMES,
            "coeficientes_padronizados": ranker[-1].coef_[0].tolist(),
            "intercepto": float(ranker[-1].intercept_[0]),
            "limiar": criterion,
            "coeficiente_calibracao": float(calibrator.coef_[0, 0]),
            "intercepto_calibracao": float(calibrator.intercept_[0]),
            "referencia_sha256": model["referencia_sha256"],
            "amostras_sha256": model["amostras_sha256"],
        },
    )
    reports.mkdir(parents=True, exist_ok=True)
    path = reports / f"validation-{strategy}.json"
    write_json(path, validation)
    write_manifest(artifact_dir)
    if mlflow_uri:
        import mlflow

        mlflow.set_tracking_uri(mlflow_uri)
        mlflow.set_experiment("cnefe-pre-banca")
        with mlflow.start_run(run_name=strategy):
            mlflow.log_params(
                {
                    "estrategia": strategy,
                    "semente": 42,
                    "pares_treino": len(y),
                    "pares_calibracao": len(yc),
                    "amostras_sha256": model["amostras_sha256"],
                    "referencia_sha256": model["referencia_sha256"],
                }
            )
            for name, metric in validation["metricas"].items():
                if isinstance(metric, dict) and metric.get("valor") is not None:
                    mlflow.log_metric(name, metric["valor"])
            mlflow.log_artifact(str(path))
            mlflow.log_artifact(str(artifact_dir / "manifest.json"))
    return {
        "estrategia": strategy,
        "pares_treino": len(y),
        "pares_calibracao": len(yc),
        "limiar": criterion,
        "metricas": validation["metricas"],
    }


def select_clusters(artifact_dir: Path, samples: Path, destination: Path) -> dict:
    """Escolhe k/sondagens na validação; métricas geométricas são diagnósticas."""
    ensure_mutable(artifact_dir)
    data = validate_partitions(artifact_dir, samples)
    engine = SearchEngine(artifact_dir, "clusters", load_model=False)
    results = []
    for k in (8, 16, 32, 64):
        for probes in (1, 2, 4):
            LOG.info("avaliando_clusters k=%d sondagens=%d", k, probes)
            engine.recuperador.k, engine.recuperador.probes = k, probes
            evaluation = measure(engine, data["validacao"])
            m = evaluation["metricas"]
            results.append(
                {
                    "k": k,
                    "sondagens": probes,
                    "top1": m["top1_logradouro"]["valor"],
                    "recall10": m["recall10_logradouros"]["valor"],
                    "recall_recuperacao": m["recall_recuperacao"]["valor"],
                    "p95_ms": m["latencia_local_ms"]["aproximado"].get("p95", 0),
                    "fracao_vetores_avaliados": evaluation["fracao_media_vetores_avaliados"],
                }
            )
    choice = sorted(
        results, key=lambda r: (-r["recall_recuperacao"], -r["top1"], r["p95_ms"], r["k"], r["sondagens"])
    )[0]
    write_json(artifact_dir / "cluster_config.json", {"k": choice["k"], "sondagens": choice["sondagens"]})
    # Um ranqueador antigo não pode sobreviver a uma nova distribuição de recuperação.
    model = artifact_dir / "ranker-clusters.joblib"
    if model.exists():
        model.unlink()
    report = {"escolha": choice, "alternativas": results, "particao": "validacao"}
    write_json(destination, report)
    write_manifest(artifact_dir)
    return report


def select_strategy(
    artifact_dir: Path, reports: Path, *, memory_mb: float = 12000, p95_ms: float = 1000
) -> dict:
    ensure_mutable(artifact_dir)
    options = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(reports.glob("validation-*.json"))]
    if {o["estrategia"] for o in options} != {"tfidf", "embeddings", "hybrid", "clusters"}:
        raise ValueError("Compare as quatro estratégias antes de selecionar")
    if len({o["amostras_sha256"] for o in options}) != 1 or any(
        o["referencia_sha256"] != sha256(artifact_dir / "reference.sqlite") for o in options
    ):
        raise ValueError("Experimentos precisam usar a mesma referência e as mesmas consultas")
    feasible = [
        o
        for o in options
        if o["memoria_rss_mb"] <= memory_mb
        and o["metricas"]["latencia_local_ms"]["aproximado"].get("p95", float("inf")) <= p95_ms
    ]
    if not feasible:
        raise ValueError("Nenhuma estratégia respeitou os limites locais; investigue antes de selecionar")
    best = sorted(
        feasible,
        key=lambda o: (
            -o["metricas"]["top1_logradouro"]["valor"],
            -o["metricas"]["recall10_logradouros"]["valor"],
            o["memoria_rss_mb"],
            o["estrategia"],
        ),
    )[0]
    result = {
        "estrategia": best["estrategia"],
        "validacao_sha256": sha256(reports / f"validation-{best['estrategia']}.json"),
        "criterio": "top1, Recall@10, memória; limites locais de latência/memória",
        "aceitacao_carga_publica": "pendente",
        "metricas_validacao": best["metricas"],
    }
    write_json(artifact_dir / "selection.json", result)
    write_manifest(artifact_dir)
    return result


def freeze(artifact_dir: Path) -> dict:
    ensure_mutable(artifact_dir)
    selection = json.loads((artifact_dir / "selection.json").read_text(encoding="utf-8"))
    manifest = write_manifest(artifact_dir)
    result = {
        "estrategia": selection["estrategia"],
        "arquivos": manifest["arquivos"],
        "data_utc": datetime.now(UTC).isoformat(),
        "codigo": manifest["codigo"],
        "codigo_sha256": code_fingerprint(),
    }
    write_json(artifact_dir / "freeze.json", result)
    write_manifest(artifact_dir)
    return {"estrategia": result["estrategia"], "data_utc": result["data_utc"]}
