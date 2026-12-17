"""Compara leituras municipais em versões temporárias sem URL pública."""

import argparse
import base64
import gzip
import io
import json
import re
import tarfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import requests

from deployment.aws.snapstart import create, digest
from deployment.check import SCORE_TOLERANCE, compare
from deployment.sqs.worker import request_event

CASES = [
    ("SP", "s paulo"),
    ("SP", "São Paulo"),
    ("RJ", "Rio de Janeiro"),
    ("PR", "Curitiba"),
    ("SP", "Campinas"),
    ("SP", "Araçatuba"),
    ("SP", "s paulo"),
]


def upload(ecr, repo, data):
    args = dict(repositoryName=repo, uploadId=ecr.initiate_layer_upload(repositoryName=repo)["uploadId"])
    ecr.upload_layer_part(**args, partFirstByte=0, partLastByte=len(data) - 1, layerPartBlob=data)
    try:
        ecr.complete_layer_upload(**args, layerDigests=[digest(data)])
    except ecr.exceptions.LayerAlreadyExistsException:
        pass


def build(ecr, uri, tag, stack):
    location, sha = uri.split("@")
    repo = location.split("/", 1)[1]
    raw = ecr.batch_get_image(repositoryName=repo, imageIds=[dict(imageDigest=sha)])["images"][0][
        "imageManifest"
    ]
    if digest(raw.encode()) != sha:
        raise ValueError("Manifesto divergente")
    manifest = json.loads(raw)
    original = manifest["config"]["digest"]
    data = requests.get(
        ecr.get_download_url_for_layer(repositoryName=repo, layerDigest=original)["downloadUrl"], timeout=30
    ).content
    if digest(data) != original:
        raise ValueError("Configuração divergente")
    config = json.loads(data)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        source = Path(__file__).with_name("cache_app.py").read_bytes()
        item = tarfile.TarInfo("app/src/cache_app.py")
        item.size = len(source)
        archive.addfile(item, io.BytesIO(source))
    compressed = gzip.compress(buf.getvalue(), mtime=0)
    upload(ecr, repo, compressed)
    manifest["layers"].append(
        dict(
            mediaType="application/vnd.docker.image.rootfs.diff.tar.gzip",
            size=len(compressed),
            digest=digest(compressed),
        )
    )
    config["rootfs"]["diff_ids"].append(digest(buf.getvalue()))
    config["history"].append({"created_by": "COPY cache_app.py /app/src/"})
    cmd = config["config"]["Cmd"]
    cmd[cmd.index("address_standardizer.api:app")] = "cache_app:app"
    blob = json.dumps(config).encode()
    upload(ecr, repo, blob)
    manifest["config"].update(size=len(blob), digest=digest(blob))
    result = ecr.put_image(repositoryName=repo, imageTag=tag, imageManifest=json.dumps(manifest))
    stack.callback(ecr.batch_delete_image, repositoryName=repo, imageIds=[{"imageTag": tag}])
    return location + "@" + result["image"]["imageId"]["imageDigest"]


def invoke(client, fn, batch, sources=None):
    event = request_event(batch, uuid4().hex)
    if sources:
        event.update(rawPath="/cache-sources", body=json.dumps(sources))
        event["requestContext"]["http"]["path"] = "/cache-sources"
    start = time.perf_counter()
    r = client.invoke(FunctionName=fn, Payload=json.dumps(event).encode(), LogType="Tail")
    elapsed = round((time.perf_counter() - start) * 1000, 2)
    logs = base64.b64decode(r["LogResult"]).decode(errors="replace")
    v = json.load(r["Payload"])
    if r.get("FunctionError") or v.get("statusCode") != 200:
        raise RuntimeError((fn, r.get("FunctionError"), v.get("errorType"), v.get("statusCode")))
    body = json.loads(base64.b64decode(v["body"]) if v.get("isBase64Encoded") else v["body"])
    h = {k.lower(): v for k, v in v["headers"].items()}
    metrics = dict(ms=elapsed)
    for name in ("Restore Duration", "Max Memory Used", "Billed Duration"):
        match = re.search(name + r":\s*([\d.]+)", logs)
        if match:
            metrics[name] = float(match[1])
    metrics.update(
        {k: float(t) for k, t in re.findall(r"([a-z_]+);dur=([\d.]+)", h.get("server-timing", ""))}
    )
    metrics.update({k: v for k, v in h.items() if k in ("x-codes", "x-fetch", "x-mib", "x-loaded")})
    return body, metrics


