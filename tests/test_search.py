import json
import sqlite3
from pathlib import Path

import pytest

from address_standardizer.normalization import compare_field, format_number, normalize, street_hypotheses
from address_standardizer.schemas import AddressInput


def test_public_openapi_matches_documentation(client):
    contract = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
    assert client.get("/openapi.json").json() == json.loads(contract.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "number,expected",
    [
        (" 001-a / 02 ", "1-A / 02"),
        ("  s/n  ", "S/N"),
        ("  0 a  ", "A"),
        (" 000  0012   b ", "12 B"),
        ("000", None),
        ("000A", "A"),
        (None, None),
        ("", None),
    ],
)
def test_number_formatting(number, expected):
    assert format_number(number) == expected


def test_conservative_normalization():
    assert normalize("  Rua  São  João ") == "RUA SAO JOAO"
    assert normalize("Rua A-1") != normalize("Rua A1")
    assert compare_field("R. BRASIL", "RUA BRASIL", approximate=True) == "aproximado"
    assert compare_field("Rua Brasil", "RUA BRASIL") == "exato_normalizado"


def test_ambiguous_hypotheses():
    h = street_hypotheses("R. Prof. MARIA", {"RUA"}, {"PROFESSOR", "PROFESSORA"})
    assert {"PROFESSOR", "PROFESSORA"} <= {x["titulo"] for x in h}
    assert any(not x["titulo"] for x in h)


def test_aggregation_and_territorial_links(reference):
    with sqlite3.connect(reference / "reference.sqlite") as database:
        assert database.execute("SELECT COUNT(*) FROM logradouros").fetchone()[0] == 21
        assert database.execute("SELECT COUNT(*) FROM localizacoes").fetchone()[0] == 24
        ids = database.execute(
            "SELECT l.id FROM localizacoes l JOIN logradouros r ON l.logradouro_id=r.id WHERE r.codigo_municipio='3502804' AND r.nome='BRASIL' AND l.bairro='CENTRO'"
        ).fetchall()
        assert len(ids) == 1
        assert database.execute(
            "SELECT cep FROM ceps WHERE localizacao_id=? ORDER BY cep", ids[0]
        ).fetchall() == [("16010000",), ("16010009",)]
        assert (
            database.execute(
                "SELECT distrito FROM localizacoes WHERE codigo_distrito='350280410'"
            ).fetchone()[0]
            == "Araçatuba - Outro"
        )
        assert (
            database.execute(
                "SELECT distrito FROM localizacoes WHERE codigo_distrito='350280499'"
            ).fetchone()[0]
            is None
        )
    quality = json.loads((reference / "quality.json").read_text())
    assert quality["nome_ausente_descartado"] == 1
    assert quality["distrito_sem_vinculo_em_linhas_distintas_por_bloco"] == 3


def test_exact_multiple_locations(engine):
    r = engine.standardize(AddressInput(uf="SP", municipio="Araçatuba", logradouro="RUA BRASIL"))
    assert r.situacao == "correspondencia_exata_logradouro"
    assert {c.bairro for c in r.candidatos} == {"CENTRO", "VILA NOVA"}
    assert all(c.probabilidade is None for c in r.candidatos)
    assert all(c.correspondencias["logradouro"] == "exato_literal" for c in r.candidatos)
    assert all(c.correspondencias["distrito"] == "nao_comparado" for c in r.candidatos)


@pytest.mark.parametrize("street", ["R. BRASIL", "RUA BARSIL", "RUA BRAASIL", "BRASIL"])
def test_approximate_search(engine, street):
    r = engine.standardize(AddressInput(uf="sp", municipio="aracatuba", logradouro=street))
    assert r.candidatos[0].nome_logradouro == "BRASIL"
    assert r.candidatos[0].baixa_confianca
    assert r.candidatos[0].correspondencias["logradouro"] == "aproximado"


def test_missing_title(engine):
    r = engine.standardize(AddressInput(uf="SP", municipio="Araçatuba", logradouro="RUA JOAO SILVA"))
    assert r.candidatos[0].titulo_logradouro == "DOUTOR"
    assert r.candidatos[0].correspondencias["titulo_logradouro"] == "nao_comparado"


def test_ambiguous_decompositions_preserved(engine):
    response = engine.standardize(
        AddressInput(uf="SP", municipio="Araçatuba", logradouro="RUA PROFESSORA MARIA")
    )
    assert len(response.candidatos) == 2
    assert {c.titulo_logradouro for c in response.candidatos} == {"", "PROFESSORA"}


def test_auxiliary_evidence_does_not_filter(engine):
    r = engine.standardize(
        AddressInput(
            uf="SP",
            municipio="Araçatuba",
            logradouro="RUA BRASIL",
            bairro="BAIRRO DIVERGENTE",
            cep="99999-999",
        )
    )
    assert len(r.candidatos) == 2
    assert all(c.correspondencias["cep"] == "divergente" for c in r.candidatos)
    assert all("evidencia_auxiliar_divergente" in c.avisos for c in r.candidatos)


