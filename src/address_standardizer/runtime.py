"""Configuração comum de execução e integridade do pacote nacional."""

import json
import os
from dataclasses import dataclass
from pathlib import Path

from address_standardizer.artifacts import inference_files, sha256, verify_manifest, write_json
from address_standardizer.normalization import UFS


@dataclass(frozen=True)
class RuntimeConfig:
    provider: str
    preload: bool
    cache_size: int
    require_full_coverage: bool

    @classmethod
    def from_env(cls):
        provider = os.getenv("CNEFE_PROVIDER", "local")
        if provider not in {"local", "huggingface", "aws_lambda"}:
            raise ValueError("Provedor desconhecido")
        cache_size = int(os.getenv("CNEFE_CACHE_SIZE", "27"))
        default_preload = "false" if provider == "aws_lambda" and cache_size < 27 else "true"
        value = os.getenv("CNEFE_PRELOAD", default_preload).lower()
        if value not in {"1", "true", "0", "false"}:
            raise ValueError("CNEFE_PRELOAD inválido")
        return cls(provider, value in {"1", "true"}, cache_size, provider != "local")


def check_release(root: Path, lock: Path, image_sizes: dict | None = None) -> str:
    """Confere a identidade antes de desserializar. Cada UF confere seus dados ao abrir."""
    release = json.loads(lock.read_text(encoding="utf-8"))
    if set(release["states"]) != UFS or not release["encoder"]:
        raise ValueError("Versão nacional incompleta")
    for uf, digest in release["states"].items():
        if sha256(root / uf / "manifest.json") != digest:
            raise ValueError(f"Manifesto inesperado em {uf}")
    for name, digest in release["encoder"].items():
        file = root / "encoder" / name
        if image_sizes is not None:
            if image_sizes["encoder"].get(name) != file.stat().st_size:
                raise ValueError("Tamanho inesperado no encoder")
        elif sha256(file) != digest:
            raise ValueError("Encoder incompatível")
    return release["revision"]


def verify_image(root: Path, lock: Path, output: Path):
    """Valida os bytes finais de todas as UFs antes de selar a imagem do Lambda."""
    check_release(root, lock)
    release = json.loads(lock.read_text(encoding="utf-8"))
    sizes = {"encoder": {k: (root / "encoder" / k).stat().st_size for k in release["encoder"]}}
    for uf in sorted(UFS):
        manifest = verify_manifest(root / uf, inference_only=True)
        sizes[uf] = {k: (root / uf / k).stat().st_size for k in sorted(inference_files(manifest))}
    write_json(output, {"release": sha256(lock), "sizes": sizes})


def image_inventory(root: Path, lock: Path):
    # O inventário fica em outra camada da imagem, fora do diretório de dados.
    # Instalações em outras pastas continuam verificando os arquivos completos.
    marker = Path("/home/app/verified-national.json")
    if root != Path("/opt/national") or not marker.is_file():
        return None
    contents = json.loads(marker.read_text(encoding="utf-8"))
    if contents["release"] != sha256(lock) or set(contents["sizes"]) != UFS | {"encoder"}:
        raise ValueError("Imagem incompatível com a versão nacional")
    return contents["sizes"]


if __name__ == "__main__":
    verify_image(
        Path("/opt/national"), Path("/opt/national/release.json"), Path("/home/app/verified-national.json")
    )
