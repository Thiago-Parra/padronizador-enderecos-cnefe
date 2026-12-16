"""Distribui consultas entre municípios pelo método dos maiores restos."""

import argparse
import json
from collections import Counter
from pathlib import Path

import pandas as pd

from address_standardizer.artifacts import sha256, write_json
from address_standardizer.datasets import PARTITION_FILES, generate_samples, read_jsonl


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=200_000)
    parser.add_argument("--root", type=Path, default=Path("artifacts/national-hybrid"))
    parser.add_argument("--output", type=Path, default=Path("data/national-synthetic-200k"))
    args = parser.parse_args()
    counts = {}
    states = sorted(args.root.glob("*/catalog.parquet"))
    for path in states:
        by_city = pd.read_parquet(path, columns=["codigo_municipio"]).codigo_municipio.value_counts()
        counts.update(by_city.to_dict())
    total = sum(counts.values())
    if len(states) != 27 or not 0 < args.size <= total:
        raise ValueError("Verifique a referência nacional e o tamanho da amostra")
    quotas = {code: count * args.size // total for code, count in counts.items()}
    order = sorted(counts, key=lambda code: (-(counts[code] * args.size % total), code))
    for code in order[: args.size - sum(quotas.values())]:
        quotas[code] += 1
    actual = Counter()
    partitions = Counter()
    manifests = {}
    for path in states:
        uf = path.parent.name
        dest = args.output / uf
        if not (dest / "manifest.json").exists():
            generate_samples(
                path.parent, dest, municipal_quotas=quotas, seed=42 + ord(uf[0]) * 256 + ord(uf[1])
            )
        manifest = json.loads((dest / "manifest.json").read_text(encoding="utf8"))
        for part, filename in PARTITION_FILES.items():
            if sha256(dest / filename) != manifest["arquivos"][filename]:
                raise ValueError(f"Partição alterada: {uf}/{filename}")
            rows = read_jsonl(dest / filename)
            actual.update(row["codigo_municipio_origem"] for row in rows)
            partitions[part] += len(rows)
        manifests[uf] = sha256(dest / "manifest.json")
        print(uf, sum(actual.values()), flush=True)
    assert actual == Counter(quotas)
    report = {
        "consultas": args.size,
        "particoes": dict(partitions),
        "logradouros": total,
        "municipios_representados": len(+actual),
        "cotas": quotas,
        "manifestos_estaduais": manifests,
    }
    write_json(args.output / "manifest.json", report)
    print(json.dumps({k: v for k, v in report.items() if k not in {"cotas", "manifestos_estaduais"}}))


if __name__ == "__main__":
    main()
