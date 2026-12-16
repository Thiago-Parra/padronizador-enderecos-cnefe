"""Consumidor FIFO. O código é incorporado à pilha pelo script de implantação."""

import base64
import json
import os
import time
from uuid import UUID


def request_event(batch, job):
    # Mesmo contrato HTTP v2 usado pelo Lambda Web Adapter, sem expor outra URL.
    path = "/v1/padronizar/lote"
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": "localhost", "content-type": "application/json"},
        "requestContext": {
            "domainName": "localhost",
            "requestId": job,
            "routeKey": "$default",
            "stage": "$default",
            "timeEpoch": 0,
            "http": {
                "method": "POST",
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "127.0.0.1",
                "userAgent": "cnefe-sqs",
            },
        },
        "body": json.dumps(batch),
        "isBase64Encoded": False,
    }


def process(message, invoke, send):
    job = str(UUID(message["job_id"]))
    batch = message["lote"]
    response = invoke(request_event(batch, job))
    status = response["statusCode"]
    if status == 422:
        result = {"job_id": job, "erro": "lote_invalido"}
    elif status == 200:
        body = response["body"]
        rows = json.loads(base64.b64decode(body) if response.get("isBase64Encoded") else body)
        if [r["id"] for r in rows] != [item["id"] for item in batch["enderecos"]]:
            raise ValueError("Resposta incompleta")
        result = {"job_id": job, "resultados": rows}
    else:
        raise RuntimeError("Falha na função nacional")
    send(
        MessageBody=json.dumps(result, ensure_ascii=False, separators=(",", ":")),
        MessageGroupId=job,
        MessageDeduplicationId=job,
    )


def api_target():
    """Após o prazo, inclusive em contêineres aquecidos, volta ao destino original."""
    target = os.getenv("SNAP_API")
    until = os.getenv("SNAP_UNTIL", "0")
    if target and until.isdecimal() and time.time() < int(until):
        return target
    return os.environ["API"]


def handler(event, context):
    import boto3
    from botocore.config import Config

    client = boto3.client("lambda", config=Config(read_timeout=255, retries={"total_max_attempts": 1}))
    queue = boto3.client("sqs")

    def invoke(payload):
        response = client.invoke(FunctionName=api_target(), Payload=json.dumps(payload).encode())
        if "FunctionError" in response:
            raise RuntimeError("Falha na inferência")
        return json.load(response["Payload"])

    # BatchSize=1. Somente confirme a entrada depois de persistir a resposta.
    try:
        [record] = event["Records"]
        message = json.loads(record["body"])
        if "start" in message:
            # O empacotador inclui jobs.py no mesmo módulo Lambda.
            return globals()["consume"](
                message, invoke, request_event, int(record["attributes"]["ApproximateReceiveCount"])
            )
        process(
            message,
            invoke,
            lambda **args: queue.send_message(QueueUrl=os.environ["OUTPUT"], **args),
        )
    except Exception:
        # Não registrar mensagens, respostas ou endereços no CloudWatch.
        raise RuntimeError("Processamento assíncrono falhou") from None
