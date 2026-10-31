"""Atributos explicáveis do par entrada–candidato; número nunca participa."""

from __future__ import annotations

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
]


def extract_features(
    input_data: dict,
    street_record: dict,
    location: dict,
    municipality: dict,
    hypotheses: list[dict],
    tfidf: float,
    embedding: float,
) -> list[float]:
    text, reference = normalize(input_data["logradouro"]), street_record["chave"]
    neighborhood = normalize(input_data.get("bairro"))
    reference_neighborhood = normalize(location["bairro"])
    postcode = input_data.get("cep")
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
