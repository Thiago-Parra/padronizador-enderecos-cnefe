"""Rastreia experimentos nacionais. Alterações de aliases exigem comando explícito."""

import argparse
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

import joblib
import mlflow
import numpy as np
import pandas as pd
from calibrated import CalibratedRanker
from mlflow import MlflowClient
from mlflow.models import infer_signature

from address_standardizer.artifacts import sha256

REGISTRY = "cnefe-nacional"
CURRENT = Path("results/national-rankers-v2")
URI = "sqlite:///" + (Path(__file__).resolve().parents[1] / "mlflow.db").as_posix()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def metrics(values, prefix):
    for name, value in values.items():
        key = f"{prefix}.{name}"
        if isinstance(value, dict):
            yield from metrics(value, key)
        elif isinstance(value, list) and len(value) == 2:
            yield key + ".inferior", value[0]
            yield key + ".superior", value[1]
        elif isinstance(value, (float, int)):
            yield key, float(value)


def verify_release(bundle):
    release = read(Path("deployment/release.json"))
    hashes = {}
    for uf, digest in release["states"].items():
        manifest = Path("results/street-locations-release") / uf / "manifest.json"
        package = Path("results/national-logistic-release-v2") / uf / "ranker-hybrid.joblib"
        if sha256(manifest) != digest or sha256(package) != read(manifest)["arquivos"][package.name]:
            raise ValueError(f"Hash divergente em {uf}")
        state = joblib.load(package)
        for field in ("ranqueador", "calibrador", "features", "amostras_sha256"):
            if joblib.hash(bundle[field]) != joblib.hash(state[field]):
                raise ValueError(f"Modelo divergente em {uf}: {field}")
        hashes[uf] = sha256(package)
    if len(hashes) != 27:
        raise ValueError("Cobertura incompleta")
    return {"revision": release["revision"], "sha256_por_uf": hashes}


def sample(bundle):
    features = bundle["features"]
    return pd.DataFrame(np.random.default_rng(42).random((5, len(features))), columns=features)


def record(path, samples, origin="importado", release=False):
    mlflow.set_tracking_uri(URI)
    report = read(path)
    if sha256(samples / "manifest.json") != report["manifesto_amostras"]:
        raise ValueError("Manifesto de amostras divergente")
    dataset = read(samples / "manifest.json")
    preview = "fracao" in dataset or dataset.get("municipios_representados") != 5570
    registry = REGISTRY + ("-previa" if preview else "")
    exp = mlflow.set_experiment("cnefe-previa" if preview else REGISTRY)
    client = MlflowClient()
    for name, values in report["validacao"].items():
        model = path.parent / f"{name}.joblib"
        digest = sha256(model)
        bundle = joblib.load(model)
        if bundle["amostras_sha256"] != report["manifesto_amostras"]:
            raise ValueError("Modelo e relatório de amostras incompatíveis")
        if report.get("modelos_sha256", {}).get(name, digest) != digest:
            raise ValueError("Ranqueador substituído após a avaliação")
        # Identificação histórica da publicação, sem promover um retreino na mesma pasta.
        deployed = (
            verify_release(bundle)
            if release
            and name == "logistica"
            and digest == "8a7d0436bd32012da1aba58f488a84fd7df0f7e1668e35390fcd630f6ed8c87a"
            else None
        )
        key = hashlib.sha256((sha256(path) + digest).encode()).hexdigest()
        previous = client.search_runs(
            [exp.experiment_id], f"tags.registro = '{key}' AND attributes.status = 'FINISHED'"
        )
        if previous:
            print(name, "já registrado", previous[0].info.run_id)
            continue
        params = {
            k: v
            for k, v in bundle["ranqueador"].get_params().items()
            if isinstance(v, (str, int, float, bool))
        }
        tags = {
            "origem": origin,
            "registro": key,
            "modelo_sha256": digest,
            "metodo": name,
            "commit_treino": report.get("commit_treino", "desconhecido"),
        }
        if deployed:
            tags["revisao_publicada"] = deployed["revision"]
        with mlflow.start_run(
            experiment_id=exp.experiment_id, run_name=f"{name}-f{len(bundle['features'])}", tags=tags
        ) as run:
            mlflow.log_params(
                {
                    "metodo": name,
                    "atributos": len(bundle["features"]),
                    "pares_treino": report["pares_treino"],
                    "amostras_sha256": report["manifesto_amostras"],
                    **params,
                }
            )
            mlflow.log_metrics(
                {
                    "treino_segundos": report["treino_segundos"][name],
                    **dict(metrics(values, "validacao")),
                    **dict(metrics(report["teste"][name], "teste")),
                }
            )
            mlflow.log_dict(bundle["features"], "atributos.json")
            mlflow.log_artifact(str(path))
            mlflow.log_artifact(str(samples / "manifest.json"), "amostras")
            if deployed:
                mlflow.log_dict(deployed, "publicacao.json")
            example = sample(bundle)
            wrapper = CalibratedRanker()
            wrapper.bundle = bundle
            signature = infer_signature(example, wrapper.predict(None, example))
            del wrapper.bundle
            info = mlflow.pyfunc.log_model(
                name="modelo",
                python_model=wrapper,
                signature=signature,
                code_paths=[str(Path(__file__).with_name("calibrated.py"))],
                artifacts={"bundle": str(model.resolve())},
                pip_requirements=[
                    f"{p}=={version(p)}"
                    for p in ("mlflow", "cloudpickle", "numpy", "pandas", "scikit-learn", "joblib", "scipy")
                ],
            )
            registered = mlflow.register_model(info.model_uri, registry, tags=tags)
            mlflow.set_tag("versao_registro", registered.version)
            print(name, registry, registered.version, run.info.run_id, flush=True)


