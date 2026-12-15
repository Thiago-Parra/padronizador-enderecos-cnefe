"""Atualiza um Space existente com um commit atômico de código, sem trocar hardware."""

import argparse
import json
import os
import time
from pathlib import Path

from huggingface_hub import CommitOperationAdd, HfApi

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "thiagoparra/padronizador-enderecos-cnefe-"


def operations(target):
    if target == "ui":
        base = ROOT / "streamlit-ui"
        names = ["app.py", "providers.py", "requirements.txt", "Dockerfile", "README.md"]
    else:
        base = ROOT
        names = ["pyproject.toml", "requirements-runtime.lock", "deployment/release.json"]
        names.extend(
            p.relative_to(base).as_posix()
            for p in sorted((base / "src/address_standardizer").rglob("*"))
            if p.suffix in {".py", ".json"}
        )
    changes = [CommitOperationAdd(name, base / name) for name in names]
    if target == "api":
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        dockerfile += """
COPY deployment/release.json /app/release.json
ENV CNEFE_PROVIDER=huggingface CNEFE_RELEASE=/app/release.json CNEFE_PRELOAD=true CNEFE_CACHE_SIZE=27
"""
        changes.append(CommitOperationAdd("Dockerfile", dockerfile.encode()))
    return changes


def check_hardware(runtime):
    # Em suspensão, apenas o hardware solicitado pode estar preenchido.
    if (runtime.requested_hardware or runtime.hardware) != "cpu-basic" or runtime.hardware not in (
        None, "cpu-basic"
    ):
        raise ValueError("O Space precisa usar CPU Basic")


def wait_for_revision(api, space, revision, timeout=1500):
    # A versão anterior pode continuar respondendo enquanto a nova imagem é construída.
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = api.space_info(space)
        if info.sha != revision:
            raise RuntimeError("Outra publicação alterou a revisão esperada")
        runtime = info.runtime
        check_hardware(runtime)
        stage = runtime.stage
        print(space, stage, revision, flush=True)
        if stage == "RUNNING" and runtime.raw.get("sha") == revision:
            return
        if stage in {"BUILD_ERROR", "RUNTIME_ERROR", "CONFIG_ERROR", "PAUSED"}:
            raise RuntimeError(f"Space indisponível: {stage}")
        time.sleep(15)
    raise TimeoutError("A revisão esperada não entrou em execução")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["ui", "api"])
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--parent")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    space = PREFIX + ("ui" if args.target == "ui" else "br-hibrido")
    files = operations(args.target)
    print(space, len(files), "arquivos")
    if args.publish or args.verify:
        if args.publish and os.getenv("GITHUB_ACTIONS") and not os.getenv("HF_TOKEN"):
            raise SystemExit("Configure HF_TOKEN no ambiente huggingface")
        api = HfApi()
        current = api.space_info(space)
        check_hardware(current.runtime)
        if current.runtime.stage == "SLEEPING":
            import requests

            # Acorda o Space sem reinício forçado ou alteração de hardware.
            path = "/prontidao" if args.target == "api" else "/_stcore/health"
            requests.get(f"https://{space.replace('/', '-')}.hf.space{path}", timeout=180)
        if args.publish and args.target == "api":
            settings = api.get_space_variables(space)
            release = json.loads((ROOT / "deployment/release.json").read_text(encoding="utf-8"))
            required = {
                "CNEFE_NATIONAL_HF_REPO": release["dataset"],
                "CNEFE_HF_REVISION": release["revision"],
                "CNEFE_STRATEGY": "hybrid",
                "CNEFE_TFIDF_IN_MEMORY": "1",
            }
            if (
                any(settings[k].value != v for k, v in required.items())
                or not settings["CNEFE_NATIONAL_ROOT"].value
            ):
                raise ValueError("Configuração do Space incompatível com a versão nacional")
        revision = current.sha
        if args.publish:
            print("Revisão anterior:", revision)
            source = os.getenv("GITHUB_SHA", "local")
            commit = api.create_commit(
                repo_id=space,
                repo_type="space",
                operations=files,
                parent_commit=args.parent or current.sha,
                commit_message=f"Atualiza {args.target} a partir de {source}",
            )
            revision = commit.oid
        wait_for_revision(api, space, revision)
