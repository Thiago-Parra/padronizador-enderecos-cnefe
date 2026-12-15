"""Ensaio comparativo de taxa aberta, sem repetição automática nem cache de respostas."""

import argparse
import asyncio
import hashlib
import json
import re
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import httpx
import numpy as np

from address_standardizer.artifacts import write_json

HERE = Path(__file__).resolve().parent
HF = "https://thiagoparra-padronizador-enderecos-cnefe-br-hibrido.hf.space"
QUERY = "/v1/padronizar"
REVISION = json.loads((HERE / "release.json").read_text())["revision"]


def now():
    return datetime.now(UTC).isoformat()


def percentile(values):
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        **{
            key: round(float(value), 2)
            for key, value in zip(["p50", "p95", "p99"], np.quantile(values, [0.5, 0.95, 0.99]), strict=True)
        },
    }


def summarize(rows, rps, seconds, elapsed):
    ok = [r for r in rows if r["ok"]]
    errors = len(rows) - len(ok)
    paths = {"todos": ok}
    for path in ("exato", "aproximado"):
        paths[path] = [r for r in ok if r["path"] == path]
    latencies = {path: percentile([r["ms"] for r in group]) for path, group in paths.items()}
    completed = len(rows) == rps * seconds
    return {
        "programadas": rps * seconds,
        "enviadas": len(rows),
        "concluidas": len(ok),
        "completo": completed,
        "status": dict(Counter(r["status"] for r in rows)),
        "taxa_falha": round(errors / len(rows), 6) if rows else None,
        "duracao_s": round(elapsed, 3),
        "vazao_s": round(len(ok) / elapsed, 3) if elapsed else None,
        "latencia_ms": latencies,
        "desde_envio_ms": percentile([r["ms"] - r["delay"] for r in ok]),
        "atraso_cliente_ms": percentile([r["delay"] for r in rows]),
        "api_ms": percentile([r["stages"]["api"] for r in ok if "api" in r["stages"]]),
        "carga_uf_ms": percentile([r["stages"]["carga_uf"] for r in ok if "carga_uf" in r["stages"]]),
        "aceite": bool(
            completed
            and ok
            and errors / len(rows) < 0.01
            and np.quantile([r["ms"] for r in ok], 0.95) <= 1000
        )
        if rps == 5 and seconds >= 600
        else None,
    }


def sign(credentials, url, method, data):
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest

    headers = {"Content-Type": "application/json", "X-Amz-Content-SHA256": hashlib.sha256(data).hexdigest()}
    request = AWSRequest(method=method, url=url, data=data, headers=headers)
    SigV4Auth(credentials.get_frozen_credentials(), "lambda", "us-east-2").add_auth(request)
    return dict(request.headers)


def stop_reason(rows):
    # A janela usa respostas concluídas. As que já foram enviadas são aguardadas.
    if len(rows) >= 30 and sum(not r["ok"] for r in rows[-30:]) >= 15:
        return "Ao menos 15 falhas nas últimas 30 respostas"
    if len(rows) >= 5 and all(r["status"] == 429 for r in rows[-5:]):
        return "Cinco HTTP 429 consecutivos"
    return None


def aws_target():
    import boto3

    session = boto3.Session(region_name="us-east-2")
    plan = session.client("freetier").get_account_plan_state()
    if plan["accountPlanType"] != "FREE" or plan["accountPlanStatus"] != "ACTIVE":
        raise RuntimeError("Este ensaio foi dimensionado para a conta gratuita")
    client = session.client("lambda")
    info = client.get_function_url_config(FunctionName="cnefe-national-api")
    url = info["FunctionUrl"].rstrip("/")
    if info["AuthType"] != "AWS_IAM" or not re.fullmatch(
        r"https://[a-z0-9]+[.]lambda-url[.]us-east-2[.]on[.]aws", url
    ):
        raise RuntimeError("Destino não reconhecido")
    return url, session.get_credentials()


def select_inputs(workload: str) -> list[dict]:
    inputs = json.loads((HERE / "queries.json").read_text(encoding="utf-8"))
    if workload == "sp":
        return [q for q in inputs if q["uf"] == "SP"]
    if workload == "cache":
        # Repetir a mesma busca aproximada imediatamente e depois de quatro outras UFs.
        states = ["SP", "AC", "AL", "AM", "AP", "SP"]
        by_state = {q["uf"]: q for q in inputs[1::2]}
        return [by_state[state] for state in states for _ in range(2)]
    return inputs


