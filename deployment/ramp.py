"""Carga aberta e sequencial nos três ambientes da pré-banca."""

import argparse
import asyncio
import csv
import json
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path

import httpx

from deployment.check import HF, ROOT

PATH = "/v1/padronizar"
TARGETS = ("hf", "lambda", "snapstart")


def schedule():
    """O segundo n contém n disparos, espaçados em 1/n de segundo."""
    for second in range(1, 101):
        for slot in range(second):
            yield second, second - 1 + slot / second


def endpoint(provider):
    if provider == "hf":
        return HF, lambda body: {}
    import boto3
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    session = boto3.Session(region_name="us-east-2")
    client = session.client("lambda")
    target = (
        {"FunctionName": "cnefe-national-api"}
        if provider == "lambda"
        else {"FunctionName": "cnefe-national-snap", "Qualifier": "live"}
    )
    info = client.get_function_url_config(**target)
    if info["AuthType"] != "AWS_IAM":
        raise RuntimeError("URL sem autenticação IAM")
    url = info["FunctionUrl"].rstrip("/")
    credentials = session.get_credentials().get_frozen_credentials()

    def sign(body):
        request = AWSRequest(method="POST", url=url + PATH, data=body)
        import hashlib

        request.headers["X-Amz-Content-SHA256"] = hashlib.sha256(body).hexdigest()
        SigV4Auth(credentials, "lambda", "us-east-2").add_auth(request)
        return dict(request.headers)

    return url, sign


def stop_reason(pending, recent, idle, *, errors=0, ten_errors=False):
    if ten_errors:
        return "10 erros acumulados" if errors >= 10 else ""
    if pending >= 200:
        return "200 consultas em voo"
    if idle >= 15:
        return "15 s sem resposta válida"
    if len(recent) >= 30 and sum(recent) <= len(recent) * 0.1:
        return "pelo menos 90% de falhas na janela de 5 s"
    return ""


async def run(provider, folder, ten_errors=False):
    if ten_errors and provider not in ("hf", "snapstart"):
        raise ValueError("O ensaio de dez erros exige o Space ou o alias SnapStart.")
    url, sign = endpoint(provider)
    queries = json.loads((ROOT / "deployment/queries.json").read_text(encoding="utf8"))
    bodies = [json.dumps(q, ensure_ascii=False).encode() for q in queries]
    pending = set()
    recent = deque()
    clock = time.perf_counter
    fields = (
        "ambiente id segundo rps_alvo amostra uf rua inicio_utc previsto_s inicio_s fim_s "
        "atraso_ms latencia_ms em_voo http valido erro retry_after server_timing"
    ).split()
    errors = 0
    # Evita que a fila do cliente limite os disparos após a 200ª pendência.
    limits = httpx.Limits(max_connections=5050 if ten_errors else 200, max_keepalive_connections=120)
    async with httpx.AsyncClient(
        limits=limits, timeout=65, headers={"Content-Type": "application/json"}
    ) as client:
        with (folder / f"{provider}.csv").open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file, delimiter=";")
            writer.writerow(fields)
            start = last_ok = clock()

            async def send(number, second, planned):
                nonlocal last_ok, errors
                idx = (number - 1) % len(queries)
                body = bodies[idx]
                headers = sign(body)
                stamp = datetime.now(UTC).isoformat(timespec="milliseconds")
                begin = clock()
                active = len(pending)
                status, error, retry, timing, valid = "", "", "", "", False
                try:
                    async with asyncio.timeout(65):
                        response = await client.post(url + PATH, content=body, headers=headers)
                    status = response.status_code
                    retry = response.headers.get("retry-after", "")
                    timing = response.headers.get("server-timing", "")
                    if status == 200:
                        valid = bool(response.json().get("candidatos"))
                        if not valid:
                            error = "sem_candidatos"
                    else:
                        error = f"HTTP_{status}"
                except (httpx.HTTPError, TimeoutError, ValueError, AttributeError) as exc:
                    error = type(exc).__name__
                end = clock()
                if valid:
                    last_ok = end
                else:
                    errors += 1
                recent.append((end, valid))
                writer.writerow(
                    [
                        provider,
                        number,
                        second,
                        second,
                        idx + 1,
                        queries[idx]["uf"],
                        "aproximada" if idx % 2 else "exata",
                        stamp,
                        round(planned, 6),
                        round(begin - start, 6),
                        round(end - start, 6),
                        round((begin - start - planned) * 1000, 3),
                        round((end - begin) * 1000, 3),
                        active,
                        status,
                        int(valid),
                        error,
                        retry,
                        timing,
                    ]
                )
                file.flush()

            reason = "completo"
            submitted = 0
            for second, planned in schedule():
                await asyncio.sleep(max(0, start + planned - clock()))
                now = clock()
                while recent and recent[0][0] < now - 5:
                    recent.popleft()
                for task in tuple(pending):
                    if task.done():
                        pending.remove(task)
                        task.result()
                reason = stop_reason(
                    len(pending),
                    [ok for _, ok in recent],
                    now - last_ok,
                    errors=errors,
                    ten_errors=ten_errors,
                )
                if reason:
                    break
                submitted += 1
                pending.add(asyncio.create_task(send(submitted, second, planned)))
            await asyncio.gather(*pending)
            summary = dict(
                ambiente=provider,
                enviadas=submitted,
                parada=reason or "completo",
                erros=errors,
                dez_erros=ten_errors,
            )
            (folder / f"{provider}.json").write_text(json.dumps(summary), encoding="utf8")
            print(summary, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executar", action="store_true", required=True)
    parser.add_argument("--dez-erros", action="store_true")
    parser.add_argument("ambiente", choices=TARGETS)
    parser.add_argument("pasta", type=Path)
    args = parser.parse_args()
    args.pasta.mkdir(parents=True, exist_ok=True)
    asyncio.run(run(args.ambiente, args.pasta, args.dez_erros))
