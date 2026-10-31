"""Carga HTTP de taxa aberta: latência inclui fila do cliente e transporte."""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from pathlib import Path

import httpx
import numpy as np

from address_standardizer.artifacts import write_json
from address_standardizer.datasets import read_jsonl
from address_standardizer.schemas import AddressInput


async def run_load_test(
    url: str, queries: Path, destination: Path, *, rps: float = 5, seconds: int = 600, timeout: float = 30
) -> dict:
    if rps <= 0 or seconds <= 0:
        raise ValueError("Taxa e duração devem ser positivas")
    inputs = [AddressInput(**r["entrada"]).model_dump() for r in read_jsonl(queries)]
    if not inputs:
        raise ValueError("Forneça consultas válidas; use a validação para ensaios de carga")
    url = url.rstrip("/")
    records = []
    async with httpx.AsyncClient(
        timeout=timeout, limits=httpx.Limits(max_connections=100, max_keepalive_connections=30)
    ) as client:
        readiness_start = time.perf_counter()
        ready = await client.get(url + "/prontidao")
        ready.raise_for_status()
        readiness_ms = (time.perf_counter() - readiness_start) * 1000
        # Aquecimento explícito separado da medição; não há cache de respostas.
        for input_data in inputs[:10]:
            response = await client.post(url + "/v1/padronizar", json=input_data)
            response.raise_for_status()
        start = time.perf_counter()

        async def send_request(i: int) -> None:
            scheduled = start + i / rps
            await asyncio.sleep(max(0, scheduled - time.perf_counter()))
            departure = time.perf_counter()
            code, path = 0, "erro"
            try:
                response = await client.post(url + "/v1/padronizar", json=inputs[i % len(inputs)])
                code = response.status_code
                if code == 200:
                    content = response.json()
                    path = (
                        "exato" if content["situacao"] == "correspondencia_exata_logradouro" else "aproximado"
                    )
            except (httpx.HTTPError, ValueError):
                pass
            end = time.perf_counter()
            records.append(
                {
                    "indice": i,
                    "status": code,
                    "caminho": path,
                    "latencia_ms": (end - scheduled) * 1000,
                    "http_ms": (end - departure) * 1000,
                    "atraso_cliente_ms": (departure - scheduled) * 1000,
                }
            )

        await asyncio.gather(*(send_request(i) for i in range(int(rps * seconds))))
        elapsed = time.perf_counter() - start
    errors = sum(r["status"] == 0 or r["status"] >= 500 for r in records)
    invalid = sum(400 <= r["status"] < 500 for r in records)
    digest = {}
    for path in ("todos", "exato", "aproximado", "erro"):
        durations = [r["latencia_ms"] for r in records if path == "todos" or r["caminho"] == path]
        digest[path] = {
            "n": len(durations),
            **(
                dict(zip(("p50", "p95", "p99"), map(float, np.quantile(durations, [0.5, 0.95, 0.99]))))
                if durations
                else {}
            ),
        }
    result = {
        "url": url,
        "rps_programados": rps,
        "duracao_programada_s": seconds,
        "duracao_total_s": elapsed,
        "consultas": len(records),
        "erros_tecnicos": errors,
        "taxa_erros_tecnicos": errors / len(records),
        "respostas_4xx": invalid,
        "status": dict(Counter(r["status"] for r in records)),
        "latencia_ms": digest,
        "prontidao_ms": readiness_ms,
        "versoes": ready.json(),
        "criterios_sustentados_atendidos": (
            rps == 5
            and seconds >= 600
            and invalid == 0
            and errors / len(records) < 0.01
            and digest["todos"]["p95"] <= 1000
        ),
        "observacao": "Inclui rede do cliente. Loopback não comprova desempenho público no Hugging Face.",
        "requisicoes": sorted(records, key=lambda r: r["indice"]),
    }
    write_json(destination, result)
    return {k: v for k, v in result.items() if k != "requisicoes"}
