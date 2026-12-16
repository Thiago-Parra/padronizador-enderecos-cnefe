"""Ensaio isolado em Ohio. Não altera a função nacional ou seus aliases."""

import argparse
import base64
import hashlib
import json
import re
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import requests

from deployment.check import CASES, HF, SCORE_TOLERANCE, compare, compatible_versions, invoke
from deployment.sqs.worker import request_event


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def variant(data):
    """Equivale a acrescentar LABEL e ENV ao Dockerfile, sem reconstruir as camadas."""
    spec = json.loads(data)
    config = spec["config"]
    config["Labels"] = {**(config.get("Labels") or {}), "com.amazonaws.lambda.feature.snapstart": "Allow"}
    config["Env"] = [v for v in config["Env"] if not v.startswith("AWS_LWA_ASYNC_INIT=")]
    config["Env"].append("AWS_LWA_ASYNC_INIT=false")
    return json.dumps(spec, separators=(",", ":")).encode()


def image(ecr, uri, tag, cleanup):
    location, original = uri.split("@")
    repo = location.split("/", 1)[1]
    manifest = ecr.batch_get_image(repositoryName=repo, imageIds=[{"imageDigest": original}])["images"][0]
    if digest(manifest["imageManifest"].encode()) != original:
        raise ValueError("Manifesto divergente")
    body = json.loads(manifest["imageManifest"])
    config = body["config"]
    url = ecr.get_download_url_for_layer(repositoryName=repo, layerDigest=config["digest"])["downloadUrl"]
    data = requests.get(url, timeout=20).content
    if digest(data) != config["digest"]:
        raise ValueError("Configuração divergente")
    blob = variant(data)
    args = dict(repositoryName=repo, uploadId=ecr.initiate_layer_upload(repositoryName=repo)["uploadId"])
    ecr.upload_layer_part(**args, partFirstByte=0, partLastByte=len(blob) - 1, layerPartBlob=blob)
    try:
        ecr.complete_layer_upload(**args, layerDigests=[digest(blob)])
    except ecr.exceptions.LayerAlreadyExistsException:
        # A camada pode persistir no ECR após a exclusão da tag de um ensaio.
        pass
    config.update(digest=digest(blob), size=len(blob))
    result = ecr.put_image(repositoryName=repo, imageTag=tag, imageManifest=json.dumps(body))
    cleanup.callback(ecr.batch_delete_image, repositoryName=repo, imageIds=[{"imageTag": tag}])
    return location + "@" + result["image"]["imageId"]["imageDigest"]


def wait(client, name, version):
    start = time.monotonic()
    while time.monotonic() - start < 900:
        info = client.get_function_configuration(FunctionName=name, Qualifier=version)
        if info["State"] == "Active":
            return info
        if info["State"] != "Pending":
            raise RuntimeError((info["State"], info.get("StateReason")))
        time.sleep(8)
    raise TimeoutError("A versão não ficou ativa em 15 minutos")


def create(client, config, name, uri, snap, cleanup):
    print("Criando", name, flush=True)
    params = {
        k: config[k]
        for k in ("MemorySize", "Timeout", "Architectures", "LoggingConfig", "Role", "Environment")
    }
    client.create_function(
        FunctionName=name,
        PackageType="Image",
        Code={"ImageUri": uri},
        SnapStart={"ApplyOn": "PublishedVersions" if snap else "None"},
        **params,
    )
    cleanup.callback(client.delete_function, FunctionName=name)
    wait(client, name, "$LATEST")
    version = client.publish_version(FunctionName=name)["Version"]
    state = wait(client, name, version)
    if snap and state["SnapStart"]["OptimizationStatus"] != "On":
        raise RuntimeError("Versão sem otimização")
    print(name, version, state["SnapStart"], flush=True)
    return name + ":" + version


def call(client, target, batch):
    start = time.perf_counter()
    if target == "hf":
        result = invoke(HF, "/v1/padronizar/lote", batch)
        logs = ""
    else:
        event = request_event(batch, uuid4().hex)
        response = client.invoke(FunctionName=target, LogType="Tail", Payload=json.dumps(event).encode())
        logs = base64.b64decode(response["LogResult"]).decode(errors="replace")
        value = json.load(response["Payload"])
        if "FunctionError" in response or value.get("statusCode") != 200:
            raise RuntimeError(
                (response.get("FunctionError"), value.get("errorType"), value.get("statusCode"))
            )
        result = json.loads(
            base64.b64decode(value["body"]) if value.get("isBase64Encoded") else value["body"]
        )
    times = {"cliente_ms": round(1000 * (time.perf_counter() - start), 2)}
    for field in ("Init Duration", "Restore Duration", "Billed Duration", "Max Memory Used"):
        match = re.search(field + r":\s*([\d.]+)", logs)
        if match:
            times[field] = float(match[1])
    if len(result) != len(batch["enderecos"]) or any(not r.get("resultado") for r in result):
        raise ValueError("Resposta incompleta")
    return times, result


def run():
    import boto3
    from botocore.config import Config

    session = boto3.Session(region_name="us-east-2")
    plan = session.client("freetier").get_account_plan_state()
    if plan["accountPlanType"] != "FREE" or plan["accountPlanStatus"] != "ACTIVE":
        raise RuntimeError("Experimento previsto para a conta gratuita")
    client = session.client("lambda", config=Config(read_timeout=260, retries={"total_max_attempts": 1}))
    source = client.get_function(FunctionName="cnefe-national-api")
    config = source["Configuration"]
    uri = source["Code"]["ResolvedImageUri"]
    if config["MemorySize"] != 3008 or config["EphemeralStorage"]["Size"] != 512:
        raise ValueError("Perfil nacional inesperado")
    tag = "cnefe-snap-" + uuid4().hex[:10]
    output = Path("results") / (tag + ".json")
    output.parent.mkdir(exist_ok=True)
    report = {"digest": uri.split("@")[1], "medidas": []}
    with ExitStack() as cleanup:
        test = image(session.client("ecr"), uri, tag, cleanup)
        snap = create(client, config, tag, test, True, cleanup)
        baseline = create(client, config, tag + "-base", uri, False, cleanup)
        for i in range(7):
            batch = {"enderecos": [{"id": "1", "endereco": CASES[1 + i % 2]}]}
            reference = None
            for label, target in (("lambda", baseline), ("snapstart", snap), ("hf", "hf")):
                times, result = call(client, target, batch)
                if reference is None:
                    reference = result
                delta, same = compare(reference, result)
                if delta > SCORE_TOLERANCE or not (same or compatible_versions(reference, result)):
                    raise ValueError("Respostas divergentes")
                row = dict(provedor=label, rodada=i, delta=delta, **times)
                print(row, flush=True)
                report["medidas"].append(row)
                output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executar", action="store_true", required=True)
    parser.parse_args()
    run()
