import shutil
import sqlite3
from collections import defaultdict
from unittest.mock import Mock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from address_standardizer.api import create_app
from address_standardizer.municipal_storage import MunicipalStorageEngine
from address_standardizer.national import NationalEngine
from address_standardizer.schemas import AddressInput


def test_street_embedding_once_per_query(reference, monkeypatch):
    engine = MunicipalStorageEngine(reference)
    cities = [engine.search_municipalities("SP", name)[0] for name in ("Aracatuba", "Birigui", "Campinas")]
    monkeypatch.setattr(engine, "search_municipalities", lambda *_: cities)
    encoder = Mock()
    encoder.encode.return_value = np.array([[1.0, 0.0]])
    engine.recuperador.encoder = encoder
    engine.dense_positions = defaultdict(int)
    engine.vectors = np.array([[1.0, 0.0]])
    query = AddressInput(uf="SP", municipio="Aracatuuba", logradouro="RUA BRASIL")
    engine.retrieve_internal(query)
    encoder.encode.assert_not_called()
    typo = query.model_copy(update={"logradouro": "RUA BARSIL"})
    first = engine.retrieve_internal(typo)
    encoder.encode.assert_called_once_with(["RUA BARSIL"], normalize_embeddings=True, show_progress_bar=False)
    assert engine.retrieve_internal(typo) == first
    assert encoder.encode.call_count == 2

    # Reproduz o cálculo anterior por município e compara a resposta ranqueada.
    shared = engine.standardize(typo)
    approximate = engine.approximate

    def separate(db, code, street, vector):
        fresh = encoder.encode([street], normalize_embeddings=True, show_progress_bar=False)[0]
        return approximate(db, code, street, fresh)

    monkeypatch.setattr(engine, "approximate", separate)
    assert engine.standardize(typo) == shared
    assert encoder.encode.call_count == 7


def test_national_routes_by_state(reference, tmp_path):
    root = tmp_path / "national"
    root.mkdir()
    shutil.copytree(reference, root / "SP")
    engine = NationalEngine(root)
    query = AddressInput(uf="SP", municipio="Araçatuba", logradouro="RUA BRASIL")
    assert engine.standardize(query).candidatos[0].municipio == "Araçatuba"
    missing = engine.standardize(query.model_copy(update={"uf": "AC", "numero": " 001 "}))
    assert missing.situacao == "fora_cobertura"
    assert missing.numero_formatado == "001"
    assert set(engine.engines) == {"SP"}


def test_selective_matches_full_state(reference, tmp_path):
    root = tmp_path / "national"
    root.mkdir()
    shutil.copytree(reference, root / "SP")
    selective = NationalEngine(root)
    full = NationalEngine(root, selective=False)
    for municipality in ("Araçatuba", "Aracatuuba"):
        for street in ("RUA BRASIL", "RUA BARSIL"):
            query = AddressInput(uf="SP", municipio=municipality, logradouro=street)
            assert selective.standardize(query) == full.standardize(query)


def test_national_api_preloads_before_readiness(reference, tmp_path, monkeypatch):
    root = tmp_path / "national"
    root.mkdir()
    shutil.copytree(reference, root / "SP")
    monkeypatch.setenv("CNEFE_NATIONAL_ROOT", str(root))
    monkeypatch.setenv("CNEFE_STRATEGY", "tfidf")
    monkeypatch.setenv("CNEFE_SQLITE_IN_MEMORY", "1")
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/prontidao").json()["ufs_disponiveis"] == ["SP"]
        assert set(app.state.engine.engines) == {"SP"}
        assert app.state.engine.index_loads == 1
        state = app.state.engine.engines["SP"]
        db = state.memory_db
        assert db is not None
        assert db.execute("PRAGMA database_list").fetchone()[2] == ""
        assert db.execute("PRAGMA query_only").fetchone()[0] == 1
        assert not db.execute("PRAGMA index_info(logradouro_municipio_id)").fetchall()
        for street in ("RUA BRASIL", "RUA BARSIL"):
            query = AddressInput(uf="SP", municipio="Araçatuba", logradouro=street)
            response = client.post("/v1/padronizar", json=query.model_dump())
            timing = response.headers["Server-Timing"]
            assert all(
                f"{name};dur=" in timing for name in ("api", "fila", "sqlite_exato", "sqlite_localizacoes")
            )
            if street == "RUA BARSIL":
                assert "sqlite_catalogo;dur=" in timing and "tfidf;dur=" in timing
            actual = response.json()
            expected = NationalEngine(root).standardize(query).model_dump()
            assert actual["versoes"].pop("sqlite") == "memoria"
            assert actual == expected
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        db.execute("SELECT 1")
