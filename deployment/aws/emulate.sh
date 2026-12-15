#!/usr/bin/env bash
set -euo pipefail
docker build --platform linux/amd64 --provenance=false -t cnefe-rie:local -f deployment/aws/Dockerfile.emulator .
id=$(docker run --rm -d --read-only --tmpfs /tmp:rw,size=512m -p 127.0.0.1::8080 cnefe-rie:local)
trap 'docker stop "$id" >/dev/null' EXIT
url=$(docker port "$id" 8080/tcp | head -1)
python deployment/check.py --url "http://$url" --emulator --wait 90
