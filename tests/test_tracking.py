"""Exercita treinamento e calibração em SQLite temporário sem tocar no registro real."""

import json
from pathlib import Path

import joblib
import numpy as np
import pytest
from sklearn.linear_model import LogisticRegression

from address_standardizer.artifacts import sha256


def test_tracking_isolated(tmp_path, monkeypatch):
    mlflow = pytest.importorskip("mlflow")
    monkeypatch.syspath_prepend(str(Path("scripts").resolve()))
    import tracking

    previous = mlflow.get_tracking_uri()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tracking, "URI", "sqlite:///" + (tmp_path / "test.db").as_posix())
    try:
        Path("manifest.json").write_text('{"consultas": 4, "municipios_representados": 5570}')
        digest = sha256(Path("manifest.json"))
        x = np.array([[0], [1], [2], [3]])
        model = LogisticRegression().fit(x, [0, 0, 1, 1])
        joblib.dump(
            {"ranqueador": model, "calibrador": model, "features": ["x"], "amostras_sha256": digest},
            "logistica.joblib",
        )
        report = Path("comparison.json")
        result = {"logistica": {"top1_street": 0.75}}
        report.write_text(
            json.dumps(
                {
                    "manifesto_amostras": digest,
                    "pares_treino": 4,
                    "validacao": result,
                    "teste": result,
                    "treino_segundos": {"logistica": 1},
                }
            )
        )
        for _ in range(2):
            tracking.record(report, Path("."), origin="treinamento")
        path = Path("threshold.json")
        path.write_text(
            json.dumps(
                {
                    "modelo_sha256": sha256(Path("logistica.joblib")),
                    "validacao": {"atende": True, "aceitas": 1, "sugestoes": 4},
                }
            )
        )
        tracking.threshold(path)
        client = tracking.MlflowClient()
        versions = client.search_model_versions()
        assert len(versions) == 1
        assert not client.get_registered_model(tracking.REGISTRY).aliases
        assert client.get_run(versions[0].run_id).data.metrics["limiar.validacao.cobertura"] == 0.25
        tracking.audit()
    finally:
        mlflow.set_tracking_uri(previous)