async def run(provider, root, rates, workload):
    url, credentials = aws_target() if provider == "aws" else (HF, None)
    inputs = select_inputs(workload)
    folder = root / provider
    folder.mkdir(parents=True, exist_ok=False)
    async with httpx.AsyncClient(
        timeout=260, limits=httpx.Limits(max_connections=32, max_keepalive_connections=16)
    ) as client:

        async def call(index, scheduled, query=None):
            departure = time.perf_counter()
            row = {
                "index": index,
                "start": now(),
                "status": 0,
                "ok": False,
                "stages": {},
                "delay": round((departure - scheduled) * 1000, 3),
            }
            method, path = ("GET", "/prontidao") if query is None else ("POST", QUERY)
            data = b"" if query is None else json.dumps(query, ensure_ascii=False).encode()
            headers = (
                sign(credentials, url + path, method, data)
                if credentials
                else {"Content-Type": "application/json"}
            )
            try:
                response = await client.request(method, url + path, headers=headers, content=data)
                row["status"] = response.status_code
                row["request_id"] = response.headers.get("x-amzn-requestid")
                row["stages"] = {
                    key: float(v)
                    for key, v in re.findall(
                        r"([a-z_0-9]+);dur=([0-9.]+)", response.headers.get("Server-Timing", "")
                    )
                }
                if response.status_code == 200:
                    body = response.json()
                    if not isinstance(body, dict):
                        raise ValueError("Corpo JSON inesperado")
                    if query is None:
                        row["ready"] = body
                        row["ok"] = (
                            body.get("pronto")
                            and body.get("revisao") == REVISION
                            and len(body.get("ufs_disponiveis", [])) == 27
                        )
                    elif (
                        isinstance(body.get("candidatos"), list)
                        and body["candidatos"]
                        and body.get("situacao")
                        in {
                            "correspondencia_exata_logradouro",
                            "candidatos",
                        }
                    ):
                        row["ok"] = True
                        row["path"] = (
                            "exato" if body["situacao"].startswith("correspondencia") else "aproximado"
                        )
            except (httpx.HTTPError, ValueError) as exc:
                row["error"] = type(exc).__name__
            row["ms"] = round((time.perf_counter() - scheduled) * 1000, 3)
            return row

        warm = []
        diagnostic = workload == "cache"
        for i, q in enumerate([None, *(inputs if diagnostic else inputs[:10])]):
            row = await call(i, time.perf_counter(), q)
            warm.append(row)
            write_json(folder / "warm.json", warm)
            print(provider, "preparo", i, row["status"], row["ms"], flush=True)
            if not row["ok"]:
                raise RuntimeError(f"Falha no preparo de {provider}")
        if diagnostic:
            return
        for rps, seconds in rates:
            rows = []
            tasks = []
            pending = set()
            start = time.perf_counter()
            name = f"{rps}rps"
            reason = None
            with (folder / (name + ".jsonl")).open("x", encoding="utf-8") as log:

                async def send(i, due):
                    result = await call(i, due, inputs[i % len(inputs)])
                    rows.append(result)
                    log.write(json.dumps(result) + "\n")
                    log.flush()

                print(provider, name, "início", now(), flush=True)
                for i in range(rps * seconds):
                    scheduled = start + i / rps
                    # No Windows o temporizador pode acordar antes da hora prevista.
                    while (remaining := scheduled - time.perf_counter()) > 0:
                        await asyncio.sleep(remaining)
                    reason = stop_reason(rows)
                    if reason or len(pending) >= 32:
                        reason = reason or "32 requisições pendentes"
                        print(provider, reason, flush=True)
                        break
                    task = asyncio.create_task(send(i, scheduled))
                    # O gather precisa propagar também erros de tarefas já terminadas.
                    tasks.append(task)
                    pending.add(task)
                    task.add_done_callback(pending.discard)
                    if i and i % (rps * 60) == 0:
                        print(provider, i, Counter(x["status"] for x in rows), flush=True)
                await asyncio.gather(*tasks)
            elapsed = max(time.perf_counter() - start, len(rows) / rps)
            result = summarize(rows, rps, seconds, elapsed)
            result.update({"motivo_parada": reason, "amostra": workload, "fim": now()})
            write_json(folder / (name + ".json"), result)
            print(provider, name, result, flush=True)
            if reason:
                break


async def main(args):
    rates = [(5, 600), (10, 60)] if not args.preview else [(5, 12)]
    results = await asyncio.gather(
        *(run(p, args.output, rates, args.workload) for p in args.providers), return_exceptions=True
    )
    for result in results:
        if isinstance(result, BaseException):
            raise result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--providers", nargs="+", choices=["aws", "hf"], default=["hf", "aws"])
    parser.add_argument("--workload", choices=["national", "sp", "cache"], default="national")
    parser.add_argument("--preview", action="store_true")
    asyncio.run(main(parser.parse_args()))
