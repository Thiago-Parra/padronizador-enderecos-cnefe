"""Métricas por consulta, sem contar localizações repetidas como ruas recuperadas."""

from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import psutil

from address_standardizer.artifacts import code_fingerprint, sha256, write_json
from address_standardizer.datasets import PARTITION_FILES, PARTITIONS, read_jsonl, split
from address_standardizer.schemas import AddressInput
from address_standardizer.search import SearchEngine


def wilson(hits: int, total: int) -> list[float] | None:
    """Intervalo binomial de 95%; complementado por bootstrap de famílias."""
    if not total:
        return None
    p, z = hits / total, 1.959963984540054
    center = (p + z * z / (2 * total)) / (1 + z * z / total)
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return [max(0.0, center - margin), min(1.0, center + margin)]


def validate_partitions(artifact_dir: Path, samples: Path) -> dict[str, list[dict]]:
    manifest = json.loads((samples / "manifest.json").read_text(encoding="utf-8"))
    if manifest["referencia_sha256"] != sha256(artifact_dir / "reference.sqlite"):
        raise ValueError("Amostras geradas de outra referência")
    data, seen_partitions = {}, {}
    for p in PARTITIONS:
        file = samples / PARTITION_FILES[p]
        if sha256(file) != manifest["arquivos"][file.name]:
            raise ValueError(f"Amostras alteradas depois da geração: {p}")
        data[p] = read_jsonl(file)
        if not data[p]:
            raise ValueError(f"Partição vazia: {p}; gere mais famílias")
        for r in data[p]:
            if r["particao"] != p:
                raise ValueError("Partição declarada incorreta")
            previous = seen_partitions.setdefault(r["familia"], p)
            if previous != p:
                raise ValueError("Vazamento: família presente em duas partições")
    return data


def validate_labels(engine: SearchEngine, records: list[dict], *, manual: bool = False) -> None:
    streets = {r["id"]: r for r in engine.streets}
    locations = {row["id"]: row for group in engine.locations.values() for row in group}
    ids = set()
    for r in records:
        if r["id"] in ids:
            raise ValueError("Identificador de consulta duplicado")
        ids.add(r["id"])
        AddressInput(**r["entrada"])
        if manual and (r.get("origem") != "manual" or not r.get("revisado") or not r.get("anotador")):
            raise ValueError("Avaliação manual exige todas as consultas revisadas e anotador identificado")
        if not set(r["logradouros_aceitaveis"]) <= streets.keys():
            raise ValueError("Rótulo de logradouro fora da referência")
        if not set(r["localizacoes_aceitaveis"]) <= locations.keys():
            raise ValueError("Rótulo de localização fora da referência")
        if any(
            locations[row]["logradouro_id"] not in r["logradouros_aceitaveis"]
            for row in r["localizacoes_aceitaveis"]
        ):
            raise ValueError("Localização aceitável não pertence a logradouro aceitável")
        if bool(r["logradouros_aceitaveis"]) != bool(r["localizacoes_aceitaveis"]):
            raise ValueError("Informe também as localizações aceitáveis, inclusive nas ambiguidades")
        if manual and any(split(streets[code]["texto"]) != "teste" for code in r["logradouros_aceitaveis"]):
            raise ValueError("Teste manual contém família utilizada no desenvolvimento")


def is_compatible(candidate: dict, record: dict) -> bool:
    return candidate["local"]["id"] in record["localizacoes_aceitaveis"]


def summarize_rows(rows: list[dict]) -> dict:
    positives = [row for row in rows if row["tem_correspondente"]]
    metrics = {}
    for name in (
        "top1_logradouro",
        "recall10_logradouros",
        "recall_recuperacao",
        "top1_localizacao",
        "acerto_lista_devolvida",
    ):
        values = [int(row[name]) for row in positives]
        groups = defaultdict(list)
        for row in positives:
            groups[row["familia"]].append(int(row[name]))
        samples = []
        if groups:
            sums = np.array([sum(g) for g in groups.values()])
            sizes = np.array([len(g) for g in groups.values()])
            rng = np.random.default_rng(42)
            for _ in range(500):
                indexes = rng.integers(0, len(groups), size=len(groups))
                samples.append(float(sums[indexes].sum() / sizes[indexes].sum()))
        metrics[name] = {
            "valor": sum(values) / len(values) if values else None,
            "n": len(values),
            "acertos": sum(values),
            "ic95_wilson": wilson(sum(values), len(values)),
            "ic95_bootstrap_familias": np.quantile(samples, [0.025, 0.975]).tolist() if samples else None,
        }
    without_warning = [row for row in rows if not row["exato"] and row["sugestao_sem_aviso"]]
    negatives = [row for row in rows if not row["tem_correspondente"]]
    metrics["precisao_aproximados_sem_aviso"] = {
        "n": len(without_warning),
        "valor": sum(row["top1_localizacao"] for row in without_warning) / len(without_warning)
        if without_warning
        else None,
        "ic95_wilson": wilson(sum(row["top1_localizacao"] for row in without_warning), len(without_warning)),
    }
    metrics["sem_correspondente"] = {
        "n": len(negatives),
        "sugestoes_sem_aviso": sum(row["sugestao_sem_aviso"] for row in negatives),
    }
    metrics["latencia_local_ms"] = {}
    for path in ("exato", "aproximado"):
        durations = [row["duracao_ms"] for row in rows if row["exato"] == (path == "exato")]
        metrics["latencia_local_ms"][path] = {
            "n": len(durations),
            **(
                dict(zip(("p50", "p95", "p99"), map(float, np.quantile(durations, [0.5, 0.95, 0.99]))))
                if durations
                else {}
            ),
        }
    return metrics


