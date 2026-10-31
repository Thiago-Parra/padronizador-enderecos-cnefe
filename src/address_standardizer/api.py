"""Aplicação FastAPI: falha fechada se os artefatos estiverem ausentes/corrompidos."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest

from address_standardizer import __version__
from address_standardizer.artifacts import verify_manifest
from address_standardizer.schemas import AddressInput, StandardizationResponse
from address_standardizer.search import SearchEngine

LOG = logging.getLogger("cnefe.api")
LOG.setLevel(logging.INFO)
LOG.propagate = False
if not LOG.handlers:
    # Uvicorn não configura o logger da aplicação. Este handler conserva cada
    # evento como JSON puro também no entrypoint Docker, sem depender da CLI.
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    LOG.addHandler(handler)


def resolve_artifact_dir() -> Path:
    artifact_dir = Path(os.getenv("CNEFE_ARTIFACTS", "artifacts/pilot"))
    repository = os.getenv("CNEFE_HF_REPO")
    if repository:
        from huggingface_hub import snapshot_download

        revision = os.getenv("CNEFE_HF_REVISION", "")
        digest = os.getenv("CNEFE_HF_MANIFEST_SHA256", "")
        if not re.fullmatch(r"[0-9a-f]{40}", revision) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Artefatos remotos exigem commit imutável e SHA256 do manifesto")
        artifact_dir = Path(
            snapshot_download(
                repository,
                repo_type="dataset",
                revision=revision,
                cache_dir=os.getenv("HF_HOME", ".cache/huggingface"),
            )
        )
        verify_manifest(artifact_dir, digest)
    return artifact_dir


def create_app(engine: SearchEngine | None = None) -> FastAPI:
    record = CollectorRegistry()
    queries = Counter(
        "cnefe_consultas", "Consultas por caminho e situação", ["caminho", "situacao"], registry=record
    )
    low_confidence_counter = Counter(
        "cnefe_baixa_confianca", "Consultas com sugestões de baixa confiança", registry=record
    )
    errors = Counter("cnefe_erros_tecnicos", "Erros internos sem conteúdo de endereços", registry=record)
    latency_histogram = Histogram(
        "cnefe_consulta_segundos",
        "Latência interna, sem rede",
        ["caminho"],
        buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1, 2, 5),
        registry=record,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        start = time.perf_counter()
        app.state.engine = engine
        app.state.ready = False
        try:
            if engine is None:
                artifact_dir = resolve_artifact_dir()
                selection = artifact_dir / "selection.json"
                strategy = os.getenv("CNEFE_STRATEGY")
                if not strategy:
                    strategy = (
                        json.loads(selection.read_text(encoding="utf-8"))["estrategia"]
                        if selection.exists()
                        else "tfidf"
                    )
                app.state.engine = SearchEngine(artifact_dir, strategy)
            app.state.ready = True
            LOG.info(
                json.dumps(
                    {
                        "evento": "api_pronta",
                        "inicializacao_s": time.perf_counter() - start,
                        "versoes": app.state.engine.versions,
                    }
                )
            )
        except Exception as error:
            app.state.ready = False
            # A mensagem pode conter caminhos internos; registramos só a classe.
            LOG.error(json.dumps({"evento": "inicializacao_falhou", "tipo": type(error).__name__}))
        yield
        app.state.ready = False

    app = FastAPI(
        title="Padronização de logradouros CNEFE",
        version=__version__,
        lifespan=lifespan,
        description="Busca em UF → município → logradouro. Número apenas formatado. "
        "Cobertura piloto e confiança explícitas; não valida a existência de imóveis.",
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Evita devolver cópias de entradas ou contextos não serializáveis.
        return JSONResponse(
            status_code=422,
            content={"detail": [{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()]},
        )

    @app.get("/", include_in_schema=False)
    def start():
        return RedirectResponse("/docs")

    @app.get("/saude", tags=["operação"])
    def health():
        return {"vivo": True, "versao": __version__}

    @app.get("/prontidao", tags=["operação"])
    def readiness(request: Request):
        if not request.app.state.ready:
            raise HTTPException(503, "Artefatos indisponíveis ou inválidos")
        return {"pronto": True, "versoes": request.app.state.engine.versions}

    @app.get("/metricas", include_in_schema=False)
    def metrics():
        return Response(generate_latest(record), media_type=CONTENT_TYPE_LATEST)

    @app.post("/v1/padronizar", response_model=StandardizationResponse, tags=["padronização"])
    def standardize(input_data: AddressInput, request: Request):
        if not request.app.state.ready:
            raise HTTPException(503, "Artefatos indisponíveis ou inválidos")
        start = time.perf_counter()
        try:
            response = request.app.state.engine.standardize(input_data)
        except Exception as error:
            errors.inc()
            LOG.error(json.dumps({"evento": "consulta_falhou", "tipo": type(error).__name__}))
            raise HTTPException(500, "Não foi possível concluir a consulta") from None
        path = "exato" if response.situacao == "correspondencia_exata_logradouro" else "aproximado"
        duration = time.perf_counter() - start
        queries.labels(path, response.situacao).inc()
        latency_histogram.labels(path).observe(duration)
        if any(c.baixa_confianca for c in response.candidatos):
            low_confidence_counter.inc()
        LOG.info(
            json.dumps(
                {
                    "evento": "consulta",
                    "caminho": path,
                    "situacao": response.situacao,
                    "duracao_ms": round(duration * 1000, 2),
                    "candidatos": len(response.candidatos),
                }
            )
        )
        return response

    return app


app = create_app()
