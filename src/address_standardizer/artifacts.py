"""Manifestos verificáveis e publicação atômica dos artefatos locais."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from address_standardizer import __version__


def code_fingerprint() -> str:
    """Hash do código/configuração, independente de CRLF/LF e do diretório."""
    root = Path(__file__).parent
    digest = hashlib.sha256()
    for file in sorted(p for p in root.rglob("*") if p.suffix in {".py", ".json"}):
        digest.update(file.relative_to(root).as_posix().encode())
        digest.update(file.read_text(encoding="utf-8").encode())
    return digest.hexdigest()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(temporary, path)


def write_manifest(artifact_dir: Path, **metadata: object) -> dict:
    path = artifact_dir / "manifest.json"
    previous = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    previous.update(metadata)
    previous.update({"formato": 1, "codigo": __version__, "gerado_em": datetime.now(UTC).isoformat()})
    previous["arquivos"] = {
        str(p.relative_to(artifact_dir)).replace("\\", "/"): sha256(p)
        for p in sorted(artifact_dir.rglob("*"))
        if p.is_file()
        and p.name != "manifest.json"
        and not p.name.endswith(".tmp")
        and ".cache" not in p.relative_to(artifact_dir).parts
    }
    write_json(path, previous)
    return previous


# O pacote de inferência conserva o manifesto original para manter a identidade
# dos dados. A lista mínima só se aplica à leitura seletiva híbrida.
INFERENCE_FILES = frozenset(
    {
        "reference.sqlite",
        "domains.json",
        "indexes.joblib",
        "municipalities.parquet",
        "embeddings.json",
        "municipal-streets.npz",
        "municipal-vectors.npy",
        "municipality-embeddings.npz",
        "street-locations.npz",
        "ranker-hybrid.joblib",
    }
)


def inference_files(manifest: dict) -> set[str]:
    """O pacote municipal conserva o vetorizador e os índices de municípios na UF."""
    files = set(INFERENCE_FILES)
    layout = manifest.get("particao", "A")
    if layout not in {"A", "B", "C", "D"}:
        raise ValueError("Partição desconhecida")
    if layout in {"C", "D"}:
        files.difference_update({"municipal-streets.npz", "municipal-vectors.npy"})
    if layout != "A":
        for code in manifest["cobertura"]:
            if len(code) != 7 or not code.isdecimal():
                raise ValueError("Código municipal inválido")
            files.add(f"municipalities/{code}/tfidf.npz")
            if layout in {"C", "D"}:
                files.add(f"municipalities/{code}/embeddings.npy")
            if layout == "D":
                files.add(f"municipalities/{code}/streets.bin")
    return files


def verify_manifest(
    artifact_dir: Path,
    expected: str | None = None,
    *,
    require_index: bool = True,
    inference_only: bool = False,
    image_sizes: dict[str, int] | None = None,
) -> dict:
    path = artifact_dir / "manifest.json"
    if expected and sha256(path) != expected:
        raise ValueError("Manifesto diferente da versão autorizada")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("formato") != 1:
        raise ValueError("Formato de artefatos não suportado")
    root = artifact_dir.resolve()
    files = manifest["arquivos"]
    if inference_only:
        required_files = inference_files(manifest)
        if not required_files.issubset(files):
            raise ValueError("Manifesto híbrido incompleto")
        files = {name: files[name] for name in required_files}
    for relative, digest in files.items():
        if inference_only and image_sizes is not None and relative.startswith("municipalities/"):
            # Na imagem imutável o tamanho é conferido ao abrir o município.
            if relative not in image_sizes:
                raise ValueError(f"Inventário incompleto: {relative}")
            continue
        file = (artifact_dir / relative).resolve()
        if not file.is_relative_to(root) or not file.is_file():
            raise ValueError(f"Artefato ausente ou corrompido: {relative}")
        # Na imagem Lambda somente leitura, o build já conferiu cada hash.
        # Uma leitura sequencial em produção materializaria até os vetores
        # dos municípios que não participam desta consulta.
        if inference_only and image_sizes is not None:
            if image_sizes.get(relative) != file.stat().st_size:
                raise ValueError(f"Tamanho inesperado: {relative}")
        elif sha256(file) != digest:
            raise ValueError(f"Artefato ausente ou corrompido: {relative}")
    if inference_only:
        return manifest
    for required in [
        "reference.sqlite",
        "catalog.parquet",
        "locations.parquet",
        *(["indexes.joblib"] if require_index else []),
        "municipalities.parquet",
        "domains.json",
    ]:
        if required not in manifest["arquivos"]:
            raise ValueError(f"Manifesto incompleto: {required}")
    return manifest
