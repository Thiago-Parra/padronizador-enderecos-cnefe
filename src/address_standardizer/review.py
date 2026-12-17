"""Revisão humana local, sem consultar o modelo ou modificar a amostra."""

import json
import sqlite3
from contextlib import closing

from address_standardizer.datasets import split
from address_standardizer.normalization import normalize
from address_standardizer.schemas import AddressInput


def catalog(db, task, term="", selected=()):
    """Mantém a referência e as escolhas anteriores ao pesquisar outras ruas."""
    code = task["id"].split("-")[1]
    ids = [task["referencia_para_revisao"]["logradouro_id"], *selected]
    args = [code, *ids]
    condition = "r.id IN (" + ",".join("?" for _ in ids) + ")"
    if term.strip():
        condition += " OR instr(r.chave, ?) > 0"
        args.append(normalize(term))
    rows = db.execute(
        f"""SELECT l.id, r.id, r.texto, l.bairro, l.distrito, l.subdistrito,
                   (SELECT group_concat(cep, ', ') FROM ceps WHERE localizacao_id=l.id)
            FROM logradouros r JOIN localizacoes l ON l.logradouro_id=r.id
            WHERE r.codigo_municipio=? AND ({condition})
            ORDER BY r.texto, l.bairro, l.id""",
        args,
    )
    return {
        row[0]: dict(zip(("rua", "Logradouro", "Bairro", "Distrito", "Subdistrito", "CEP"), row[1:]))
        for row in rows
    }


def annotate(db, task, entry, kind, reviewer, notes, locations, confirmed):
    AddressInput(**entry)
    if not reviewer.strip() or not kind.strip() or kind == "a_definir_pelo_revisor":
        raise ValueError("Identifique o revisor e classifique a consulta.")
    if not confirmed:
        raise ValueError("Confirme a conferência no catálogo.")
    code = task["id"].split("-")[1]
    streets = set()
    negative = task["tipo_erro"] == "sem_correspondente"
    if negative:
        if locations or not notes.strip():
            raise ValueError("Deixe os rótulos vazios e descreva a verificação da ausência.")
        if db.execute(
            "SELECT 1 FROM logradouros WHERE codigo_municipio=? AND chave=?",
            (code, normalize(entry["logradouro"])),
        ).fetchone():
            raise ValueError("O logradouro existe no catálogo desse município.")
    else:
        for location in locations:
            match = db.execute(
                """SELECT r.id, r.texto FROM localizacoes l JOIN logradouros r ON r.id=l.logradouro_id
                   WHERE l.id=? AND r.codigo_municipio=?""",
                (location, code),
            ).fetchone()
            if not match or split(match[1]) != "teste":
                raise ValueError("Localização fora do município ou da partição de teste.")
            streets.add(match[0])
        if task["referencia_para_revisao"]["logradouro_id"] not in streets:
            raise ValueError("Selecione pelo menos uma localização da referência sorteada.")
        if kind == "sem_correspondente":
            raise ValueError("Esta tarefa exige um correspondente.")
    return {
        **task,
        "entrada": entry,
        "tipo_erro": "sem_correspondente" if negative else kind.strip(),
        "revisado": True,
        "anotador": reviewer.strip(),
        "observacoes": notes.strip(),
        "logradouros_aceitaveis": sorted(streets),
        "localizacoes_aceitaveis": sorted(set(locations)),
    }


def reviews(path, record=None):
    """Uma transação por salvamento. O JSONL de origem permanece intacto."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        if record:
            db.execute(
                "INSERT OR REPLACE INTO reviews VALUES (?, ?)",
                (record["id"], json.dumps(record, ensure_ascii=False)),
            )
        return {key: json.loads(value) for key, value in db.execute("SELECT id, payload FROM reviews")}