def measure(engine: SearchEngine, records: list[dict]) -> dict:
    validate_labels(engine, records)
    rows, probs, targets, suggestions = [], [], [], []
    for r in records:
        start = time.perf_counter()
        candidates, _, _ = engine.diagnose(AddressInput(**r["entrada"]))
        duration = (time.perf_counter() - start) * 1000
        distinct, seen = [], set()
        for c in candidates:
            identity = (c["rua"]["codigo_municipio"], c["rua"]["chave"])
            if identity not in seen:
                distinct.append(c)
                seen.add(identity)
            if c["probabilidade"] is not None:
                probs.append(c["probabilidade"])
                targets.append(int(is_compatible(c, r)))
        accepted_streets = set(r["logradouros_aceitaveis"])
        statistics = {c["rua"]["codigo_municipio"]: c["busca_vetorial"] for c in candidates}
        universe = sum(e["universo"] for e in statistics.values())
        evaluated = sum(e["vetores_avaliados"] for e in statistics.values())
        for candidate in candidates[:10]:
            if candidate["probabilidade"] is not None:
                suggestions.append(
                    {
                        "consulta": r["id"],
                        "familia": r["familia"],
                        "probabilidade": candidate["probabilidade"],
                        "compativel": is_compatible(candidate, r),
                    }
                )
        rows.append(
            {
                "id": r["id"],
                "familia": r["familia"],
                "tipo_erro": r.get("tipo_erro", "manual"),
                "tem_correspondente": bool(accepted_streets),
                "exato": bool(candidates and candidates[0]["exato"]),
                "top1_logradouro": bool(distinct and distinct[0]["rua"]["id"] in accepted_streets),
                "recall10_logradouros": any(c["rua"]["id"] in accepted_streets for c in distinct[:10]),
                "recall_recuperacao": any(c["rua"]["id"] in accepted_streets for c in candidates),
                "top1_localizacao": bool(candidates and is_compatible(candidates[0], r)),
                "acerto_lista_devolvida": any(is_compatible(c, r) for c in candidates[:10]),
                "sugestao_sem_aviso": bool(candidates and not candidates[0]["baixa_confianca"]),
                "probabilidade_top1": candidates[0]["probabilidade"] if candidates else None,
                "duracao_ms": duration,
                "fracao_vetores_avaliados": evaluated / universe if universe else None,
            }
        )
    result = {
        "estrategia": engine.strategy,
        "consultas": len(records),
        "origens": dict(Counter(r["origem"] for r in records)),
        "metricas": summarize_rows(rows),
        "linhas": rows,
        "sugestoes_aproximadas": suggestions,
        "memoria_rss_mb": psutil.Process().memory_info().rss / 1024**2,
        "versoes": engine.versions,
        "fracao_media_vetores_avaliados": float(
            np.mean(
                [
                    row["fracao_vetores_avaliados"]
                    for row in rows
                    if row["fracao_vetores_avaliados"] is not None
                ]
            )
        )
        if any(row["fracao_vetores_avaliados"] is not None for row in rows)
        else None,
    }
    result["por_tipo_erro"] = {
        kind: summarize_rows([row for row in rows if row["tipo_erro"] == kind])
        for kind in sorted({row["tipo_erro"] for row in rows})
    }
    if probs:
        p, y = np.array(probs), np.array(targets)
        bins = np.minimum((p * 10).astype(int), 9)
        result["calibracao"] = {
            "pares": len(p),
            "brier": float(np.mean((p - y) ** 2)),
            "confiabilidade": [
                {
                    "faixa": i,
                    "n": int(sum(bins == i)),
                    "probabilidade_media": float(p[bins == i].mean()),
                    "frequencia_positiva": float(y[bins == i].mean()),
                }
                for i in range(10)
                if any(bins == i)
            ],
        }
    return result


def evaluate(
    artifact_dir: Path, queries: Path, strategy: str, destination: Path, *, final: bool = False
) -> dict:
    if destination.exists():
        raise FileExistsError("Preserve o relatório anterior: escolha outro destino")
    records = read_jsonl(queries)
    requires_freeze = final or any(
        r.get("particao") == "teste" or r.get("origem") == "manual" for r in records
    )
    if requires_freeze:
        freeze_metadata = json.loads((artifact_dir / "freeze.json").read_text(encoding="utf-8"))
        if freeze_metadata["codigo_sha256"] != code_fingerprint():
            raise ValueError("Código alterado após congelamento")
        for name, digest in freeze_metadata["arquivos"].items():
            if sha256(artifact_dir / name) != digest:
                raise ValueError("Artefato alterado após congelamento")
        if strategy != freeze_metadata["estrategia"]:
            raise ValueError("Teste final permitido apenas para a estratégia congelada")
    engine = SearchEngine(artifact_dir, strategy)
    manual = any(r.get("origem") == "manual" for r in records)
    if manual:
        if not all(r.get("origem") == "manual" for r in records):
            raise ValueError("Reporte conjuntos manuais e sintéticos separadamente")
        validate_labels(engine, records, manual=True)
        by_id = {street_record["id"]: street_record for street_record in engine.streets}
        quotas = Counter(
            by_id[r["referencia_para_revisao"]["logradouro_id"]]["codigo_municipio"] for r in records
        )
        if len(records) != 500 or quotas != {
            "3502804": 200,
            "3506508": 150,
            "3509502": 150,
        }:
            raise ValueError("O teste manual final exige as 500 consultas distribuídas em 200/150/150")
    result = measure(engine, records)
    result.update({"consultas_sha256": sha256(queries), "avaliacao_final": requires_freeze})
    write_json(destination, result)
    return {k: v for k, v in result.items() if k not in {"linhas", "por_tipo_erro", "sugestoes_aproximadas"}}
