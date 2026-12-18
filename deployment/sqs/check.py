"""Verificação ponta a ponta com CSV sintético, sem imprimir links ou chaves."""

import csv
import io
import secrets
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "streamlit-ui"))
from providers import job_request  # noqa: E402


def smoke(endpoint):
    key = secrets.token_hex(32)
    data = (
        "id;uf;municipio;logradouro;numero;complemento\n"
        + "".join(f"{i:03};SP;Araçatuba;Rua Brasil; 001  b ; 000   bloco  ç apto 03 \n" for i in range(101))
    ).encode()
    created = job_request(endpoint, key, "enviar", data, 1)
    if created["total"] != 101:
        raise RuntimeError("Total incorreto")
    for _ in range(60):
        status = job_request(endpoint, key, "status")
        if status["status"] == "falhou":
            raise RuntimeError("Erro no consumidor")
        if status["status"] == "concluido":
            break
        time.sleep(5)
    else:
        raise TimeoutError("O processamento não terminou")
    link = job_request(endpoint, key, "resultado")["url"]
    try:
        result = requests.get(link, timeout=30, allow_redirects=False)
        result.raise_for_status()
    except requests.RequestException:
        raise RuntimeError("Falha no download") from None
    rows = list(csv.DictReader(io.StringIO(result.content.decode("utf-8-sig")), delimiter=";"))
    if [r["id"] for r in rows] != [f"{i:03}" for i in range(101)] or any(
        r["numero_formatado"] != "1 B"
        or r["complemento_formatado"] != "BLOCO Ç APTO 03"
        or r["erro"]
        or not r["logradouro"]
        for r in rows
    ):
        raise RuntimeError("CSV inconsistente")
    print("Dois lotes concluídos e 101 resultados verificados")


if __name__ == "__main__":
    smoke(sys.argv[1].rstrip("/"))
