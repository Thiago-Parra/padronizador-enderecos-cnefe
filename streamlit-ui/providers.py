"""Clientes HTTP dos dois ambientes. Nunca compartilha credenciais entre provedores."""

import hashlib
import hmac
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import requests

HF = "Hugging Face"
AWS = "AWS Lambda"
BOTH = "Comparar ambos"
LAMBDA_URL = re.compile(r"https://[a-z0-9]+\.lambda-url\.([a-z0-9-]+)\.on\.aws")
TRANSIENT = {429, 502, 503, 504}


@dataclass
class Reply:
    provider: str
    milliseconds: float
    status: int
    attempts: int
    body: dict | list | None = None
    timing: str = ""
    wait: float = 0

    @property
    def ok(self):
        return self.status == 200 and self.body is not None

    def stages(self):
        return {
            name: float(ms)
            for name, ms in re.findall(r"(?:^|,\s*)([a-z_0-9]+);dur=([0-9]+(?:\.[0-9]+)?)", self.timing)
        }

    def display_timings(self):
        """Inclui o tempo observado pelo cliente mesmo sem Server-Timing."""
        stages = self.stages()
        api = stages.get("api")
        if api is not None and self.milliseconds >= api:
            stages["sobrecarga"] = self.milliseconds - api
        stages["total"] = self.milliseconds
        return stages


