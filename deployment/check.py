"""Verifica prontidão, lotes, ordenação e identidade das versões, sem teste de carga."""

import argparse
import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "streamlit-ui"))
from providers import SCORE_TOLERANCE, compare, signed_headers  # noqa: E402

HF = "https://thiagoparra-padronizador-enderecos-cnefe-br-hibrido.hf.space"
REVISION = json.loads((ROOT / "deployment/release.json").read_text())["revision"]
CASES = [
    {"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BRASIL", "numero": " 001 b "},
    {"uf": "RJ", "municipio": "rio jneiro", "logradouro": "r s paulo", "cep": "inválido"},
    {"uf": "PR", "municipio": "curtiba", "logradouro": "r das flores"},
]


def invoke(url, path, payload=None, emulator=False):
    method = "GET" if payload is None else "POST"
    data = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    if emulator:
        event = {
            "version": "2.0",
            "routeKey": "$default",
            "rawPath": path,
            "rawQueryString": "",
            "headers": {"host": "localhost", "content-type": "application/json"},
            "requestContext": {
                "domainName": "localhost",
                "requestId": "smoke",
                "routeKey": "$default",
                "stage": "$default",
                "timeEpoch": 0,
                "http": {
                    "method": method,
                    "path": path,
                    "protocol": "HTTP/1.1",
                    "sourceIp": "127.0.0.1",
                    "userAgent": "cnefe",
                },
            },
            "body": data.decode(),
            "isBase64Encoded": False,
        }
        r = requests.post(url + "/2015-03-31/functions/function/invocations", json=event, timeout=260)
        r.raise_for_status()
        value = r.json()
        if value.get("statusCode") != 200:
            raise RuntimeError(str(value)[:300])
        return json.loads(value["body"])
    headers = {"Content-Type": "application/json"}
    if ".lambda-url." in url:
        headers = signed_headers(url, path, data, method)
    r = requests.request(method, url + path, data=data, headers=headers, timeout=260, allow_redirects=False)
    r.raise_for_status()
    return r.json()


def smoke(url, emulator=False):
    ready = invoke(url, "/prontidao", emulator=emulator)
    if (
        not ready.get("pronto")
        or len(ready["ufs_disponiveis"]) != 27
        or ready.get("revisao") != REVISION
        or ready["versoes"]["estrategia"] != "hybrid"
    ):
        raise ValueError("Versão nacional incorreta")
    print("API pronta", ready["provedor"], ready["versoes"], len(ready["ufs_disponiveis"]))
    single = invoke(url, "/v1/padronizar", CASES[0], emulator)
    batch = invoke(
        url,
        "/v1/padronizar/lote",
        {"enderecos": [{"id": str(i), "endereco": item} for i, item in enumerate(CASES)]},
        emulator,
    )
    if (
        [item["id"] for item in batch] != ["0", "1", "2"]
        or single["numero_formatado"] != "001 B"
        or not all(item["resultado"] and item["resultado"]["candidatos"] for item in batch)
        or "cep_invalido_ignorado" not in batch[1]["resultado"]["avisos"]
        or single != batch[0]["resultado"]
    ):
        raise ValueError("Resposta individual ou lote inconsistente")
    print("Consulta e lote válidos")
    return batch


def compatible_versions(left, right):
    """A partição D muda o manifesto e o armazenamento, preservando dados e modelos."""
    for first, second in zip(left, right, strict=True):
        a = first["resultado"]["versoes"]
        b = second["resultado"]["versoes"]
        if a == b:
            continue
        if a.get("particao") != "D" or b.get("particao", "A") != "A":
            return False
        storage = {"manifesto", "tfidf", "particao", "catalogo"}
        if {k: v for k, v in a.items() if k not in storage} != {
            k: v for k, v in b.items() if k not in storage
        }:
            return False
    return True


def national_check(url, emulator):
    queries = json.loads((ROOT / "deployment/queries.json").read_text(encoding="utf-8"))
    if len({q["uf"] for q in queries}) != 27:
        raise ValueError("Amostra nacional incompleta")
    deltas = []
    for start in range(0, len(queries), 18):
        batch = {
            "enderecos": [
                {"id": str(i), "endereco": q} for i, q in enumerate(queries[start : start + 18], start)
            ]
        }
        first = invoke(url, "/v1/padronizar/lote", batch, emulator)
        second = invoke(HF, "/v1/padronizar/lote", batch)
        if len(first) != len(batch["enderecos"]):
            raise ValueError("Lote incompleto")
        for row, other in zip(first, second, strict=True):
            delta, versions = compare([row], [other])
            if not row["resultado"] or not row["resultado"]["candidatos"] or not other["resultado"]:
                raise ValueError(f"Resposta inesperada no item {row['id']}")
            if not versions and not compatible_versions([row], [other]):
                raise ValueError(f"Resposta inesperada no item {row['id']}")
            if delta > SCORE_TOLERANCE:
                print("Diferença no item", row["id"], delta)
            deltas.append(delta)
    print(
        "Consultas:",
        len(deltas),
        "Exatas entre ambientes:",
        deltas.count(0),
        "Máxima diferença:",
        max(deltas),
    )
    if max(deltas) > SCORE_TOLERANCE:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=HF)
    parser.add_argument("--emulator", action="store_true")
    parser.add_argument("--compare-hf", action="store_true")
    parser.add_argument("--wait", type=int, default=0)
    parser.add_argument("--national", action="store_true", help="Compara 54 consultas das 27 UFs com o Space")
    args = parser.parse_args()
    if args.national:
        national_check(args.url.rstrip("/"), args.emulator)
        raise SystemExit(0)
    start = time.monotonic()
    while True:
        try:
            result = smoke(args.url.rstrip("/"), args.emulator)
            break
        except (requests.RequestException, ValueError, RuntimeError):
            if time.monotonic() - start >= args.wait:
                raise
            time.sleep(10)
    if args.compare_hf:
        reference = smoke(HF)
        delta, versions = compare(result, reference)
        print("Diferença máxima (inf indica divergência estrutural):", delta, "Versões idênticas:", versions)
        if not (delta <= SCORE_TOLERANCE and compatible_versions(result, reference)):
            raise SystemExit(1)
