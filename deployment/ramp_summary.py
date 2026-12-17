"""Consolida a rampa por segundo de envio planejado e conserva os erros."""

import csv
import json
import sys
from collections import Counter
from pathlib import Path

import pandas as pd


def summarize(folder):
    rows = []
    names = ["hf", "lambda", "snapstart"]
    if (folder / "aquecido/lambda.json").is_file():
        names.append("aquecido/lambda")
    output = folder
    for provider in ("hf", "snapstart"):
        repeat = folder / f"{provider}-repeat"
        if (repeat / f"{provider}.json").is_file():
            names.append(f"{provider}-repeat/{provider}")
            output = repeat
    for name in names:
        summary = json.loads((folder / f"{name}.json").read_text(encoding="utf8"))
        with (folder / f"{name}.csv").open(encoding="utf-8-sig") as source:
            records = list(csv.DictReader(source, delimiter=";"))
        if name == "aquecido/lambda":
            for record in records:
                record["ambiente"] = "lambda_aquecido"
        if "-repeat/" in name:
            for record in records:
                record["ambiente"] = name.split("/")[-1] + "_repeticao"
        if sorted(int(r["id"]) for r in records) != list(range(1, summary["enviadas"] + 1)):
            raise ValueError(f"IDs ausentes ou duplicados em {name}")
        rows.extend(records)
        print(summary, Counter(r["erro"] or "ok" for r in records))
    data = pd.DataFrame(rows)
    for field in ("id", "segundo", "rps_alvo", "inicio_s", "fim_s", "atraso_ms", "latencia_ms", "valido"):
        data[field] = pd.to_numeric(data[field])
    data = data.sort_values(["ambiente", "id"])
    data["segundo_real"] = data.inicio_s.astype(int) + 1
    data["segundo_fim"] = data.fim_s.astype(int) + 1
    data["sucesso_ms"] = data.latencia_ms.where(data.valido == 1)
    data["limitada"] = (data.http == "429").astype(int)
    summary = data.groupby(["ambiente", "segundo"]).agg(
        enviadas=("id", "size"),
        validas=("valido", "sum"),
        http_429=("limitada", "sum"),
        p50_ms=("sucesso_ms", "median"),
        p95_ms=("sucesso_ms", lambda x: x.quantile(0.95)),
        max_ms=("sucesso_ms", "max"),
        atraso_max_ms=("atraso_ms", "max"),
    )
    summary["falhas"] = summary.enviadas - summary.validas
    summary["rps_alvo"] = summary.index.get_level_values("segundo")
    for frame, filename in [(data, "consultas"), (summary.reset_index(), "por-segundo")]:
        frame.to_csv(
            output / f"{filename}.csv",
            index=False,
            encoding="utf-8-sig",
            sep=";",
            decimal=",",
            float_format="%.6f",
        )


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
