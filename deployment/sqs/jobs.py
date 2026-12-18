"""API de trabalhos e operações comuns ao consumidor, com dependências do runtime Lambda."""

import base64
import csv
import hashlib
import hmac
import io
import json
import os
import re
import time

SIZE = 100
GROUPS = 4
REQUIRED = {"id", "uf", "municipio", "logradouro"}
OPTIONAL = {"bairro", "cep", "numero", "complemento"}


def parse_csv(data):
    if not 0 < len(data) <= 1048576 or b"\x00" in data:
        raise ValueError("Arquivo vazio, inválido ou maior que 1 MiB.")
    text = data.decode("utf-8-sig")
    header = text.splitlines()[0] if text else ""
    reader = csv.DictReader(
        io.StringIO(text, newline=""), delimiter=";" if ";" in header else ",", strict=True
    )
    fields = reader.fieldnames or []
    if not REQUIRED <= set(fields) <= REQUIRED | OPTIONAL or len(fields) != len(set(fields)):
        raise ValueError("Verifique os nomes das colunas.")
    rows, seen = [], set()
    for row in reader:
        key = (row.get("id") or "").strip()
        if None in row or not 1 <= len(key) <= 150 or key in seen or len(rows) >= 1000:
            raise ValueError("Use até 1.000 registros com IDs únicos e colunas válidas.")
        seen.add(key)
        rows.append(
            {"id": key, "endereco": {k: (v or "").strip() or None for k, v in row.items() if k != "id"}}
        )
    if not rows:
        raise ValueError("Inclua pelo menos um endereço.")
    return rows


def cell(value):
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    # Evita interpretar campos enviados pelo usuário como fórmulas na planilha.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export(rows):
    fields = (
        "id situacao erro avisos_consulta versoes ordem uf municipio distrito "
        "subdistrito bairro tipo_logradouro titulo_logradouro nome_logradouro logradouro "
        "numero_formatado complemento_formatado probabilidade score_ordenacao baixa_confianca correspondencias origem_campos "
        "origens_recuperacao_municipio origens_recuperacao_logradouro avisos"
    ).split()
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(fields)
    for item in rows:
        result = item.get("resultado") or {}
        for rank, candidate in enumerate(result.get("candidatos") or [{}], 1):
            row = {
                **candidate,
                "id": item["id"],
                "erro": item.get("erro"),
                "ordem": rank if candidate else "",
                "situacao": result.get("situacao", "erro"),
                "numero_formatado": result.get("numero_formatado"),
                "complemento_formatado": result.get("complemento_formatado"),
                "avisos_consulta": result.get("avisos"),
                "versoes": result.get("versoes"),
            }
            writer.writerow([cell(row.get(key)) for key in fields])
    return output.getvalue().encode("utf-8-sig")


def resources():
    import boto3
    from botocore.config import Config

    return (
        boto3.resource("dynamodb").Table(os.environ["TABLE"]),
        boto3.client(
            "s3",
            config=Config(signature_version="s3v4", s3={"us_east_1_regional_endpoint": "regional"}),
            endpoint_url="https://s3." + os.environ["AWS_REGION"] + ".amazonaws.com",
        ),
        os.environ["FILES"],
    )


def read_job(table, job):
    return table.get_item(Key={"job_id": job}, ConsistentRead=True).get("Item")


def submit(table, s3, bucket, job, secret, data, limit):
    import boto3

    rows = parse_csv(data)
    if not 1 <= limit <= 10:
        raise ValueError("Limite inválido")
    digest = hashlib.sha256(data).hexdigest()
    item = dict(
        job_id=job,
        secret=secret,
        digest=digest,
        limite=limit,
        tamanho_lote=SIZE,
        total=len(rows),
        processados=0,
        falhas=0,
        expires=int(time.time()) + 86400,
        status="aguardando",
        done={},
    )
    try:
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(job_id)")
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        item = read_job(table, job)
        if (item["secret"], item["digest"], item["limite"]) != (secret, digest, limit) or item[
            "expires"
        ] <= time.time():
            return 409, {"erro": "Identificador indisponível"}
        if item.get("queued"):
            return 202, {"job_id": job, "total": len(rows)}
    s3.put_object(Bucket=bucket, Key=job + "/entrada.csv", Body=data, ContentType="text/csv")
    queue = boto3.client("sqs")
    # Repetir o POST com a mesma chave permite concluir uma publicação interrompida.
    size = int(item.get("tamanho_lote", 20))
    for index, start in enumerate(range(0, len(rows), size)):
        queue.send_message(
            QueueUrl=os.environ["INPUT"],
            # Grupos compartilhados limitam também o paralelismo entre arquivos.
            MessageGroupId=f"csv-{index % GROUPS}",
            MessageDeduplicationId=f"{job}-{start}",
            MessageBody=json.dumps(dict(job_id=job, start=start)),
        )
    table.update_item(
        Key={"job_id": job}, UpdateExpression="SET queued=:yes", ExpressionAttributeValues={":yes": True}
    )
    return 202, {"job_id": job, "total": len(rows)}


