"""Testes sem conta AWS, inclusive reentrega após falha."""

import json
from unittest.mock import Mock
from uuid import uuid4

import pytest

from deployment.sqs.client import collect, submit
from deployment.sqs.deploy import render
from deployment.sqs.worker import process


def test_fifo(tmp_path):
    client = Mock()
    client.get_queue_url.return_value = {"QueueUrl": "fila"}
    job = str(uuid4())
    batch = {"enderecos": [{"id": "01", "endereco": {"municipio": "Araçatuba"}}]}
    submit(client, batch, job)
    args = client.send_message.call_args.kwargs
    assert args["MessageDeduplicationId"] == job
    message = json.loads(args["MessageBody"])
    send = Mock()
    invoke = Mock(return_value={"statusCode": 200, "body": '[{"id":"01","erro":"uf"}]'})
    process(message, invoke, send)
    assert invoke.call_args.args[0]["rawPath"] == "/v1/padronizar/lote"
    sent = send.call_args.kwargs
    assert sent["MessageDeduplicationId"] == job
    client.receive_message.return_value = {"Messages": [{"Body": sent["MessageBody"], "ReceiptHandle": "r"}]}
    target = collect(client, tmp_path)
    assert json.loads(target.read_text())["resultados"][0]["erro"] == "uf"
    assert collect(client, tmp_path) == target
    assert client.delete_message.call_count == 2
    assert len(list(tmp_path.iterdir())) == 1


def test_failure():
    send = Mock()
    data = {"job_id": str(uuid4()), "lote": {"enderecos": [{"id": "01"}]}}
    with pytest.raises(RuntimeError):
        process(data, lambda _: {"statusCode": 503}, send)
    with pytest.raises(ValueError):
        process(data, lambda _: {"statusCode": 200, "body": "[]"}, send)
    send.assert_not_called()
    process(data, lambda _: {"statusCode": 422}, send)
    assert json.loads(send.call_args.kwargs["MessageBody"])["erro"] == "lote_invalido"


def test_template():
    source = render()
    assert "# WORKER_SOURCE" not in source
    assert "def handler(" in source and "BatchSize: 1" in source
    assert source.count("SqsManagedSseEnabled: true") == 3
