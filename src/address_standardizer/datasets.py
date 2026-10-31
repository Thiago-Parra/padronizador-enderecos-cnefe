"""Consultas sintéticas e roteiro independente para anotação humana.

Os arquivos manuais são tarefas PENDENTES: jamais contam como rótulos revisados.
O particionamento por família antecede qualquer corrupção e ignora município,
evitando que o mesmo nome em cidades diferentes vaze entre treino e teste.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

from address_standardizer.artifacts import sha256, write_json
from address_standardizer.normalization import ABBREVIATIONS, normalize

PARTITIONS = ("treino", "validacao", "calibracao", "teste")
# Rótulos persistidos permanecem compatíveis; arquivos seguem a convenção técnica.
PARTITION_FILES = dict(
    zip(PARTITIONS, ("train.jsonl", "validation.jsonl", "calibration.jsonl", "test.jsonl"))
)
KEYBOARD_NEIGHBORS = {
    "A": "QSZ",
    "S": "AWDZ",
    "D": "SERFC",
    "E": "WRSD",
    "R": "ETDF",
    "T": "RYFG",
    "Y": "TUHG",
    "U": "YIJH",
    "I": "UOKJ",
    "O": "IPLK",
    "P": "OL",
    "F": "DRGCV",
    "G": "FTHVB",
    "H": "GYJBN",
    "J": "HUKNM",
    "K": "JILM",
    "L": "KOP",
    "Z": "ASX",
    "X": "ZSDC",
    "C": "XDFV",
    "V": "CFGB",
    "B": "VGHN",
    "N": "BHJM",
    "M": "NJK",
}
PHONETIC_PAIRS = [
    ("CH", "X"),
    ("SS", "S"),
    ("C", "K"),
    ("S", "Z"),
    ("Ç", "S"),
    ("U", "L"),
    ("I", "Y"),
    ("G", "J"),
    ("W", "V"),
    ("Z", "X"),
    ("N", "M"),
]


def family(text: str) -> str:
    return hashlib.sha256(normalize(text).encode()).hexdigest()


def split(text: str) -> str:
    number = int(family(text)[:8], 16) % 100
    return (
        "treino" if number < 60 else "validacao" if number < 75 else "calibracao" if number < 85 else "teste"
    )


def corrupt(text: str, kind: str, rng: random.Random) -> str:
    characters = [i for i, c in enumerate(text) if c.isalpha()]
    if not characters:
        return text
    i = rng.choice(characters)
    if kind == "exato":
        return text
    if kind == "normalizacao":
        return "  " + normalize(text).lower().replace(" ", "  ") + " "
    if kind == "abreviacao":
        for short, expansions in ABBREVIATIONS.items():
            for long in expansions:
                if long in text.split():
                    return text.replace(long, short, 1)
        return text[:i] + text[i + 1 :]
    if kind == "omissao":
        words = text.split()
        if len(words) > 2:
            del words[rng.randrange(len(words))]
            return " ".join(words)
        return text[:i] + text[i + 1 :]
    if kind == "insercao":
        return text[:i] + rng.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ") + text[i:]
    if kind == "exclusao":
        return text[:i] + text[i + 1 :]
    if kind == "duplicacao":
        return text[:i] + text[i] + text[i:]
    if kind == "transposicao":
        i = min(i, len(text) - 2)
        return text[:i] + text[i + 1] + text[i] + text[i + 2 :]
    if kind == "teclado":
        return text[:i] + rng.choice(KEYBOARD_NEIGHBORS.get(text[i], "AEIOU")) + text[i + 1 :]
    if kind == "fonetica":
        replacements = [(a, b) for a, b in PHONETIC_PAIRS if a in text]
        if replacements:
            a, b = rng.choice(replacements)
            return text.replace(a, b, 1)
        return corrupt(text, "teclado", rng)
    if kind == "combinado":
        return corrupt(corrupt(text, "abreviacao", rng), "transposicao", rng)
    raise ValueError(f"Erro sintético desconhecido: {kind}")


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(row) for row in file if row.strip()]


def write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        for record in records:
            file.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")


def generate_samples(
    artifact_dir: Path, destination: Path, *, max_families: int = 3000, variations: int = 4
) -> dict:
    if any((destination / PARTITION_FILES[p]).exists() for p in PARTITIONS):
        raise FileExistsError("Amostras existentes: use outra versão para preservar os rótulos")
    rng = random.Random(42)
    catalog = pd.read_parquet(artifact_dir / "catalog.parquet").to_dict("records")
    locations_df = pd.read_parquet(artifact_dir / "locations.parquet")
    locations = defaultdict(list)
    for location in locations_df.to_dict("records"):
        locations[location["logradouro_id"]].append(location)
    municipalities = {
        m["codigo"]: m for m in pd.read_parquet(artifact_dir / "municipalities.parquet").to_dict("records")
    }
    families = sorted({r["chave"] for r in catalog})
    rng.shuffle(families)
    selected_families = set(families[:max_families])
    by_partition: dict[str, list[dict]] = {p: [] for p in PARTITIONS}
    by_identity = defaultdict(list)
    for street_record in catalog:
        by_identity[(street_record["codigo_municipio"], street_record["chave"])].append(street_record["id"])
    errors = [
        "abreviacao",
        "omissao",
        "insercao",
        "exclusao",
        "duplicacao",
        "transposicao",
        "teclado",
        "fonetica",
        "combinado",
        "normalizacao",
        "exato",
    ]
    for number, street_record in enumerate(catalog):
        if street_record["chave"] not in selected_families:
            continue
        municipality_code = municipalities[street_record["codigo_municipio"]]
        p = split(street_record["texto"])
        for variation in range(variations):
            kind = errors[(number + variation) % len(errors)]
            location = rng.choice(locations[street_record["id"]])
            neighborhood = location["bairro"] if rng.random() < 0.4 else None
            postcodes = json.loads(location["ceps_json"])
            postcode = rng.choice(postcodes) if postcodes and rng.random() < 0.3 else None
            street = corrupt(street_record["texto"], kind, rng)
            municipality_name = (
                corrupt(normalize(municipality_code["nome"]), "teclado", rng)
                if rng.random() < 0.15
                else municipality_code["nome"]
            )
            street_ids = by_identity[(street_record["codigo_municipio"], street_record["chave"])]
            acceptable = [
                row["id"]
                for street_id in street_ids
                for row in locations[street_id]
                if (not neighborhood or normalize(row["bairro"]) == normalize(neighborhood))
                and (not postcode or postcode in json.loads(row["ceps_json"]))
            ]
            record = {
                "id": f"s-{street_record['id']}-{variation}",
                "familia": family(street_record["texto"]),
                "particao": p,
                "origem": "sintetica",
                "tipo_erro": kind,
                "revisado": False,
                "entrada": {
                    "uf": municipality_code["uf"],
                    "municipio": municipality_name,
                    "logradouro": street,
                    "bairro": neighborhood,
                    "cep": postcode,
                    "numero": None,
                },
                "logradouros_aceitaveis": street_ids,
                "localizacoes_aceitaveis": acceptable,
            }
            by_partition[p].append(record)
        # Negativo sem correspondência: nome fictício explícito, não apenas typo
        # de um positivo. Sua distribuição é uma limitação, descrita no protocolo.
        if number % 8 == 0:
            by_partition[p].append(
                {
                    "id": f"n-{street_record['id']}",
                    "familia": family(street_record["texto"]),
                    "particao": p,
                    "origem": "sintetica",
                    "tipo_erro": "sem_correspondente",
                    "revisado": False,
                    "entrada": {
                        "uf": municipality_code["uf"],
                        "municipio": municipality_code["nome"],
                        "logradouro": "VIA FICTICIA " + street_record["id"][:10].upper(),
                    },
                    "logradouros_aceitaveis": [],
                    "localizacoes_aceitaveis": [],
                }
            )
    for p, records in by_partition.items():
        write_jsonl(destination / PARTITION_FILES[p], records)
    manifest = {
        "semente": 42,
        "referencia_sha256": sha256(artifact_dir / "reference.sqlite"),
        "particionamento": "familia de texto completo normalizado; hash 60/15/10/15",
        "contagens": {p: len(v) for p, v in by_partition.items()},
        "arquivos": {PARTITION_FILES[p]: sha256(destination / PARTITION_FILES[p]) for p in PARTITIONS},
    }
    write_json(destination / "manifest.json", manifest)
    return manifest


def prepare_manual_review(artifact_dir: Path, destination: Path) -> dict:
    """Sorteia referências reservadas ao teste; o humano redige a consulta."""
    if destination.exists():
        raise FileExistsError("Nunca sobrescrever anotações humanas")
    catalog = pd.read_parquet(artifact_dir / "catalog.parquet")
    municipalities = {
        m["codigo"]: m for m in pd.read_parquet(artifact_dir / "municipalities.parquet").to_dict("records")
    }
    locations = pd.read_parquet(artifact_dir / "locations.parquet").fillna("")
    records = []
    for municipality, count in {"3502804": 200, "3506508": 150, "3509502": 150}.items():
        options = catalog[
            (catalog.codigo_municipio == municipality) & catalog.texto.map(lambda t: split(t) == "teste")
        ]
        if len(options) < count:
            raise ValueError(f"Poucas referências independentes para revisão em {municipality}")
        for i, street_record in enumerate(options.sample(n=count, random_state=42).to_dict("records")):
            records.append(
                {
                    "id": f"m-{municipality}-{i:03d}",
                    "origem": "manual",
                    "particao": "teste",
                    "familia": family(street_record["texto"]),
                    "revisado": False,
                    "tipo_erro": "sem_correspondente" if i % 10 == 0 else "a_definir_pelo_revisor",
                    "entrada": {
                        "uf": municipalities[municipality]["uf"],
                        "municipio": municipalities[municipality]["nome"],
                        "logradouro": "",
                        "bairro": None,
                        "cep": None,
                        "numero": None,
                    },
                    "referencia_para_revisao": {
                        "logradouro": street_record["texto"],
                        "logradouro_id": street_record["id"],
                        "localizacoes": locations[locations.logradouro_id == street_record["id"]].to_dict(
                            "records"
                        ),
                    },
                    "logradouros_aceitaveis": [],
                    "localizacoes_aceitaveis": [],
                    "anotador": "",
                    "observacoes": "",
                }
            )
    write_jsonl(destination, records)
    return {
        "tarefas_pendentes": len(records),
        "por_municipio": dict(Counter(r["entrada"]["municipio"] for r in records)),
    }