def test_postcode_ranks_without_filtering(engine):
    r = engine.standardize(
        AddressInput(uf="SP", municipio="Araçatuba", logradouro="RUA BRASIL", cep="16020-000")
    )
    assert len(r.candidatos) == 2
    assert r.candidatos[0].bairro == "VILA NOVA"


def test_approximate_municipality_hierarchy(engine):
    r = engine.standardize(AddressInput(uf="SP", municipio="Aracatuuba", logradouro="RUA BRASIL"))
    assert r.situacao == "candidatos"
    assert r.candidatos[0].municipio == "Araçatuba"
    assert r.candidatos[0].correspondencias["municipio"] == "aproximado"
    assert all(c.uf == "SP" for c in r.candidatos)


def test_outside_coverage(engine):
    r = engine.standardize(AddressInput(uf="SP", municipio="São Paulo", logradouro="RUA BRASIL"))
    assert r.situacao == "fora_cobertura"
    assert r.candidatos == []


@pytest.mark.parametrize("street", ["RUA BRASIL", "RUA BARSIL"])
def test_number_invariance(engine, street):
    input_data = dict(uf="SP", municipio="Araçatuba", logradouro=street)
    before = engine.standardize(AddressInput(**input_data)).model_dump()
    for number in ("001", "a-2 / 0", "S/N", "999999"):
        after = engine.standardize(AddressInput(**input_data, numero=number)).model_dump()
        assert before["candidatos"] == after["candidatos"]
        assert before["avisos"] == after["avisos"]


def test_http_contract(client):
    r = client.post(
        "/v1/padronizar",
        json={"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BRASIL", "numero": " 001 a "},
    )
    assert r.status_code == 200
    assert r.json()["numero_formatado"] == "1 A"
    assert "COD_UNICO_ENDERECO" not in r.text
    assert "logradouro_id" not in r.text
    assert client.get("/docs").status_code == 200
    assert client.get("/prontidao").status_code == 200
    assert "cnefe_" in client.get("/metricas").text


@pytest.mark.parametrize(
    "change",
    [
        {"uf": "XX"},
        {"numero": 123},
        {"municipio": " "},
        {"complemento": 123},
        {"campo_desconhecido": "APTO"},
    ],
)
def test_invalid_input(client, change):
    r = client.post(
        "/v1/padronizar", json={"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BRASIL", **change}
    )
    assert r.status_code == 422
    assert "RUA BRASIL" not in r.text


def test_complement_is_only_formatted(client):
    query = {"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BARSIL"}
    original = client.post("/v1/padronizar", json=query).json()
    assert original["complemento_formatado"] is None
    result = client.post(
        "/v1/padronizar", json={**query, "numero": " 001  b ", "complemento": " 000  bloco  ç\t apto 03-A  "}
    ).json()
    assert result["numero_formatado"] == "1 B"
    assert result["complemento_formatado"] == "BLOCO Ç APTO 03-A"
    assert result["tratamento_complemento"] == "apenas_formatado"
    assert result["candidatos"] == original["candidatos"]


def test_logs_exclude_addresses(client, caplog):
    import logging

    from address_standardizer.api import LOG

    LOG.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.INFO, logger="cnefe.api"):
            client.post(
                "/v1/padronizar", json={"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA SEGREDO"}
            )
    finally:
        LOG.removeHandler(caplog.handler)
    assert "RUA SEGREDO" not in caplog.text
    assert "consulta" in caplog.text


def test_batch_preserves_order_and_reports_invalid_address(client):
    address = {"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BRASIL"}
    item = {"id": "001", "endereco": address}
    invalid = {"id": "002", "endereco": {**address, "cep": "inválido"}}
    endpoint = "/v1/padronizar/lote"
    response = client.post(endpoint, json={"enderecos": [item, invalid, {**item, "id": "003"}]})
    assert response.status_code == 200
    rows = response.json()
    assert [row["id"] for row in rows] == ["001", "002", "003"]
    individual = client.post("/v1/padronizar", json=address).json()
    assert rows[0]["resultado"] == rows[2]["resultado"] == individual
    assert rows[1]["erro"] is None
    assert rows[1]["resultado"] == {**individual, "avisos": [*individual["avisos"], "cep_invalido_ignorado"]}
    assert client.post(endpoint, json={"enderecos": [item] * 21}).status_code == 422


@pytest.mark.parametrize("cep", ["12X", "1" * 60, 12345678, "01234-56", None, "", "  "])
def test_bad_postcode_only_changes_warning(client, cep):
    endpoint = "/v1/padronizar"
    address = {"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BARSIL"}
    expected = client.post(endpoint, json=address).json()
    response = client.post(endpoint, json={**address, "cep": cep})
    assert response.status_code == 200
    if cep is not None and str(cep).strip():
        expected["avisos"].append("cep_invalido_ignorado")
    assert response.json() == expected
