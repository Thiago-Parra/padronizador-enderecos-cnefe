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
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from pydantic import ValidationError

from address_standardizer import __version__
from address_standardizer.artifacts import verify_manifest
from address_standardizer.national import NationalEngine
from address_standardizer.runtime import RuntimeConfig, check_release, image_inventory
from address_standardizer.schemas import (
    AddressInput,
    BatchInput,
    BatchResult,
    StandardizationResponse,
    WorkerBatchInput,
)
from address_standardizer.search import SearchEngine
from address_standardizer.timing import request_timings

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
                # O cache padrão do Hub usa links para blobs fora do snapshot no Linux.
                # Uma pasta materializada por versão preserva a validação de caminhos.
                local_dir=Path(os.getenv("HF_HOME", ".cache/huggingface")) / "cnefe" / revision / digest,
            )
        )
        verify_manifest(artifact_dir, digest)
    return artifact_dir


def create_app(engine: SearchEngine | NationalEngine | None = None) -> FastAPI:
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
            config = RuntimeConfig.from_env()
            app.state.config = config
            app.state.provider = config.provider
            app.state.revision = None
            national_root = os.getenv("CNEFE_NATIONAL_ROOT")
            if engine is None and national_root:
                national_repo = os.getenv("CNEFE_NATIONAL_HF_REPO")
                if national_repo:
                    from huggingface_hub import snapshot_download

                    revision = os.environ["CNEFE_HF_REVISION"]
                    if not re.fullmatch(r"[0-9a-f]{40}", revision):
                        raise ValueError("Informe uma revisão nacional imutável")
                    national_root = snapshot_download(
                        national_repo,
                        repo_type="dataset",
                        revision=revision,
                        local_dir=Path(national_root) / revision,
                    )
                lock = os.getenv("CNEFE_RELEASE")
                if config.provider == "aws_lambda" and not lock:
                    raise ValueError("Lambda requer a versão da referência")
                sizes = None
                if lock:
                    if config.provider == "aws_lambda" and not national_repo:
                        sizes = image_inventory(Path(national_root), Path(lock))
                    app.state.revision = check_release(Path(national_root), Path(lock), sizes)
                    if national_repo and app.state.revision != revision:
                        raise ValueError("Revisão incorreta")
                app.state.engine = NationalEngine(
                    Path(national_root),
                    os.getenv("CNEFE_STRATEGY", "tfidf"),
                    cache_size=config.cache_size,
                    preload=config.preload,
                    inference_only=config.provider == "aws_lambda",
                    image_sizes=sizes,
                    sqlite_in_memory=os.getenv("CNEFE_SQLITE_IN_MEMORY") == "1",
                    tfidf_in_memory=os.getenv("CNEFE_TFIDF_IN_MEMORY") == "1",
                )
                if (national_repo or config.require_full_coverage) and len(app.state.engine.states) != 27:
                    raise ValueError("A referência nacional precisa conter 27 UFs")
            elif engine is None:
                if config.require_full_coverage:
                    raise ValueError("Raiz nacional ausente")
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
        try:
            yield
        finally:
            app.state.ready = False
            if engine is None and isinstance(app.state.engine, NationalEngine):
                app.state.engine.close()

    app = FastAPI(
        title="Padronização de logradouros CNEFE",
        version=__version__,
        lifespan=lifespan,
        description="Busca em UF → município → logradouro. Número apenas formatado. "
        "Cobertura e confiança explícitas; não valida a existência de imóveis.",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["https://thiagoparra-padronizador-enderecos-cnefe-ui.hf.space"],
        allow_methods=["POST"],
        allow_headers=["Content-Type"],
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
        current_engine = request.app.state.engine
        result = {"pronto": True, "versoes": current_engine.versions}
        if isinstance(current_engine, NationalEngine):
            result["ufs_disponiveis"] = sorted(current_engine.states)
            result["provedor"] = request.app.state.provider
            result["pre_carga"] = request.app.state.config.preload
            result["cache_ufs"] = current_engine.cache_size
            if request.app.state.revision:
                result["revisao"] = request.app.state.revision
        return result

    @app.get("/metricas", include_in_schema=False)
    def metrics():
        return Response(generate_latest(record), media_type=CONTENT_TYPE_LATEST)

    @app.middleware("http")
    async def report_server_timing(request: Request, call_next):
        timings: dict[str, float] = {}
        token = request_timings.set(timings)
        start = time.perf_counter()
        try:
            response = await call_next(request)
            if timings:
                timings["api"] = (time.perf_counter() - start) * 1000
                response.headers["Server-Timing"] = ", ".join(
                    f"{name};dur={duration:.2f}" for name, duration in timings.items()
                )
            return response
        finally:
            request_timings.reset(token)

    @app.post("/v1/padronizar", response_model=StandardizationResponse, tags=["padronização"])
    def standardize(input_data: AddressInput, request: Request):
        if not request.app.state.ready:
            raise HTTPException(503, "Artefatos indisponíveis ou inválidos")
        start = time.perf_counter()
        try:
            response = request.app.state.engine.standardize(input_data)
            if input_data.invalid_postcode:
                response.avisos.append("cep_invalido_ignorado")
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

    @app.post("/v1/padronizar/lote", response_model=list[BatchResult], tags=["padronização"])
    def standardize_batch(batch: BatchInput, request: Request):
        if not request.app.state.ready:
            raise HTTPException(503, "Artefatos indisponíveis ou inválidos")
        results = []
        for item in batch.enderecos:
            try:
                address = AddressInput.model_validate(
                    {"max_correspondencias": batch.max_correspondencias, **item.endereco}
                )
                results.append(BatchResult(id=item.id, resultado=standardize(address, request)))
            except ValidationError as error:
                details = "; ".join(
                    f"{'.'.join(map(str, entry['loc']))}: {entry['msg']}" for entry in error.errors()
                )
                results.append(BatchResult(id=item.id, erro=details))
            except HTTPException as error:
                results.append(BatchResult(id=item.id, erro=str(error.detail)))
        return results

    # A URL da função exige IAM. O contrato público de 20 itens permanece inalterado.
    if os.getenv("CNEFE_PROVIDER") == "aws_lambda":

        @app.post("/internal/csv", response_model=list[BatchResult], include_in_schema=False)
        def worker_batch(batch: WorkerBatchInput, request: Request):
            return standardize_batch(batch, request)

    return app


app = create_app()
