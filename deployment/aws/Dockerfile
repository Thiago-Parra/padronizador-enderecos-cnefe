# A imagem base é o mesmo build da API do Space, com código e dependências.
ARG API_IMAGE=cnefe-api:local
FROM public.ecr.aws/awsguru/aws-lambda-adapter:0.9.1@sha256:46d6625e68cbbdd2efab4a20245977664513f13ffef47915b000d431adcea0b4 AS adapter
FROM ${API_IMAGE} AS lambda
COPY --from=adapter /lambda-adapter /opt/extensions/lambda-adapter
# O contexto adicional só contém o pacote de inferência validado.
COPY --from=national / /opt/national/
RUN python -m address_standardizer.runtime
ENV CNEFE_PROVIDER=aws_lambda CNEFE_NATIONAL_ROOT=/opt/national \
    CNEFE_RELEASE=/opt/national/release.json CNEFE_STRATEGY=hybrid \
    CNEFE_PRELOAD=true CNEFE_CACHE_SIZE=27 CNEFE_TFIDF_IN_MEMORY=1 \
    AWS_LWA_PORT=7860 AWS_LWA_READINESS_CHECK_PATH=/prontidao AWS_LWA_ASYNC_INIT=true \
    HOME=/tmp HF_HOME=/tmp/huggingface HF_HUB_OFFLINE=1
HEALTHCHECK NONE
CMD ["uvicorn", "address_standardizer.api:app", "--host", "0.0.0.0", "--port", "7860", "--workers", "1", "--no-access-log"]
