import sys
from types import SimpleNamespace

import joblib
import numpy as np
import pandas as pd
import pytest

from address_standardizer.retrieval import Retriever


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
    # Testa recuperação/clusterização offline sem baixar ou importar PyTorch.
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
    assert all(catalog.iloc[i].codigo_municipio == "3502804" for i, _, _ in result)
    for index, lexical, _ in result:
        position = r.indexes["posicao_texto"][index]
        expected = (r.indexes["matriz"][position] @ query[0].T).toarray().max()
        assert lexical == pytest.approx(expected)
    if strategy == "clusters":
        assert all(index % 2 == 0 for index, _, _ in result)
        assert 0 < statistics["vetores_avaliados"] < statistics["universo"]
