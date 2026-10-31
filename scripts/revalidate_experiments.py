"""Valida os modelos ajustados em processos isolados e com o código final.

Não reajusta coeficientes nem usa o teste. Recalcula o limiar na validação e
preserva os relatórios anteriores; é útil após alterações de desempenho/telemetria.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import joblib

from address_standardizer.artifacts import code_fingerprint, sha256, write_json, write_manifest
from address_standardizer.evaluation import measure, summarize_rows, validate_partitions
from address_standardizer.features import FEATURE_NAMES
from address_standardizer.modeling import ensure_mutable, select_threshold
from address_standardizer.retrieval import STRATEGIES
from address_standardizer.search import SearchEngine


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts/pilot"))
    parser.add_argument("--samples", type=Path, default=Path("data/synthetic-v1"))
    parser.add_argument("--reports", type=Path, default=Path("results/experiments"))
    parser.add_argument("--strategy", choices=STRATEGIES)
    args = parser.parse_args()
    ensure_mutable(args.artifacts)
    if args.strategy is None:
        for strategy in STRATEGIES:
            subprocess.run(
                [
                    sys.executable,
                    __file__,
                    "--artifacts",
                    str(args.artifacts),
                    "--samples",
                    str(args.samples),
                    "--reports",
                    str(args.reports),
                    "--strategy",
                    strategy,
                ],
                check=True,
            )
        return
    data = validate_partitions(args.artifacts, args.samples)
    engine = SearchEngine(args.artifacts, args.strategy)
    if not engine.model or engine.model["amostras_sha256"] != sha256(args.samples / "manifest.json"):
        raise ValueError("Modelo ausente ou treinado com outras amostras")
    validation = measure(engine, data["validacao"])
    criterion = select_threshold(validation["sugestoes_aproximadas"])
    engine.model["limiar"] = criterion["limiar"]
    engine.model["atributos"] = FEATURE_NAMES
    for row in validation["linhas"]:
        if not row["exato"]:
            row["sugestao_sem_aviso"] = bool(
                criterion["limiar"] is not None
                and row["probabilidade_top1"] is not None
                and row["probabilidade_top1"] >= criterion["limiar"]
            )
    validation["metricas"] = summarize_rows(validation["linhas"])
    validation["por_tipo_erro"] = {
        kind: summarize_rows([row for row in validation["linhas"] if row["tipo_erro"] == kind])
        for kind in sorted({row["tipo_erro"] for row in validation["linhas"]})
    }
    validation.update(
        {
            "limiar_baixa_confianca": criterion,
            "particao": "validacao",
            "amostras_sha256": engine.model["amostras_sha256"],
            "referencia_sha256": engine.model["referencia_sha256"],
            "codigo_sha256": code_fingerprint(),
        }
    )
    model_path = args.artifacts / f"ranker-{args.strategy}.joblib"
    joblib.dump(engine.model, model_path)
    validation["versoes"]["ranqueador_sha256"] = sha256(model_path)
    ranker, calibrator = engine.model["ranqueador"], engine.model["calibrador"]
    write_json(
        args.artifacts / f"model-{args.strategy}.json",
        {
            "atributos": FEATURE_NAMES,
            "coeficientes_padronizados": ranker[-1].coef_[0].tolist(),
            "intercepto": float(ranker[-1].intercept_[0]),
            "limiar": criterion,
            "coeficiente_calibracao": float(calibrator.coef_[0, 0]),
            "intercepto_calibracao": float(calibrator.intercept_[0]),
            "referencia_sha256": engine.model["referencia_sha256"],
            "amostras_sha256": engine.model["amostras_sha256"],
        },
    )
    report_path = args.reports / f"validation-{args.strategy}.json"
    if report_path.exists():
        history = args.reports / "history"
        history.mkdir(exist_ok=True)
        previous = history / f"{report_path.stem}-{sha256(report_path)[:12]}.json"
        if not previous.exists():
            shutil.copy2(report_path, previous)
    write_manifest(args.artifacts)
    validation["versoes"]["manifesto"] = sha256(args.artifacts / "manifest.json")
    write_json(report_path, validation)
    import mlflow

    mlflow.set_tracking_uri("sqlite:///mlflow.db")
    mlflow.set_experiment("cnefe-pre-banca")
    with mlflow.start_run(run_name="validation-final-" + args.strategy):
        mlflow.log_params(
            {
                "estrategia": args.strategy,
                "codigo_sha256": code_fingerprint(),
                "modelo_sha256": sha256(model_path),
                "amostras_sha256": engine.model["amostras_sha256"],
            }
        )
        mlflow.log_artifact(str(report_path))
        mlflow.log_artifact(str(args.artifacts / "manifest.json"))
        for name in ("top1_logradouro", "recall10_logradouros", "acerto_lista_devolvida"):
            mlflow.log_metric(name, validation["metricas"][name]["valor"])
    print(
        json.dumps(
            {
                "estrategia": args.strategy,
                "top1": validation["metricas"]["top1_logradouro"]["valor"],
                "limiar": criterion["limiar"],
                "p95_aproximado_ms": validation["metricas"]["latencia_local_ms"]["aproximado"]["p95"],
            }
        )
    )


if __name__ == "__main__":
    main()
