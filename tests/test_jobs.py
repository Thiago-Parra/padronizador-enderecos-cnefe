import csv
import hashlib
import io
import json
import sys
import time
from decimal import Decimal
from unittest.mock import Mock

import pytest

from deployment.sqs import jobs
from deployment.sqs.worker import request_event


def test_parallel_jobs(monkeypatch):
    table, s3, queue = Mock(), Mock(), Mock()
    monkeypatch.setitem(sys.modules, "boto3", Mock(client=Mock(return_value=queue)))
    monkeypatch.setenv("INPUT", "fifo")
    monkeypatch.setattr(jobs, "resources", lambda: (table, s3, "files"))
    data = (
        "id;uf;municipio;logradouro\n" + "".join(f"{i};SP;Campinas;Rua Brasil\n" for i in range(1000))
    ).encode()
    jobs.submit(table, s3, "files", "job", "key", data, 10)
    messages = [call.kwargs for call in queue.send_message.call_args_list]
    assert [m["MessageGroupId"] for m in messages] == [f"csv-{i % 4}" for i in range(10)]
    item = table.put_item.call_args.kwargs["Item"]
    table.get_item.return_value = {"Item": item}
    files = {"job/entrada.csv": data}
    s3.get_object.side_effect = lambda **kw: {"Body": io.BytesIO(files[kw["Key"]])}
    s3.put_object.side_effect = lambda **kw: files.update({kw["Key"]: kw["Body"]})

    def update(**kw):
        values = kw["ExpressionAttributeValues"]
        item["status"] = values[":s"]
        if ":n" in values:
            item["done"][kw["ExpressionAttributeNames"]["#part"]] = True
            item["processados"] += values[":n"]
        return {"Attributes": item}

    def invoke(event):
        batch = json.loads(event["body"])
        assert len(batch["enderecos"]) == 100
        return {"statusCode": 200, "body": json.dumps([{"id": r["id"]} for r in batch["enderecos"]])}

    table.update_item.side_effect = update
    for i in (3, 3, 2, 1, 0, 7, 6, 5, 4, 9, 8):
        jobs.consume(json.loads(messages[i]["MessageBody"]), invoke, request_event, 1)
    assert item["status"] == "concluido" and item["processados"] == 1000
    rows = csv.DictReader(io.StringIO(files["job/resultado.csv"].decode("utf-8-sig")), delimiter=";")
    assert [r["id"] for r in rows] == [str(i) for i in range(1000)]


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
