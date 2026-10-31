"""Mede o primeiro acesso até prontidão; separado da carga com API aquecida."""

import argparse
import time
from pathlib import Path

import httpx

from address_standardizer.artifacts import write_json

parser = argparse.ArgumentParser()
parser.add_argument("--url", required=True)
parser.add_argument("--output", type=Path, required=True)
parser.add_argument("--timeout", type=float, default=300)
args = parser.parse_args()
start = time.perf_counter()
attempts, ready, versions = 0, False, None
with httpx.Client(timeout=10) as client:
    while time.perf_counter() - start < args.timeout:
        attempts += 1
        try:
            response = client.get(args.url.rstrip("/") + "/prontidao")
            if response.status_code == 200:
                ready, versions = True, response.json()
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
result = {
    "url": args.url,
    "pronto": ready,
    "primeiro_acesso_ate_prontidao_s": time.perf_counter() - start,
    "tentativas": attempts,
    "versoes": versions,
    "observacao": "Só representa inicialização fria se o serviço estava parado/suspenso no primeiro acesso.",
}
write_json(args.output, result)
print(result)
raise SystemExit(0 if ready else 1)
