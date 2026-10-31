FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false \
    HF_HOME=/home/app/.cache/huggingface CNEFE_ARTIFACTS=/home/app/artifacts/pilot

WORKDIR /app
COPY requirements-runtime.lock ./
# CPU Basic não precisa de CUDA; o índice oficial CPU evita instalar bibliotecas GPU.
RUN pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-runtime.lock
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps --no-build-isolation . \
    && useradd --create-home --uid 1000 app
USER app
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=10s --start-period=180s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/prontidao', timeout=8)"
CMD ["uvicorn", "address_standardizer.api:app", "--host", "0.0.0.0", "--port", "7860", "--workers", "1", "--no-access-log"]
