import shutil
import sqlite3

import pytest
from fastapi.testclient import TestClient

from address_standardizer.api import create_app
from address_standardizer.national import NationalEngine
from address_standardizer.schemas import AddressInput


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