def consume(message, invoke, make_event, attempt):
    table, s3, bucket = resources()
    job = message["job_id"]
    start = message["start"]
    item = read_job(table, job)
    if not item or item["expires"] <= time.time() or item["status"] in ("falhou", "concluido"):
        return
    key = {"job_id": job}
    # Trabalhos iniciados antes da atualização continuam usando os blocos originais.
    size = int(item.get("tamanho_lote", 20))
    try:
        if str(start) not in item["done"]:
            raw = s3.get_object(Bucket=bucket, Key=job + "/entrada.csv")["Body"].read()
            if hashlib.sha256(raw).hexdigest() != item["digest"]:
                raise RuntimeError("Entrada alterada")
            rows = parse_csv(raw)[start : start + size]
            batch = {"enderecos": rows, "max_correspondencias": int(item["limite"])}
            event = make_event(batch, job)
            event["rawPath"] = event["requestContext"]["http"]["path"] = "/internal/csv"
            response = invoke(event)
            if response["statusCode"] != 200:
                raise RuntimeError("Erro na inferência")
            body = response["body"]
            results = json.loads(base64.b64decode(body) if response.get("isBase64Encoded") else body)
            if [r["id"] for r in results] != [r["id"] for r in rows]:
                raise RuntimeError("Lote incompleto")
            failures = sum(bool(r.get("erro")) for r in results)
            s3.put_object(Bucket=bucket, Key=f"{job}/{start}.json", Body=json.dumps(results).encode())
            # A marca e os contadores mudam na mesma escrita, inclusive após reentrega.
            item = table.update_item(
                Key=key,
                UpdateExpression="SET done.#part=:yes, #s=:s ADD processados :n, falhas :f",
                ConditionExpression="attribute_not_exists(done.#part) AND #s IN (:waiting, :s)",
                ExpressionAttributeNames={"#part": str(start), "#s": "status"},
                ExpressionAttributeValues={
                    ":yes": True,
                    ":waiting": "aguardando",
                    ":s": "processando",
                    ":n": len(rows),
                    ":f": failures,
                },
                ReturnValues="ALL_NEW",
            )["Attributes"]
        # ALL_NEW inclui as somas atômicas dos outros grupos. O último a
        # terminar reúne os fragmentos pelo deslocamento original no arquivo.
        if item["processados"] == item["total"]:

            def parts():
                for pos in range(0, int(item["total"]), size):
                    yield from json.load(s3.get_object(Bucket=bucket, Key=f"{job}/{pos}.json")["Body"])

            s3.put_object(
                Bucket=bucket,
                Key=job + "/resultado.csv",
                Body=export(parts()),
                ContentType="text/csv; charset=utf-8",
                ContentDisposition='attachment; filename="resultado.csv"',
            )
            table.update_item(
                Key=key,
                UpdateExpression="SET #s=:s",
                ConditionExpression="#s=:running",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":s": "concluido", ":running": "processando"},
            )
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        # Outra entrega confirmou o bloco ou o trabalho já foi encerrado.
        current = read_job(table, job)
        if current and (current["status"] in ("falhou", "concluido") or str(start) in current["done"]):
            return
        raise
    except Exception:
        if attempt >= 3:
            table.update_item(
                Key=key,
                UpdateExpression="SET #s=:s",
                ExpressionAttributeNames={"#s": "status"},
                ConditionExpression="#s <> :finished",
                ExpressionAttributeValues={":s": "falhou", ":finished": "concluido"},
            )
        raise


def route(event):
    headers = event["headers"]
    token = headers.get("x-job-key", "")
    if not re.fullmatch("[a-f0-9]{64}", token):
        return 403, {"erro": "Chave inválida"}
    secret = hashlib.sha256(token.encode()).hexdigest()
    job = secret[:32]
    path = event["rawPath"]
    method = event["requestContext"]["http"]["method"]
    table, s3, bucket = resources()
    if method == "POST" and path == "/v1/jobs":
        body = event.get("body") or ""
        data = base64.b64decode(body) if event.get("isBase64Encoded") else body.encode()
        return submit(table, s3, bucket, job, secret, data, int(headers.get("x-max-correspondencias", "10")))
    root = "/v1/jobs/" + job
    if method != "GET" or path not in (root, root + "/resultado"):
        return 404, {"erro": "Trabalho não encontrado"}
    item = read_job(table, job)
    if not item or not hmac.compare_digest(item["secret"], secret) or item["expires"] <= time.time():
        return 404, {"erro": "Trabalho inexistente ou expirado"}
    if path == root:
        return 200, {k: item[k] for k in ("job_id", "status", "total", "processados", "falhas", "expires")}
    if item["status"] != "concluido":
        return 409, {"erro": "Resultado indisponível"}
    link = s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": bucket, "Key": job + "/resultado.csv"},
        ExpiresIn=max(1, min(300, int(item["expires"]) - int(time.time()))),
    )
    return 200, {"url": link}


def http(event, context):
    try:
        code, data = route(event)
    except (ValueError, csv.Error):
        code, data = 400, {"erro": "Verifique o CSV UTF-8, colunas, IDs únicos e limites."}
    except Exception:
        code, data = 503, {"erro": "Tente novamente com a mesma chave."}
    return {
        "statusCode": code,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(data, default=int),
    }
