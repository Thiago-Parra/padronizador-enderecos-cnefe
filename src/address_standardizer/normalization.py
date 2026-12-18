"""Transformações conservadoras e hipóteses aproximadas, mantidas separadas.

Uma equivalência fonética nunca pode produzir um ``exato_normalizado``.
O número tampouco é convertido para inteiro: zeros e pontuação são informação.
"""

from __future__ import annotations

import json
import re
import unicodedata
from importlib.resources import files

STATE_BY_CODE = dict(
    zip(
        "11 12 13 14 15 16 17 21 22 23 24 25 26 27 28 29 31 32 33 35 41 42 43 50 51 52 53".split(),
        "RO AC AM RR PA AP TO MA PI CE RN PB PE AL SE BA MG ES RJ SP PR SC RS MS MT GO DF".split(),
    )
)
UFS = frozenset(STATE_BY_CODE.values())


def normalize_spaces(text: str) -> str:
    return " ".join(text.split())


def format_number(text: str | None) -> str | None:
    """Remove o prefixo de zeros e espaços do número ou complemento."""
    return normalize_spaces(text or "").lstrip("0 ").upper() or None


def normalize(text: str | None) -> str:
    """Chave de igualdade: só espaços, caixa e marcas diacríticas."""
    text = unicodedata.normalize("NFD", normalize_spaces(text or "").upper())
    return "".join(letter for letter in text if unicodedata.category(letter) != "Mn")


def compare_field(input_data: str | None, reference: str, *, approximate: bool = False) -> str:
    if input_data is None or not input_data.strip():
        return "nao_informado"
    if input_data == reference:
        return "exato_literal"
    if normalize(input_data) == normalize(reference):
        return "exato_normalizado"
    return "aproximado" if approximate else "divergente"


def load_abbreviations() -> dict[str, list[str]]:
    resource = files("address_standardizer").joinpath("config/abbreviations.json")
    return json.loads(resource.read_text(encoding="utf-8"))["mapa"]


ABBREVIATIONS = load_abbreviations()


def street_hypotheses(text: str, street_types: set[str], titles: set[str]) -> list[dict[str, str]]:
    """Expande somente o prefixo usando domínios observados, com alternativas.

    Não removemos palavras do nome. A hipótese sem decomposição está sempre
    presente: 'SAO' pode ser título ou parte do nome, e não deve ser decidido cedo.
    """
    text = normalize(text)
    variants = [text]
    # Limite explícito evita explosão combinatória em entradas malformadas.
    for position in range(min(3, len(text.split()))):
        for variant in list(variants):
            parts = variant.split()
            if position >= len(parts):
                continue
            for expansion in ABBREVIATIONS.get(parts[position], []):
                if expansion not in street_types | titles:
                    continue
                new = " ".join(parts[:position] + [expansion] + parts[position + 1 :])
                if new not in variants:
                    variants.append(new)
        variants = variants[:16]
    result = []
    for variant in variants:
        result.append({"texto": variant, "tipo": "", "titulo": "", "nome": variant})
        for kind in [""] + sorted(street_types, key=lambda x: (-len(x), x)):
            if kind and not variant.startswith(kind + " "):
                continue
            remaining = variant[len(kind) :].strip() if kind else variant
            for title in [""] + sorted(titles, key=lambda x: (-len(x), x)):
                if title and not remaining.startswith(title + " "):
                    continue
                name = remaining[len(title) :].strip() if title else remaining
                if name:
                    result.append({"texto": variant, "tipo": kind, "titulo": title, "nome": name})
    return [dict(items) for items in dict.fromkeys(tuple(x.items()) for x in result)]


def phonetic_key(text: str) -> str:
    """Sinal auxiliar grosseiro. Nunca substitui a chave de identidade."""
    text = normalize(text)
    for source, destination in [("CH", "X"), ("SS", "S"), ("PH", "F"), ("LH", "L"), ("NH", "N")]:
        text = text.replace(source, destination)
    text = re.sub(r"[CZ]", "S", text)
    text = text.translate(str.maketrans({"Y": "I", "W": "V", "K": "C", "J": "G"}))
    return re.sub(r"(.)\1+", r"\1", text)