def threshold(path):
    mlflow.set_tracking_uri(URI)
    data = read(path)
    client = MlflowClient()
    experiments = [
        e.experiment_id for e in client.search_experiments() if e.name in (REGISTRY, "cnefe-previa")
    ]
    if not experiments:
        raise ValueError("Registre o modelo antes de importar o limiar")
    runs = client.search_runs(
        experiments,
        f"tags.modelo_sha256 = '{data['modelo_sha256']}' AND attributes.status = 'FINISHED'",
    )
    if not runs:
        raise ValueError("Registre o modelo antes de importar o limiar")
    run = runs[0]
    if run.data.tags.get("limiar_sha256") == sha256(path):
        return
    mlflow.set_experiment(experiment_id=run.info.experiment_id)
    with mlflow.start_run(run_id=run.info.run_id):
        mlflow.log_metric("limiar.validacao.atende", float(data.get("validacao", {}).get("atende", False)))
        for part in ("validacao", "teste", "teste_primeira_sugestao"):
            if part in data:
                stats = data[part]
                mlflow.log_metrics(dict(metrics(stats, "limiar." + part)))
                if stats.get("sugestoes"):
                    mlflow.log_metric(f"limiar.{part}.cobertura", stats["aceitas"] / stats["sugestoes"])
        mlflow.log_artifact(str(path))
        mlflow.set_tag("limiar_sha256", sha256(path))


def audit():
    client = MlflowClient()
    for exp in client.search_experiments():
        runs = client.search_runs([exp.experiment_id])
        print(exp.name, len(runs), "execuções")
        for run in runs:
            if exp.name == "cnefe-pre-banca":
                if not client.list_artifacts(run.info.run_id):
                    raise ValueError("Artefatos legados ausentes")
    for model in client.search_registered_models():
        if model.name not in (REGISTRY, REGISTRY + "-previa"):
            continue
        print(model.name, model.aliases)
        for v in client.search_model_versions(f"name='{model.name}'"):
            folder = Path(
                mlflow.artifacts.download_artifacts(artifact_uri=f"models:/{model.name}/{v.version}")
            )
            stored = folder / "artifacts" / (v.tags["metodo"] + ".joblib")
            if sha256(stored) != v.tags["modelo_sha256"]:
                raise ValueError("O pacote registrado foi alterado")
            loaded = mlflow.pyfunc.load_model(str(folder))
            bundle = joblib.load(stored)
            data = sample(bundle)
            from compare_national_rankers import raw_score

            scores = raw_score(bundle["ranqueador"], data.to_numpy())
            expected = bundle["calibrador"].predict_proba(scores[:, None])[:, 1]
            np.testing.assert_allclose(loaded.predict(data), expected, rtol=1e-12)
            print(v.version, v.tags["metodo"], len(bundle["features"]), v.run_id, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("importar")
    sub.add_parser("auditar")
    alias = sub.add_parser("alias")
    alias.add_argument("nome", choices=["champion", "challenger"])
    alias.add_argument("versao", type=int)
    alias.add_argument("--motivo", required=True)
    args = parser.parse_args()
    mlflow.set_tracking_uri(URI)
    if args.action == "auditar":
        audit()
    elif args.action == "importar":
        for root in (Path("results/national-rankers-preview"), Path("results/national-rankers"), CURRENT):
            samples = Path(
                "data/national-rankers-preview"
                if root.name.endswith("preview")
                else "data/national-synthetic-200k"
            )
            for path in sorted(root.glob("comparison*.json")):
                record(path, samples, release=root == CURRENT)
            for path in sorted(root.glob("threshold*.json")):
                if path.name in ("threshold.json", "threshold-random-forest.json"):
                    threshold(path)
    else:
        client = MlflowClient()
        v = client.get_model_version(REGISTRY, str(args.versao))
        run = client.get_run(v.run_id)
        if run.info.status != "FINISHED" or not args.motivo.strip():
            raise ValueError("Execução incompleta ou justificativa ausente")
        if args.nome == "champion" and (
            v.tags["metodo"] != "logistica" or not run.data.metrics.get("limiar.validacao.atende")
        ):
            raise ValueError("A API exige logística com limiar validado")
        client.set_registered_model_alias(REGISTRY, args.nome, v.version)
        client.set_model_version_tag(REGISTRY, v.version, "motivo_" + args.nome, args.motivo)
        print(args.nome, v.version, "Apenas o registro foi alterado.")


if __name__ == "__main__":
    main()
