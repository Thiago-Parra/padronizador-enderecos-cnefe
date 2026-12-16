"""Extrai candidatos da busca híbrida em blocos retomáveis para comparar ranqueadores."""

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import torch
from sentence_transformers import SentenceTransformer
from threadpoolctl import threadpool_limits

from address_standardizer.datasets import PARTITION_FILES, read_jsonl
from address_standardizer.features import FEATURE_NAMES
from address_standardizer.municipal_storage import MunicipalStorageEngine
from address_standardizer.schemas import AddressInput


class BatchEncoder:
    """Usa o mesmo MiniLM da API; pré-calcula as entradas do bloco em lote na CPU."""

    def __init__(self, model):
        self.model = model
        self.cache = {}

    def prepare(self, texts):
        unique = list(dict.fromkeys(texts))
        self.cache = dict(
            zip(
                unique,
                self.model.encode(unique, batch_size=32, normalize_embeddings=True, show_progress_bar=False),
            )
        )

    def encode(self, texts, **kwargs):
        if all(text in self.cache for text in texts):
            return np.stack([self.cache[text] for text in texts])
        return self.model.encode(texts, **kwargs)


def extract(engine, rows, rng):
    features, meta = [], []
    for seq, row in enumerate(rows):
        candidates, _, _ = engine.retrieve_internal(AddressInput(**row["entrada"]))
        # A ordem de desempate é a mesma da API. Índices locais identificam ruas distintas.
        candidates.sort(key=lambda c: (c["rua"]["id"], c["local"]["id"]))
        street_ids = {}
        negative = []
        positive = []
        for c in candidates:
            street = c["rua"]["id"]
            item = (
                c,
                street_ids.setdefault(street, len(street_ids)),
                street in row["logradouros_aceitaveis"],
                c["local"]["id"] in row["localizacoes_aceitaveis"],
            )
            (positive if item[3] else negative).append(item)
        if row["particao"] == "treino":
            # Guarda todos os positivos e até 12 negativos uniformes. A calibração
            # e as métricas usam o conjunto completo de candidatos, sem subamostragem.
            if len(negative) > 12:
                negative = [negative[i] for i in sorted(rng.choice(len(negative), 12, replace=False))]
        for candidate, street, street_ok, local_ok in sorted(
            positive + negative, key=lambda t: (t[0]["rua"]["id"], t[0]["local"]["id"])
        ):
            features.append(candidate["atributos"])
            meta.append((seq, street, street_ok, local_ok, candidate["exato"]))
    frame = pd.DataFrame(
        np.array(features, dtype="float32").reshape(-1, len(FEATURE_NAMES)), columns=FEATURE_NAMES
    )
    for i, name in enumerate(("query", "street", "street_ok", "local_ok", "exact")):
        frame[name] = np.fromiter((m[i] for m in meta), dtype="int32")
    return frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, default=Path("data/national-synthetic-200k"))
    parser.add_argument("--output", type=Path, default=Path("results/national-rankers-v2/pairs"))
    parser.add_argument("--root", type=Path, default=Path("artifacts/national-hybrid"))
    parser.add_argument("--states", nargs="+", help="Processa apenas estas UFs.")
    args = parser.parse_args()
    torch.set_num_threads(3)
    encoder = BatchEncoder(
        SentenceTransformer(str(args.root / "encoder"), device="cpu", local_files_only=True)
    )
    for dest in sorted(args.samples.glob("*/manifest.json")):
        uf = dest.parent.name
        if args.states and uf not in args.states:
            continue
        engine = MunicipalStorageEngine(args.root / uf, encoder)
        start = time.monotonic()
        for part, filename in PARTITION_FILES.items():
            rows = read_jsonl(dest.parent / filename)
            for offset in range(0, len(rows), 128):
                block = rows[offset : offset + 128]
                folder = args.output / part / uf
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"{offset:06}.parquet"
                if path.exists():
                    if pq.read_schema(path).names[: len(FEATURE_NAMES)] != FEATURE_NAMES:
                        raise ValueError(f"Bloco com atributos de outra versão: {path}. Use outra saída.")
                    continue
                encoder.prepare(
                    text for r in block for text in (r["entrada"]["logradouro"], r["entrada"]["municipio"])
                )
                with threadpool_limits(limits=1, user_api="blas"):
                    frame = extract(engine, block, np.random.default_rng(42 + offset))
                # O arquivo de consultas preserva também falhas de recuperação.
                path.with_suffix(".json").write_text(
                    json.dumps([[r["id"], bool(r["logradouros_aceitaveis"])] for r in block]), encoding="utf8"
                )
                frame.to_parquet(path.with_suffix(".tmp"), index=False)
                os.replace(path.with_suffix(".tmp"), path)
        print(uf, round(time.monotonic() - start, 1), flush=True)


if __name__ == "__main__":
    main()
