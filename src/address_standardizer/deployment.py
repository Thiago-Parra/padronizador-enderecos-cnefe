"""Prepara pacote revisável para upload; nunca contrata ou troca hardware."""

from __future__ import annotations

import shutil
from pathlib import Path

from address_standardizer.artifacts import sha256, verify_manifest, write_json


def package_release(root: Path, artifact_dir: Path, destination: Path) -> dict:
    manifest = verify_manifest(artifact_dir)
    if destination.exists():
        raise FileExistsError("Use uma pasta nova para o pacote de publicação")
    space, data = destination / "space", destination / "artifacts"
    space.mkdir(parents=True)
    data.mkdir()
    shutil.copy2(root / "docs/artifact-card.md", data / "README.md")
    shutil.copy2(root / "docs/licenses/Apache-2.0-encoder.txt", data / "LICENSE-encoder.txt")
    for name in ("README.md", "Dockerfile", "pyproject.toml", "requirements-runtime.lock"):
        shutil.copy2(root / name, space / name)
    shutil.copytree(root / "src", space / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    shutil.copytree(root / "docs", space / "docs")
    for name in (*manifest["arquivos"], "manifest.json"):
        destination_file = data / name
        destination_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(artifact_dir / name, destination_file)
    configuration = {
        "space_sugerido": "thiagoparra/padronizador-enderecos-cnefe",
        "dataset_sugerido": "thiagoparra/padronizador-enderecos-cnefe-artifacts",
        "hardware": "cpu-basic",
        "publicado": False,
        "variaveis": {
            "CNEFE_HF_REPO": "thiagoparra/padronizador-enderecos-cnefe-artifacts",
            "CNEFE_HF_REVISION": "PREENCHER_COM_COMMIT_DE_40_CARACTERES_DO_DATASET",
            "CNEFE_HF_MANIFEST_SHA256": sha256(artifact_dir / "manifest.json"),
        },
    }
    write_json(destination / "deployment.json", configuration)
    return configuration


def diagnose_gpu() -> dict:
    import torch

    result = {
        "torch": torch.__version__,
        "cuda_compilada": torch.version.cuda,
        "cuda_disponivel": torch.cuda.is_available(),
        "arquiteturas": torch.cuda.get_arch_list(),
    }
    if torch.cuda.is_available():
        result["gpu"] = torch.cuda.get_device_name(0)
        result["capacidade"] = list(torch.cuda.get_device_capability(0))
        x = torch.ones((128, 128), device="cuda")
        result["multiplicacao_ok"] = float((x @ x)[0, 0].item()) == 128
        # A compatibilidade efetiva precisa exercitar o encoder, não só CUDA.
        result["proximo_teste"] = "cnefe embeddings --device cuda --batch-size 8"
    return result
