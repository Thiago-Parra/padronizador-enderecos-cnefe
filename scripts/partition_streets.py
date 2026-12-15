"""Gera B e C a partir de A e a camada D a partir de C, sem treinar os modelos."""

import argparse
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import joblib
import numpy as np

from address_standardizer.artifacts import INFERENCE_FILES, sha256, verify_manifest, write_json
from address_standardizer.municipal_catalog import MunicipalCatalog
from address_standardizer.runtime import check_release
from address_standardizer.street_records import write_records


def assemble(source: Path, layer: Path, output: Path):
    """Monta uma cópia local imutável de D com links físicos para os dados de C."""
    if output.exists():
        raise ValueError("Escolha uma pasta nova")
    root = output.with_name(f".{output.name}-{uuid4().hex}")
    root.mkdir(parents=True)
    try:
        for path in source.rglob("*"):
            relative = path.relative_to(source)
            if path.is_file() and not (layer / relative).exists():
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                os.link(path, root / relative)
        shutil.copytree(layer, root, dirs_exist_ok=True)
        check_release(root, root / "release.json")
        root.rename(output)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


def partition(source: Path, output: Path, layout: str):
    if layout not in {"B", "C", "D"} or output.exists():
        raise ValueError("Escolha B, C ou D e uma pasta nova")
    check_release(source, source / "release.json")
    release = json.loads((source / "release.json").read_text(encoding="utf8"))
    output.parent.mkdir(parents=True, exist_ok=True)
    # Uma pasta irmã herda as permissões do build. No Windows, TemporaryDirectory
    # pode restringir a leitura ao usuário que gerou os arquivos.
    root = output.with_name(f".{output.name}-{uuid4().hex}")
    root.mkdir()
    try:
        if layout != "D":
            shutil.copytree(source / "encoder", root / "encoder")
        for uf in sorted(release["states"]):
            src, dst = source / uf, root / uf
            manifest = verify_manifest(src, inference_only=True)
            if layout == "D":
                if manifest.get("particao") != "C":
                    raise ValueError("A configuração D deriva do pacote C")
                dst.mkdir()
                # A camada incremental contém apenas as adições e os novos manifestos.
                with closing(
                    sqlite3.connect((src / "reference.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
                ) as db:
                    for code in manifest["cobertura"]:
                        relative = Path("municipalities") / code
                        (dst / relative).mkdir(parents=True)
                        target = dst / relative / "streets.bin"
                        with np.load(src / relative / "tfidf.npz") as data:
                            write_records(target, db, code, data["ids"])
                        manifest["arquivos"][target.relative_to(dst).as_posix()] = sha256(target)
                manifest["particao"] = layout
                write_json(dst / "manifest.json", manifest)
                release["states"][uf] = sha256(dst / "manifest.json")
                print(uf, flush=True)
                continue
            if manifest.get("particao", "A") != "A":
                raise ValueError("Use o pacote estadual original")
            dst.mkdir()
            for name in INFERENCE_FILES - {"indexes.joblib"}:
                if layout == "C" and name in {"municipal-streets.npz", "municipal-vectors.npy"}:
                    continue
                shutil.copyfile(src / name, dst / name)
            indexes = joblib.load(src / "indexes.joblib", mmap_mode="r")
            matrix = indexes.pop("matriz")
            indexes.pop("posicao_texto", None)
            joblib.dump(indexes, dst / "indexes.joblib")
            catalog = MunicipalCatalog(src)
            if set(catalog.blocks) != set(manifest["cobertura"]):
                raise ValueError("Cobertura inconsistente")
            for code, block in catalog.blocks.items():
                if len(code) != 7 or not code.isdecimal():
                    raise ValueError("Código municipal inválido")
                folder = dst / "municipalities" / code
                folder.mkdir(parents=True)
                positions = catalog.lexical_positions[block]
                rows = matrix[positions].tocsr()
                # Mantém a ordem dos IDs e a identidade das linhas repetidas para o ranqueador.
                extra = {}
                if layout == "C":
                    extra = dict(ids=catalog.ids[block], positions=positions)
                    np.save(folder / "embeddings.npy", catalog.vectors[block])
                np.savez(
                    folder / "tfidf.npz",
                    data=rows.data,
                    indices=rows.indices,
                    indptr=rows.indptr,
                    shape=rows.shape,
                    **extra,
                )
            manifest["particao"] = layout
            manifest["arquivos"] = {
                p.relative_to(dst).as_posix(): sha256(p) for p in sorted(dst.rglob("*")) if p.is_file()
            }
            write_json(dst / "manifest.json", manifest)
            release["states"][uf] = sha256(dst / "manifest.json")
            print(uf, len(catalog.blocks), flush=True)
        write_json(root / "release.json", release)
        root.rename(output)
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("layout", choices=["B", "C", "D"])
    parser.add_argument("--assemble", type=Path, help="Monta D localmente a partir da camada já gerada")
    args = parser.parse_args()
    if args.assemble and args.layout == "D":
        assemble(args.source, args.output, args.assemble)
    else:
        partition(args.source, args.output, args.layout)
