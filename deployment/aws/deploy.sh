#!/usr/bin/env bash
# Usa um repositório ECR privado já criado na região da função.
set -euo pipefail
: "${AWS_REGION:?Defina a região}"
: "${ECR_REPOSITORY:?Informe o nome do repositório ECR}"
stack=cnefe-national
registry=$(aws ecr describe-repositories --region "$AWS_REGION" --repository-names "$ECR_REPOSITORY" --query 'repositories[0].repositoryUri' --output text)
tag="$(git rev-parse --short=12 HEAD)-$(date +%s)"
image="$registry:$tag"
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${registry%%/*}"
trap 'docker logout "${registry%%/*}" >/dev/null' EXIT
docker tag cnefe-lambda:local "$image"
docker push "$image"
digest=$(aws ecr describe-images --region "$AWS_REGION" --repository-name "$ECR_REPOSITORY" --image-ids imageTag="$tag" --query 'imageDetails[0].imageDigest' --output text)
aws cloudformation deploy --stack-name "$stack" --region "$AWS_REGION" \
    --template-file deployment/aws/template.yaml --capabilities CAPABILITY_IAM --tags "Project=Padronizador Enderecos CNEFE" \
    --parameter-overrides "ImageUri=$registry@$digest" "Memory=${MEMORY_MB:-3008}" "Concurrency=${CONCURRENCY:-0}"
url=$(aws cloudformation describe-stacks --stack-name "$stack" --region "$AWS_REGION" \
    --query "Stacks[0].Outputs[?OutputKey=='Endpoint'].OutputValue" --output text)
[[ "$url" == https://*.lambda-url.*.on.aws/ ]] || exit 1
if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
    echo "::add-mask::${url%/}"
fi
python deployment/check.py --url "$url" --compare-hf
python deployment/check.py --url "$url" --national
