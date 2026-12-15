"""Atributos explicáveis do par entrada–candidato; número nunca participa."""

from __future__ import annotations

import re
from functools import lru_cache
from os.path import commonprefix

import numpy as np
from rapidfuzz import fuzz
from rapidfuzz.distance import DamerauLevenshtein, JaroWinkler

from address_standardizer.normalization import normalize, phonetic_key

FEATURE_NAMES = [
    "municipio_edicao",
    "logradouro_edicao",
    "logradouro_jaro",
    "tokens",
    "tfidf",
    "embedding",
    "fonetica",
    "expansao_exata",
    "nome_edicao",
    "bairro_informado",
    "bairro_edicao",
    "bairro_exato",
    "cep_informado",
    "cep_exato",
    "tipo_compativel",
    "titulo_compativel",
    "cep_prefixo_comum",
    "logradouro_rank_tfidf_inverso",
    "logradouro_margem_tfidf",
    "logradouro_rank_embedding_inverso",
    "logradouro_margem_embedding",
    "municipio_tfidf",
    "municipio_embedding",
    "municipio_rank_tfidf_inverso",
    "municipio_margem_tfidf",
    "municipio_rank_embedding_inverso",
    "municipio_margem_embedding",
    "municipio_exato",
    "logradouro_exato",
    "localizacoes_total",
    "localizacoes_bairro",
    "localizacoes_cep",
    "localizacoes_bairro_cep",
    "numeros_presentes",
    "numeros_coincidentes",
]


def rank_signals(scores, order, selected, identities=None):
    """Posição na lista original e diferença para o melhor outro item avaliado."""
    if not len(order):
        return {}
    ranks = {i: 1 / rank for rank, i in enumerate(order, 1)}
    best = order[0]
    # A lista pode estar truncada. Para o primeiro, também precisamos do segundo
    # score do universo (incluindo empates), mesmo se só um candidato for pedido.
    # Diferentes decomposições de um mesmo nome normalizado são uma rua para a margem.
    same = identities == identities[best] if identities is not None else np.arange(len(scores)) == best
    others = scores[~same]
    second = others.max() if len(others) else None
    return {
        i: (
            ranks.get(i, 0.0),
            float(scores[i] - (second if same[i] else scores[best])) if second is not None else 0.0,
        )
        for i in selected
    }


def location_counts(locations, fields):
    neighborhood = normalize(fields.get("bairro"))
    postcode = fields.get("cep")
    by_name = by_code = by_both = 0
    for location in locations:
        name_ok = bool(neighborhood) and normalize(location["bairro"]) == neighborhood
        code_ok = bool(postcode) and postcode in location["ceps"]
        by_name += name_ok
        by_code += code_ok
        by_both += name_ok and code_ok
    return len(locations), by_name, by_code, by_both


_SMALL = dict(
    zip(
        "ZERO UM DOIS TRES QUATRO CINCO SEIS SETE OITO NOVE DEZ ONZE DOZE TREZE CATORZE QUINZE DEZESSEIS DEZESSETE DEZOITO DEZENOVE".split(),
        range(20),
    )
)
_SMALL.update(UMA=1, DUAS=2, QUATORZE=14)
_TENS = dict(
    zip("VINTE TRINTA QUARENTA CINQUENTA SESSENTA SETENTA OITENTA NOVENTA".split(), range(20, 100, 10))
)


@lru_cache(maxsize=16384)
def street_numbers(text):
    """Compara sequências numéricas, inclusive cardinais por extenso de 0 a 99."""
    words = re.findall(r"[A-Z]+|[0-9]+", normalize(text))
    numbers = []
    i = 0
    while i < len(words):
        word = words[i]
        if word.isdigit():
            numbers.append(int(word))
        elif word in _SMALL:
            numbers.append(_SMALL[word])
        elif word in _TENS:
            value = _TENS[word]
            if i + 2 < len(words) and words[i + 1] == "E" and 0 < _SMALL.get(words[i + 2], 0) < 10:
                value += _SMALL[words[i + 2]]
                i += 2
            numbers.append(value)
        i += 1
    return tuple(numbers)


def longest_postcode_prefix(postcode: str | None, reference_postcodes: list[str]) -> int:
    if not postcode:
        return 0
    digits = postcode.strip().replace("-", "")
    return max(
        (len(commonprefix((digits, other.strip().replace("-", "")))) for other in reference_postcodes),
        default=0,
    )


def extract_features(
    input_data: dict,
    street_record: dict,
    location: dict,
    municipality: dict,
    hypotheses: list[dict],
    tfidf: float,
    embedding: float,
    street_signals=(0.0, 0.0, 0.0, 0.0),
    counts=(0, 0, 0, 0),
) -> list[float]:
    text, reference = normalize(input_data["logradouro"]), street_record["chave"]
    neighborhood = normalize(input_data.get("bairro"))
    reference_neighborhood = normalize(location["bairro"])
    postcode = input_data.get("cep")
    numbers, reference_numbers = street_numbers(text), street_numbers(reference)
    return [
        DamerauLevenshtein.normalized_similarity(normalize(input_data["municipio"]), municipality["chave"]),
        DamerauLevenshtein.normalized_similarity(text, reference),
        JaroWinkler.normalized_similarity(text, reference),
        fuzz.token_set_ratio(text, reference) / 100,
        tfidf,
        embedding,
        DamerauLevenshtein.normalized_similarity(phonetic_key(text), phonetic_key(reference)),
        float(any(h["texto"] == reference for h in hypotheses)),
        max(
            DamerauLevenshtein.normalized_similarity(h["nome"], normalize(street_record["nome"]))
            for h in hypotheses
        ),
        float(bool(neighborhood)),
        DamerauLevenshtein.normalized_similarity(neighborhood, reference_neighborhood)
        if neighborhood
        else 0.0,
        float(bool(neighborhood) and neighborhood == reference_neighborhood),
        float(bool(postcode)),
        float(bool(postcode) and postcode in location["ceps"]),
        float(any(h["tipo"] and h["tipo"] == normalize(street_record["tipo"]) for h in hypotheses)),
        float(any(h["titulo"] and h["titulo"] == normalize(street_record["titulo"]) for h in hypotheses)),
        longest_postcode_prefix(postcode, location["ceps"]),
        *street_signals,
        *municipality.get("retrieval_features", (0.0,) * 6),
        float(municipality["chave"] == normalize(input_data["municipio"])),
        float(text == reference),
        *counts,
        float(bool(numbers or reference_numbers)),
        float(bool(numbers) and numbers == reference_numbers),
    ]


def initial_score(features: list[float]) -> float:
    """Ordenação exploratória, explicitamente NÃO probabilística."""
    main = max(features[1], features[4], features[7])
    return float(
        0.2 * features[0]
        + 0.55 * main
        + 0.1 * features[2]
        + 0.05 * max(0, features[5])
        + 0.05 * features[10]
        + 0.05 * features[13]
    )
