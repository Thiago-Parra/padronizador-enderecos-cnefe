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


def verify_manifest(artifact_dir: Path, expected: str | None = None) -> dict:
    path = artifact_dir / "manifest.json"
    if expected and sha256(path) != expected:
        raise ValueError("Manifesto diferente da versão autorizada")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("formato") != 1:
        raise ValueError("Formato de artefatos não suportado")
    root = artifact_dir.resolve()
    for relative, digest in manifest["arquivos"].items():
        file = (artifact_dir / relative).resolve()
        if not file.is_relative_to(root) or not file.is_file() or sha256(file) != digest:
            raise ValueError(f"Artefato ausente ou corrompido: {relative}")
    for required in [
        "reference.sqlite",
        "catalog.parquet",
        "locations.parquet",
        "indexes.joblib",
        "municipalities.parquet",
        "domains.json",
    ]:
        if required not in manifest["arquivos"]:
            raise ValueError(f"Manifesto incompleto: {required}")
    return manifest
