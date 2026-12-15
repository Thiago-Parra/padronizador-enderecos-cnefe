"""Logradouros em ordem de recuperação, com acesso direto por posição municipal."""

import json
import sqlite3
from pathlib import Path

import numpy as np

COLUMNS = ("id", "codigo_municipio", "tipo", "titulo", "nome", "texto", "chave")
MAGIC = b"CNEFE-D1"


def write_records(path: Path, db: sqlite3.Connection, code: str, ids: np.ndarray):
    # O índice do SQLite ordena pela chave. A ordem do catálogo define as posições.
    records = {
        row[0]: row
        for row in db.execute(
            "SELECT id,codigo_municipio,tipo,titulo,nome,texto,chave FROM logradouros WHERE codigo_municipio=?",
            (code,),
        )
    }
    offsets = [0]
    payload = bytearray()
    for identifier in ids:
        row = records.pop(identifier.decode("ascii"))
        payload.extend(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf8"))
        offsets.append(len(payload))
    if records or len(payload) >= 2**32:
        raise ValueError(f"Catálogo incompatível em {code}")
    with path.open("wb") as out:
        out.write(MAGIC)
        out.write(np.asarray(offsets, dtype="<u4").tobytes())
        out.write(payload)


def read_records(path: Path, code: str, ids: np.ndarray, selected) -> list[dict]:
    # Uma leitura sequencial por município. Decodifica somente os finalistas.
    raw = path.read_bytes()
    start = len(MAGIC) + 4 * (len(ids) + 1)
    if not raw.startswith(MAGIC) or len(raw) < start:
        raise ValueError("Cabeçalho de logradouros inválido")
    offsets = np.frombuffer(raw, dtype="<u4", count=len(ids) + 1, offset=len(MAGIC))
    if offsets[0] or start + int(offsets[-1]) != len(raw):
        raise ValueError("Tamanho de logradouros incompatível")
    results = []
    for i in selected:
        begin, end = offsets[i : i + 2]
        row = json.loads(raw[start + int(begin) : start + int(end)])
        if row[0] != ids[i].decode("ascii") or row[1] != code:
            raise ValueError("Logradouro incompatível com o catálogo municipal")
        results.append(dict(zip(COLUMNS, row, strict=True)))
    return results
