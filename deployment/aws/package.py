"""Empacota somente os arquivos efetivamente utilizados pela inferência híbrida."""

import argparse
import json
import shutil
from pathlib import Path

from address_standardizer.artifacts import INFERENCE_FILES, verify_manifest
from address_standardizer.runtime import check_release

LOCK = Path(__file__).resolve().parents[1] / "release.json"


def package(root: Path, output: Path):
    release = json.loads(LOCK.read_text(encoding="utf-8"))
    revision = check_release(root, LOCK)
    output.mkdir(parents=True, exist_ok=False)
    for uf in release["states"]:
        verify_manifest(root / uf, inference_only=True)
        (output / uf).mkdir()
        for name in sorted(INFERENCE_FILES | {"manifest.json"}):
            shutil.copyfile(root / uf / name, output / uf / name)
    for name in release["encoder"]:
        dest = output / "encoder" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / "encoder" / name, dest)
    size = sum(p.stat().st_size for p in output.rglob("*") if p.is_file())
    # O marcador final impede o build de pacotes interrompidos.
    shutil.copyfile(LOCK, output / "release.json")
    print(f"{revision} | 27 UFs | {size / 2**30:.3f} GiB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path, default=Path("build/national"))
    args = parser.parse_args()
    source = args.source
    if source is None:
        from huggingface_hub import snapshot_download

        info = json.loads(LOCK.read_text(encoding="utf-8"))
        patterns = [f"*/{name}" for name in INFERENCE_FILES | {"manifest.json"}]
        source = Path(
            snapshot_download(
                info["dataset"],
                revision=info["revision"],
                repo_type="dataset",
                # O cache normal do Hub no Linux usa links fora da raiz verificada.
                local_dir=Path("build") / "source" / info["revision"],
                allow_patterns=patterns + ["encoder/*"],
            )
        )
    package(source, args.output)
