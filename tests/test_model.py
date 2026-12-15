import shutil

import joblib
import numpy as np
import pytest
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from address_standardizer.artifacts import sha256, write_manifest
from address_standardizer.features import longest_postcode_prefix
from address_standardizer.schemas import AddressInput
from address_standardizer.search import SearchEngine


def create_model(artifact_dir):
    rng = np.random.default_rng(42)
    x = rng.uniform(size=(200, 16))
    y = (x[:, 1] > 0.5).astype(int)
    ranker = make_pipeline(StandardScaler(), LogisticRegression()).fit(x[:100], y[:100])
    calibrator = LogisticRegression().fit(ranker.decision_function(x[100:]).reshape(-1, 1), y[100:])
    model = {
        "versao": "teste",
        "referencia_sha256": sha256(artifact_dir / "reference.sqlite"),
        "ranqueador": ranker,
        "calibrador": calibrator,
        "limiar": 0.9,
    }
    joblib.dump(model, artifact_dir / "ranker-tfidf.joblib")
    write_manifest(artifact_dir)
    return model


def test_calibrated_probability_number_invariance(reference, tmp_path):
    artifact_dir = tmp_path / "modelo"
    shutil.copytree(reference, artifact_dir)
    create_model(artifact_dir)
    engine = SearchEngine(artifact_dir)
    fields = dict(uf="SP", municipio="Araçatuba", logradouro="RUA BARSIL")
    before = engine.standardize(AddressInput(**fields))
    after = engine.standardize(AddressInput(**fields, numero="000 / a"))
    assert before.candidatos == after.candidatos
    probabilities = [c.probabilidade for c in before.candidatos]
    assert all(p is not None and 0 <= p <= 1 for p in probabilities)
    assert probabilities == sorted(probabilities, reverse=True)
    assert all(c.baixa_confianca == (c.probabilidade < 0.9) for c in before.candidatos)
    exact = engine.standardize(AddressInput(**{**fields, "logradouro": "RUA BRASIL"}))
    assert all(c.probabilidade is None for c in exact.candidatos)


def test_model_reference_mismatch(reference, tmp_path):
    artifact_dir = tmp_path / "modelo"
    shutil.copytree(reference, artifact_dir)
    model = create_model(artifact_dir)
    model["referencia_sha256"] = "outra-versao"
    joblib.dump(model, artifact_dir / "ranker-tfidf.joblib")
    write_manifest(artifact_dir)
    with pytest.raises(ValueError, match="outra referência"):
        SearchEngine(artifact_dir)


def test_readiness_fails_closed(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from address_standardizer.api import create_app

    monkeypatch.setenv("CNEFE_ARTIFACTS", str(tmp_path / "inexistente"))
    monkeypatch.delenv("CNEFE_HF_REPO", raising=False)
    with TestClient(create_app()) as client:
        assert client.get("/saude").status_code == 200
        assert client.get("/prontidao").status_code == 503
        assert (
            client.post(
                "/v1/padronizar", json={"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BRASIL"}
            ).status_code
            == 503
        )


def test_startup_error_never_leaves_ready():
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from address_standardizer.api import create_app

    # Simula falha após a atribuição do motor, antes de concluir a inicialização.
    with TestClient(create_app(SimpleNamespace())) as client:
        assert client.get("/prontidao").status_code == 503


def test_longest_postcode_prefix():
    assert longest_postcode_prefix("16011-312", ["26011312", "16012300"]) == 4
    assert longest_postcode_prefix("16011-312", ["16012300", "16011319"]) == 7
    assert longest_postcode_prefix("16011-312", ["16011312"]) == 8
    assert longest_postcode_prefix("01001-000", ["01001900"]) == 5
    assert longest_postcode_prefix(None, ["16011312"]) == 0
    assert longest_postcode_prefix("16011312", []) == 0
