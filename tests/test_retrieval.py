import sys
from types import SimpleNamespace

import joblib
import numpy as np
import pandas as pd
import pytest

from address_standardizer.features import location_counts, rank_signals, street_numbers
from address_standardizer.retrieval import Retriever


def test_ranks_before_fusion_and_distinct_street_margin():
    scores = np.array([0.9, 0.9, 0.87, 0.6])
    signals = rank_signals(scores, [0, 1, 2], [0, 2, 3], np.array([1, 1, 2, 3]))
    assert signals[0] == pytest.approx((1, 0.03))
    assert signals[2] == pytest.approx((1 / 3, -0.03))
    assert signals[3] == pytest.approx((0, -0.3))
    assert rank_signals(scores[:1], [0], [0])[0] == (1, 0)


def test_street_numbers_and_location_evidence():
    assert street_numbers("Rua vinte e três de maio") == street_numbers("Rua 23 de maio") == (23,)
    assert street_numbers("Rua Sete") != street_numbers("Rua 8")
    locations = [{"bairro": "Sé", "ceps": ["01000000"]}, {"bairro": "Sé", "ceps": []}]
    assert location_counts(locations, {"bairro": "SE", "cep": "01000000"}) == (2, 2, 1, 1)
    assert location_counts(locations, {}) == (2, 0, 0, 0)


@pytest.fixture
def controlled_vectors(reference, tmp_path, monkeypatch):
    import shutil

    artifact_dir = tmp_path / "vetores"
    shutil.copytree(reference, artifact_dir)
    catalog = pd.read_parquet(artifact_dir / "catalog.parquet")
    vectors = np.array(
        [[1.0, 0.0] if i % 2 == 0 else [0.0, 1.0] for i in range(len(catalog))], dtype=np.float32
    )
    np.save(artifact_dir / "vectors.npy", vectors)
    np.save(artifact_dir / "vector_positions.npy", np.arange(len(catalog)))
    clusters = {
        municipality_code: {
            "linhas": g.index.to_numpy(),
            "alternativas": {2: {"centros": np.eye(2), "rotulos": g.index.to_numpy() % 2}},
        }
        for municipality_code, g in catalog.groupby("codigo_municipio")
    }
    joblib.dump(clusters, artifact_dir / "clusters.joblib")
    # Testa recuperaÃ§Ã£o/clusterizaÃ§Ã£o offline sem baixar ou importar PyTorch.
    encoder = SimpleNamespace(encode=lambda *a, **kw: np.array([[1.0, 0.0]], dtype=np.float32))
    monkeypatch.setitem(
        sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=lambda *a, **kw: encoder)
    )
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(set_num_threads=lambda _: None))
    return artifact_dir, catalog


@pytest.mark.parametrize("strategy", ["tfidf", "embeddings", "hybrid", "clusters"])
def test_deterministic_retrieval_features(controlled_vectors, strategy):
    artifact_dir, catalog = controlled_vectors
    r = Retriever(artifact_dir, catalog, strategy, cluster_count=2, probes=1)
    query = r.query("RUA BARSIL", ["RUA BARSIL"])
    statistics = {}
    result = r.retrieve("3502804", query, statistics=statistics)
    assert result == r.retrieve("3502804", query)
    assert all(catalog.iloc[i].codigo_municipio == "3502804" for i, _, _, _ in result)
    for index, lexical, _, sources in result:
        assert sources
        position = r.indexes["posicao_texto"][index]
        expected = (r.indexes["matriz"][position] @ query[0].T).toarray().max()
        assert lexical == pytest.approx(expected)
    if strategy == "clusters":
        assert all(index % 2 == 0 for index, _, _, _ in result)
        assert 0 < statistics["vetores_avaliados"] < statistics["universo"]