def retry_delay(response):
    value = response.headers.get("Retry-After", "")
    try:
        return max(1, int(value))
    except ValueError:
        try:
            return max(1, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 30


def verify_password(value, verifier):
    """O segredo do Space contém apenas sal e derivação da senha da banca."""
    try:
        salt, expected = map(bytes.fromhex, verifier.split(":"))
        if len(salt) != 16 or len(expected) != 32:
            return False
        actual = hashlib.scrypt(value.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def signed_headers(url, endpoint, data, method="POST", extra=None):
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    from botocore.credentials import Credentials
    from botocore.session import get_session

    match = LAMBDA_URL.fullmatch(url)
    if not match:
        raise ValueError("Function URL inválida")
    if os.getenv("CNEFE_INVOKE_KEY_ID"):
        # Nunca usar o perfil de implantação para as consultas do Space.
        credentials = Credentials(os.environ["CNEFE_INVOKE_KEY_ID"], os.environ["CNEFE_INVOKE_SECRET"])
    else:
        credentials = get_session().get_credentials()
    if credentials is None:
        raise ValueError("Credenciais AWS ausentes")
    headers = {"Content-Type": "application/json", **(extra or {})}
    request = AWSRequest(method=method, url=url + endpoint, data=data, headers=headers)
    # A assinatura deve cobrir exatamente os bytes enviados, inclusive acentos.
    request.headers["X-Amz-Content-SHA256"] = hashlib.sha256(data).hexdigest()
    SigV4Auth(credentials.get_frozen_credentials(), "lambda", match.group(1)).add_auth(request)
    return dict(request.headers)


def job_request(url, key, action, data=b"", limit=10):
    job = hashlib.sha256(key.encode()).hexdigest()[:32]
    paths = {"enviar": "/v1/jobs", "status": f"/v1/jobs/{job}", "resultado": f"/v1/jobs/{job}/resultado"}
    path = paths[action]
    method = "POST" if action == "enviar" else "GET"
    headers = signed_headers(
        url,
        path,
        data,
        method,
        {
            "Content-Type": "text/csv; charset=utf-8",
            "X-Job-Key": key,
            "X-Max-Correspondencias": str(limit),
        },
    )
    response = requests.request(
        method, url + path, data=data, headers=headers, timeout=100, allow_redirects=False
    )
    response.raise_for_status()
    return response.json()


def query(provider, url, endpoint, payload, trusted, blocked=0):
    if blocked > 0:
        return Reply(provider, 0, 429, 0, wait=blocked)
    data = json.dumps(payload, ensure_ascii=False).encode()
    start = time.perf_counter()
    # Repetir um lote após um timeout do Lambda pode duplicar a cobrança.
    attempts = 1 if provider == AWS else 3
    for attempt in range(1, attempts + 1):
        headers = {"Content-Type": "application/json"}
        if provider == AWS:
            try:
                headers = signed_headers(url, endpoint, data)
            except Exception:
                return Reply(provider, (time.perf_counter() - start) * 1000, -1, attempt)
        elif url in trusted and (token := os.getenv("CNEFE_API_TOKEN")):
            headers["Authorization"] = f"Bearer {token}"
        delay = 2**attempt
        try:
            response = requests.post(
                url + endpoint,
                data=data,
                headers=headers,
                allow_redirects=False,
                timeout=(5, 260 if provider == AWS else 25),
            )
        except requests.RequestException:
            reply = Reply(provider, (time.perf_counter() - start) * 1000, 0, attempt)
        else:
            status = response.status_code
            reply = Reply(
                provider,
                (time.perf_counter() - start) * 1000,
                status,
                attempt,
                timing=response.headers.get("Server-Timing", ""),
            )
            if status == 429:
                delay = reply.wait = retry_delay(response)
                if delay > 10:
                    return reply
            if status not in TRANSIENT:
                try:
                    body = response.json()
                    if status == 422 or valid(body, payload):
                        reply.body = body
                except ValueError:
                    pass
                return reply
        if attempt < attempts:
            time.sleep(delay)
    return reply


def valid(body, payload):
    if "enderecos" in payload:
        return (
            isinstance(body, list)
            and len(body) == len(payload["enderecos"])
            and all(
                isinstance(item, dict)
                and item.get("id") == source["id"]
                and "erro" in item
                and "resultado" in item
                and (bool(item["erro"]) or valid(item["resultado"], {}))
                for item, source in zip(body, payload["enderecos"], strict=True)
            )
        )
    return (
        isinstance(body, dict)
        and isinstance(body.get("candidatos"), list)
        and {"situacao", "numero_formatado", "avisos", "versoes"} <= body.keys()
    )


def consult(targets, endpoint, payload, trusted, deadlines):
    # Nenhum acesso à sessão do Streamlit nas threads de transporte.
    with ThreadPoolExecutor(max_workers=len(targets)) as pool:
        jobs = [
            pool.submit(
                query, name, url, endpoint, payload, trusted, deadlines.get(name, 0) - time.monotonic()
            )
            for name, url in targets.items()
        ]
        return [job.result() for job in jobs]


SCORE_TOLERANCE = 1e-6


def score_delta(left, right):
    """Diferença máxima se só houver divergências numéricas nos dois scores."""
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        pairs = zip(left, right, strict=True)
    elif isinstance(left, dict) and isinstance(right, dict) and left.keys() == right.keys():
        pairs = ((left[key], right[key]) for key in left)
    else:
        return 0.0 if left == right else float("inf")
    maximum = 0.0
    for a, b in pairs:
        if isinstance(a, dict) and isinstance(b, dict):
            a, b = a.copy(), b.copy()
            for key in ("probabilidade", "score_ordenacao"):
                if isinstance(a.get(key), (float, int)) and isinstance(b.get(key), (float, int)):
                    maximum = max(maximum, abs(a.pop(key) - b.pop(key)))
        maximum = max(maximum, score_delta(a, b))
    return maximum


def version_differences(left, right):
    """Separa a partição municipal da AWS de mudanças nos artefatos de inferência."""

    def metadata(body):
        if isinstance(body, list):
            # O lote conserva a ordem da entrada e permite IDs repetidos.
            return {
                (position, item["id"]): (item.get("resultado") or {}).get("versoes") or {}
                for position, item in enumerate(body, 1)
            }
        return {(None, None): body.get("versoes") or {}}

    first, second = metadata(left), metadata(right)
    differences, warnings = [], set()
    for item in dict.fromkeys([*first, *second]):
        a, b = first.get(item, {}), second.get(item, {})
        # O manifesto inclui a disposição física dos arquivos de cada UF.
        layouts = {(v.get("particao", "A"), v.get("tfidf")) for v in (a, b)}
        expected = (
            {"manifesto", "particao", "catalogo", "tfidf"}
            if layouts == {("A", "memoria"), ("D", "municipal")}
            else set()
        )
        for field in sorted(a.keys() | b.keys()):
            if a.get(field) == b.get(field) and (field in a) == (field in b):
                continue
            if field not in expected:
                warnings.add(field)
            row = {"Campo": field, "a": a.get(field, "—"), "b": b.get(field, "—")}
            if item[0] is not None:
                row = {"Linha": item[0], "ID": item[1], **row}
            differences.append(row)
    return differences, sorted(warnings)


def compare(left, right):
    """Compara resposta integral em ordem, separando metadados operacionais."""

    def separate(body):
        items = body if isinstance(body, list) else [{"resultado": body}]
        results, versions = [], []
        for item in items:
            result = dict(item.get("resultado") or {})
            versions.append(result.pop("versoes", None))
            results.append({"id": item.get("id"), "erro": item.get("erro"), "resultado": result})
        return results, versions

    a, va = separate(left)
    b, vb = separate(right)
    return score_delta(a, b), va == vb
