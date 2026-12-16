"""Prepara os arquivos incrementais para servir a regressão logística nas 27 UFs."""

import argparse
import json
from pathlib import Path

import joblib

from address_standardizer.artifacts import sha256, write_json
from address_standardizer.features import FEATURE_NAMES
from address_standardizer.normalization import UFS


def main():
    samples = Path("data/national-synthetic-200k")
    reference = Path("artifacts/national-hybrid")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("results/national-rankers"))
    parser.add_argument("--output", type=Path, default=Path("results/national-logistic-release"))
    args = parser.parse_args()
    output = args.output
    model_path = args.root / "logistica.joblib"
    trained = joblib.load(model_path)
    decision = json.loads((model_path.parent / "threshold-selection.json").read_text(encoding="utf8"))
    if decision["modelo_sha256"] != sha256(model_path):
        raise ValueError("Limiar validado para outro modelo")
    if trained["amostras_sha256"] != sha256(samples / "manifest.json") or trained["features"] not in (
        FEATURE_NAMES[:17],
        FEATURE_NAMES,
    ):
        raise ValueError("Modelo incompatível com as amostras ou atributos")
    national = json.loads((samples / "manifest.json").read_text(encoding="utf8"))
    for uf in sorted(UFS):
        path = samples / uf / "manifest.json"
        if sha256(path) != national["manifestos_estaduais"][uf]:
            raise ValueError(f"Manifesto de amostras divergente em {uf}")
        digest = json.loads(path.read_text(encoding="utf8"))["referencia_sha256"]
        manifest = json.loads((reference / uf / "manifest.json").read_text(encoding="utf8"))
        if digest != manifest["arquivos"]["reference.sqlite"]:
            raise ValueError(f"Referência incompatível em {uf}")
        target = output / uf / "ranker-hybrid.joblib"
        target.parent.mkdir(parents=True, exist_ok=True)
        # O contrato atual do servidor valida a referência de cada partição.
        joblib.dump(
            {
                **trained,
                "versao": "logistica-nacional-" + trained["amostras_sha256"][:12]
                + (f"-f{len(trained['features'])}" if len(trained["features"]) > 17 else ""),
                "referencia_sha256": digest,
                "limiar": decision["limiar"],
            },
            target,
            compress=3,
        )
        manifest["arquivos"][target.name] = sha256(target)
        write_json(target.parent / "manifest.json", manifest)


if __name__ == "__main__":
    main()
