import csv
import hashlib
import io
import time
from decimal import Decimal
from unittest.mock import Mock

import pytest

from deployment.sqs import jobs


def test_internal_batch_limit(monkeypatch, engine):
    from fastapi.testclient import TestClient

    from address_standardizer.api import create_app

    assert jobs.SIZE == 100
    monkeypatch.setenv("CNEFE_PROVIDER", "aws_lambda")
    address = {"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BRASIL"}
    rows = [{"id": str(i), "endereco": address} for i in range(101)]
    with TestClient(create_app(engine)) as client:
        batch = {"enderecos": rows[:100], "max_correspondencias": 10}
        result = client.post("/internal/csv", json=batch)
        assert result.status_code == 200
        assert [r["id"] for r in result.json()] == [str(i) for i in range(100)]
        assert client.post("/internal/csv", json={"enderecos": rows}).status_code == 422
        assert client.post("/v1/padronizar/lote", json=batch).status_code == 422
    monkeypatch.setenv("CNEFE_PROVIDER", "huggingface")
    assert "/internal/csv" not in {route.path for route in create_app(engine).routes}


def test_csv():
    header = "id;uf;municipio;logradouro\n"
    line = "001;SP;Araçatuba;Rua Brasil\n"
    assert jobs.parse_csv((header + line).encode("utf-8-sig"))[0]["id"] == "001"
    with pytest.raises(ValueError):
        jobs.parse_csv((header + line * 2).encode())
    with pytest.raises(ValueError):
        jobs.parse_csv(header.encode())
    data = jobs.export(
        [
            {"id": "=1", "erro": "inválido"},
            {
                "id": "002",
                "resultado": {"situacao": "candidatos", "candidatos": [{"uf": "SP"}, {"uf": "RJ"}]},
            },
        ]
    )
    rows = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"))
    assert [row["id"] for row in rows] == ["'=1", "002", "002"]


def test_download(monkeypatch):
    table, s3 = Mock(), Mock()
    monkeypatch.setattr(jobs, "resources", lambda: (table, s3, "bucket"))
    token = "a" * 64
    secret = hashlib.sha256(token.encode()).hexdigest()
    item = {"secret": secret, "status": "processando", "expires": Decimal(int(time.time()) + 3600)}
    table.get_item.return_value = {"Item": item}
    event = {
        "headers": {"x-job-key": token},
        "requestContext": {"http": {"method": "GET"}},
        "rawPath": "/v1/jobs/" + secret[:32] + "/resultado",
    }
    assert jobs.route(event)[0] == 409
    item["status"] = "concluido"
    assert jobs.route(event)[0] == 200
    assert s3.generate_presigned_url.call_args.kwargs["ExpiresIn"] == 300
    event["headers"]["x-job-key"] = "b" * 64
    assert jobs.route(event)[0] == 404
    event["headers"]["x-job-key"] = token
    item["expires"] = Decimal(0)
    assert jobs.route(event)[0] == 404
    assert s3.generate_presigned_url.call_count == 1
