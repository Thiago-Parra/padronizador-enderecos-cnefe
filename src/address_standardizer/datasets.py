"""Consultas sintéticas e roteiro independente para anotação humana.

Os arquivos manuais são tarefas PENDENTES: jamais contam como rótulos revisados.
O particionamento por família antecede qualquer corrupção e ignora município,
evitando que o mesmo nome em cidades diferentes vaze entre treino e teste.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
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

PLACE_SHORT_FORMS = {
    "SAO": ("S.",),
    "SANTO": ("STO", "STO."),
    "SANTA": ("STA", "STA."),
    "NOSSA SENHORA": ("N. SRA.", "NSA SRA"),
    "PRESIDENTE": ("PRES.",),
    "GOVERNADOR": ("GOV.",),
    "DOUTOR": ("DR.",),
    "GENERAL": ("GEN.",),
    "CORONEL": ("CEL.",),
    "SENADOR": ("SEN.",),
    "PROFESSOR": ("PROF.",),
    "DOM": ("D.",),
    "MONTE": ("MT.",),
    "ENGENHEIRO": ("ENG.",),
}
NEIGHBORHOOD_SHORT_FORMS = {
    **PLACE_SHORT_FORMS,
    "JARDIM": ("JD", "JD."),
    "VILA": ("VL", "VL."),
    "PARQUE": ("PQ", "PQ."),
    "CONJUNTO": ("CJ.", "CONJ."),
    "HABITACIONAL": ("HAB.",),
    "RESIDENCIAL": ("RES.",),
    "BAIRRO": ("B.",),
    "LOTEAMENTO": ("LOT.",),
    "NUCLEO": ("N.",),
    "SETOR": ("ST.",),
}
CITY_ALIASES = {
    "BELO HORIZONTE": "BH",
    "RIO DE JANEIRO": "RIO",
    "SAO PAULO": "SP",
    "PORTO ALEGRE": "POA",
    "CAMPO GRANDE": "CG",
    "FLORIANOPOLIS": "FLORIPA",
}
CONNECTORS = {"DA", "DE", "DO", "DAS", "DOS", "E"}
TEXT_ERRORS = (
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
)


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


def place_variation(text: str | None, field: str, rng: random.Random) -> tuple[str | None, str]:
    """Sorteia uma alteração aplicável e identifica a operação efetivamente realizada."""
    if not text or not text.strip():
        return None, "nao_informado"
    if rng.random() >= 0.30:
        return text, "exato"
    base = normalize(text)
    words = base.split()
    forms = PLACE_SHORT_FORMS if field == "municipio" else NEIGHBORHOOD_SHORT_FORMS
    abbreviations = []
    for phrase, variants in forms.items():
        pattern = rf"\b{phrase}\b"
        if re.search(pattern, base):
            abbreviations.extend(re.sub(pattern, short, base, count=1) for short in variants)
    if field == "municipio" and base in CITY_ALIASES:
        abbreviations.append(CITY_ALIASES[base])
    # Permite suprimir preposições, qualificadores finais e prefixos como JARDIM.
    omissions = []
    for i, word in enumerate(words):
        if word in CONNECTORS and i:
            omissions.append(words[:i])
        remaining = words[:i] + words[i + 1 :]
        if remaining and (word in CONNECTORS or i == len(words) - 1 or word in forms):
            omissions.append(remaining)
    shortened = [
        " ".join(parts)
        for parts in omissions
        if parts[-1] not in CONNECTORS and any(w not in CONNECTORS and w not in forms for w in parts)
    ]
    kinds = list(TEXT_ERRORS[:-1])
    rng.shuffle(kinds)
    for kind in kinds:
        if kind == "abreviacao":
            if not abbreviations:
                continue
            value = rng.choice(abbreviations)
        elif kind == "omissao":
            if not shortened:
                continue
            value = rng.choice(shortened)
        elif kind == "combinado":
            first = rng.choice(abbreviations) if abbreviations else corrupt(base, "duplicacao", rng)
            value = corrupt(first, "teclado", rng)
        elif kind == "fonetica":
            pairs = [(a, b) for pair in PHONETIC_PAIRS for a, b in (pair, pair[::-1]) if a in base]
            if not pairs:
                continue
            a, b = rng.choice(pairs)
            value = base.replace(a, b, 1)
        else:
            value = corrupt(base, kind, rng)
        if value.strip() and value != text and (kind == "normalizacao" or normalize(value) != base):
            if len(value) <= (150 if field == "municipio" else 200):
                return value, kind
    return text, "exato"


def postcode_variation(postcode: str | None, rng: random.Random) -> tuple[str | None, str]:
    """Gera ruído aceito pela API, preservando o CEP como texto de oito dígitos."""
    if not postcode:
        return None, "nao_informado"
    digits = postcode.replace("-", "")
    if rng.random() >= 0.30:
        return postcode, "exato"
    swaps = [i for i in range(7) if digits[i] != digits[i + 1]]
    kinds = ["substituicao", "multiplos_digitos", "sufixo_geral", "formatacao"]
    if swaps:
        kinds.append("transposicao")
    kind = rng.choice(kinds)
    if kind == "formatacao":
        return (digits if "-" in postcode else digits[:5] + "-" + digits[5:]), kind
    if kind == "transposicao":
        i = rng.choice(swaps)
        return digits[:i] + digits[i + 1] + digits[i] + digits[i + 2 :], kind
    if kind == "sufixo_geral" and digits[-3:] != "000":
        return digits[:5] + "000", kind
    positions = rng.sample(range(8), 2 if kind == "multiplos_digitos" else 1)
    for i in positions:
        digits = digits[:i] + rng.choice("0123456789".replace(digits[i], "")) + digits[i + 1 :]
    return digits, "multiplos_digitos" if len(positions) == 2 else "substituicao"


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(row) for row in file if row.strip()]


def write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file:
        for record in records:
            file.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")


def generate_samples(
    artifact_dir: Path,
    destination: Path,
    *,
    max_families: int = 3000,
    variations: int = 4,
    municipal_quotas: dict[str, int] | None = None,
    seed: int = 42,
) -> dict:
    if any((destination / PARTITION_FILES[p]).exists() for p in PARTITIONS):
        raise FileExistsError("Amostras existentes: use outra versão para preservar os rótulos")
    rng = random.Random(seed)
    catalog_df = pd.read_parquet(artifact_dir / "catalog.parquet")
    if municipal_quotas is not None:
        # Uma consulta por sorteio. A cota inclui os exemplos sem correspondente.
        chosen = []
        for code, group in catalog_df.groupby("codigo_municipio", sort=True):
            chosen.extend(rng.sample(sorted(group.id), municipal_quotas[code]))
        chosen = set(chosen)
        selected = catalog_df[catalog_df.id.isin(chosen)]
        identities = selected[["codigo_municipio", "chave"]].drop_duplicates()
        catalog_df = catalog_df.merge(identities, on=["codigo_municipio", "chave"], how="inner")
        variations = 1
    catalog = catalog_df.to_dict("records")
    locations_df = pd.read_parquet(artifact_dir / "locations.parquet")
    if municipal_quotas is not None:
        locations_df = locations_df[locations_df.logradouro_id.isin(catalog_df.id)]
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
    invalid_postcodes = []
    by_identity = defaultdict(list)
    for street_record in catalog:
        by_identity[(street_record["codigo_municipio"], street_record["chave"])].append(street_record["id"])
    for number, street_record in enumerate(catalog):
        if municipal_quotas is not None:
            if street_record["id"] not in chosen:
                continue
        elif street_record["chave"] not in selected_families:
            continue
        municipality_code = municipalities[street_record["codigo_municipio"]]
        p = split(street_record["texto"])
        negative_only = municipal_quotas is not None and rng.random() < 0.03
        for variation in range(0 if negative_only else variations):
            kind = TEXT_ERRORS[(number + variation) % len(TEXT_ERRORS)]
            location = rng.choice(locations[street_record["id"]])
            neighborhood = location["bairro"] if rng.random() < 0.4 else None
            postcodes = json.loads(location["ceps_json"])
            postcode = rng.choice(postcodes) if postcodes and rng.random() < 0.3 else None
            street = corrupt(street_record["texto"], kind, rng)
            if not street.strip() or len(street) > 300:
                street, kind = street_record["texto"], "exato"
            municipality_name, city_kind = place_variation(municipality_code["nome"], "municipio", rng)
            noisy_neighborhood, neighborhood_kind = place_variation(neighborhood, "bairro", rng)
            noisy_postcode, postcode_kind = postcode_variation(postcode, rng)
            # A localização pretendida é rotulada pelos valores anteriores ao erro.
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
                "codigo_municipio_origem": street_record["codigo_municipio"],
                "tipo_erro": kind,
                "variacoes": {
                    "logradouro": kind,
                    "municipio": city_kind,
                    "bairro": neighborhood_kind,
                    "cep": postcode_kind,
                },
                "revisado": False,
                "entrada": {
                    "uf": municipality_code["uf"],
                    "municipio": municipality_name,
                    "logradouro": street,
                    "bairro": noisy_neighborhood,
                    "cep": noisy_postcode,
                    "numero": None,
                },
                "logradouros_aceitaveis": street_ids,
                "localizacoes_aceitaveis": acceptable,
            }
            by_partition[p].append(record)
            # Casos de contrato verificam se a API ignora o CEP e sinaliza o motivo.
            if postcode and variation == 0:
                digits = postcode.replace("-", "")
                i = rng.randrange(8)
                invalid = {
                    "digito_ausente": digits[:i] + digits[i + 1 :],
                    "digito_duplicado": digits[:i] + digits[i] + digits[i:],
                    "letra": digits[:i] + "X" + digits[i + 1 :],
                    "hifen_deslocado": digits[:4] + "-" + digits[4:],
                }
                error = rng.choice(list(invalid))
                invalid_postcodes.append(
                    {
                        "id": record["id"],
                        "tipo_erro": error,
                        "http_esperado": 200,
                        "aviso_esperado": "cep_invalido_ignorado",
                        "entrada": {**record["entrada"], "cep": invalid[error]},
                    }
                )
        # Negativo sem correspondência: nome fictício explícito, não apenas typo
        # de um positivo. Sua distribuição é uma limitação, descrita no protocolo.
        if negative_only or (municipal_quotas is None and number % 8 == 0):
            by_partition[p].append(
                {
                    "id": f"n-{street_record['id']}",
                    "familia": family(street_record["texto"]),
                    "particao": p,
                    "origem": "sintetica",
                    "codigo_municipio_origem": street_record["codigo_municipio"],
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
    invalid_file = destination / "invalid-postcodes.jsonl"
    write_jsonl(invalid_file, invalid_postcodes)
    manifest = {
        "semente": seed,
        "versao_gerador": 2,
        "ceps_invalidos": {
            "arquivo": invalid_file.name,
            "contagem": len(invalid_postcodes),
            "sha256": sha256(invalid_file),
        },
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
