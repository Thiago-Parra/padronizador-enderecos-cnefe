#!/usr/bin/env bash
# Executar na raiz. A imagem do emulador nunca é enviada ao ECR.
set -euo pipefail
docker build --platform linux/amd64 --provenance=false -t cnefe-api:local .
docker build --platform linux/amd64 --provenance=false -t cnefe-lambda:local \
    --build-context "national=${NATIONAL_DIR:-build/national-D}" -f deployment/aws/Dockerfile .
# A soma dos tamanhos de camadas no histórico é uma estimativa.
docker history cnefe-lambda:local
bash deployment/aws/emulate.sh