def s3_files(session, tag, codes, stack):
    from botocore.config import Config

    client = session.client(
        "s3", config=Config(signature_version="s3v4"), endpoint_url="https://s3.us-east-2.amazonaws.com"
    )
    bucket = "cnefe-jobs-" + session.client("sts").get_caller_identity()["Account"] + "-us-east-2"
    root = Path("build/national-D")
    urls = {}
    for code in sorted(codes):
        (folder,) = root.glob(f"*/municipalities/{code}")
        for name in ["embeddings.npy", "streets.bin", "tfidf.npz"]:
            key = code + "/" + name
            params = dict(Bucket=bucket, Key=tag + "/" + key)
            client.upload_file(str(folder / name), bucket, params["Key"])
            stack.callback(client.delete_object, **params)
            urls[key] = client.generate_presigned_url("get_object", Params=params, ExpiresIn=3600)
        print("S3", code, flush=True)
    return urls


def run(modes, exact_first=False):
    cases = CASES.copy()
    if exact_first:
        cases[:2] = reversed(cases[:2])
    import boto3
    from botocore.config import Config

    session = boto3.Session(region_name="us-east-2")
    plan = session.client("freetier").get_account_plan_state()
    if plan["accountPlanType"] != "FREE" or plan["accountPlanStatus"] != "ACTIVE":
        raise ValueError("Plano inesperado")
    client = session.client("lambda", config=Config(read_timeout=255, retries={"total_max_attempts": 1}))
    source = client.get_function(FunctionName="cnefe-national-snap", Qualifier="live")
    cfg = source["Configuration"]
    tag = "cnefe-cache-" + uuid4().hex[:8]
    print(tag, flush=True)
    out = Path("results") / (tag + ".json")
    out.parent.mkdir(exist_ok=True)
    report = {"medidas": [], "falhas": []}
    reference = {}
    with ExitStack() as stack:
        uri = build(session.client("ecr"), source["Code"]["ResolvedImageUri"], tag, stack)
        report["digest"] = uri.split("@")[1]

        def prepare(mode):
            config = {
                **cfg,
                "Environment": {"Variables": {**cfg["Environment"]["Variables"], "CNEFE_CACHE_TRIAL": mode}},
            }
            return create(client, config, tag + "-" + mode.lower(), uri, True, stack)

        # Inicializações independentes. Consultas sequenciais para não disputar a cota de produção.
        with ThreadPoolExecutor(max_workers=3) as pool:
            pending = {mode: pool.submit(prepare, mode) for mode in modes}
            for mode, future in pending.items():
                try:
                    fn = future.result()
                    if mode == "E":
                        codes = {
                            code for row in report["medidas"] for code in row["x-codes"].split(",") if code
                        }
                        urls = s3_files(session, tag, codes, stack)
                        _, setup = invoke(client, fn, {}, urls)
                        report["setup_e"] = setup
                    for i, (uf, city) in enumerate(cases):
                        batch = {
                            "enderecos": [
                                {
                                    "id": "1",
                                    "endereco": {"uf": uf, "municipio": city, "logradouro": "r s paulo"},
                                }
                            ]
                        }
                        for repeat in range(2):
                            result, stats = invoke(client, fn, batch)
                            if not result[0].get("resultado") or "vetores" not in stats:
                                raise RuntimeError("Resultado incompleto")
                            delta, versions = compare(reference.setdefault(i, result), result)
                            if not versions or delta > SCORE_TOLERANCE:
                                raise ValueError("Divergência de resultados")
                            row = dict(mode=mode, case=i, city=city, repeat=repeat, delta=delta, **stats)
                            report["medidas"].append(row)
                            print(
                                mode,
                                i,
                                repeat,
                                stats["ms"],
                                stats.get("Max Memory Used"),
                                stats.get("x-loaded"),
                                flush=True,
                            )
                            out.write_text(json.dumps(report, indent=2))
                except Exception as error:
                    print(
                        "Falha", mode, type(error).__name__, str(error).split("https://")[0][:320], flush=True
                    )
                    report["falhas"].append(mode)
                    out.write_text(json.dumps(report, indent=2))
    print(out, flush=True)
    if report["falhas"]:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executar", action="store_true", required=True)
    parser.add_argument("--modos", default="ABCDE")
    parser.add_argument("--exato-primeiro", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch("AB?C?D?E?G?", args.modos):
        parser.error("Inclua o controle A e use a ordem ABCDEG.")
    run(args.modos, args.exato_primeiro)
