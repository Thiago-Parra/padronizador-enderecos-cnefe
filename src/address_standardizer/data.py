"""Preparação auditável do CNEFE: leitura em blocos, sem extrair ZIPs inteiros."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import zipfile
from collections import Counter
from pathlib import Path

import pandas as pd

from address_standardizer.artifacts import sha256, write_json, write_manifest
from address_standardizer.normalization import STATE_BY_CODE, normalize

LOG = logging.getLogger(__name__)
COLUMNS = [
    "COD_UF",
    "COD_MUNICIPIO",
    "COD_DISTRITO",
    "COD_SUBDISTRITO",
    "CEP",
    "DSC_LOCALIDADE",
    "NOM_TIPO_SEGLOGR",
    "NOM_TITULO_SEGLOGR",
    "NOM_SEGLOGR",
]
GROUP_COLUMNS = [c for c in COLUMNS if c not in {"COD_UF", "CEP"}]

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE municipios (
 codigo TEXT PRIMARY KEY, uf TEXT NOT NULL, nome TEXT NOT NULL, chave TEXT NOT NULL,
 coberto INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX municipio_uf_chave ON municipios(uf,chave);
CREATE TABLE logradouros (
 id TEXT PRIMARY KEY, codigo_municipio TEXT NOT NULL REFERENCES municipios(codigo),
 tipo TEXT NOT NULL, titulo TEXT NOT NULL, nome TEXT NOT NULL, texto TEXT NOT NULL, chave TEXT NOT NULL
);
CREATE INDEX logradouro_municipio_chave ON logradouros(codigo_municipio,chave);
CREATE TABLE localizacoes (
 id TEXT PRIMARY KEY, logradouro_id TEXT NOT NULL REFERENCES logradouros(id),
 codigo_distrito TEXT NOT NULL, codigo_subdistrito TEXT NOT NULL,
 distrito TEXT, subdistrito TEXT, bairro TEXT NOT NULL
);
CREATE INDEX localizacao_logradouro ON localizacoes(logradouro_id);
CREATE TABLE ceps (
 localizacao_id TEXT NOT NULL REFERENCES localizacoes(id), cep TEXT NOT NULL,
 PRIMARY KEY(localizacao_id,cep)
);
"""


def identifier(*parts: str) -> str:
    """ID técnico estável; não confundir com código oficial do CNEFE."""
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:24]


def _normalize_code(value: object, width: int) -> str:
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text.zfill(width) if text.isdigit() else ""


def _read_dtb(file: Path) -> pd.DataFrame:
    preview = pd.read_excel(file, header=None, nrows=25, dtype=str, engine="xlrd").fillna("")
    for position, row in preview.iterrows():
        if any(normalize(str(x)).replace("_", " ") == "CODIGO MUNICIPIO COMPLETO" for x in row):
            table = pd.read_excel(file, header=int(position), dtype=str, engine="xlrd").fillna("")
            table.columns = [normalize(str(c)).replace("_", " ") for c in table.columns]
            return table
    raise ValueError(f"Cabeçalho DTB não reconhecido: {file.name}")


def load_dtb(artifact_dir: Path) -> tuple[list[dict], dict[str, str], dict[str, str]]:
    """Usa códigos completos, nunca códigos locais de distrito isoladamente."""
    municipality_table = _read_dtb(artifact_dir / "RELATORIO_DTB_BRASIL_MUNICIPIO.xls")
    municipalities = []
    for row in municipality_table.to_dict("records"):
        code = _normalize_code(row["CODIGO MUNICIPIO COMPLETO"], 7)
        if not code:
            continue
        municipalities.append(
            {
                "codigo": code,
                "nome": row["NOME MUNICIPIO"],
                "uf": STATE_BY_CODE[code[:2]],
                "chave": normalize(row["NOME MUNICIPIO"]),
            }
        )
    outputs = []
    for level, width in [("DISTRITO", 9), ("SUBDISTRITO", 11)]:
        table = _read_dtb(artifact_dir / f"RELATORIO_DTB_BRASIL_{level}.xls")
        # Os arquivos oficiais usam 'Código de Distrito Completo' e análogo.
        column = next((c for c in table.columns if level in c and "COMPLETO" in c), None)
        if column is None:
            raise ValueError(f"Código completo de {level} não encontrado")
        outputs.append(
            {
                _normalize_code(row[column], width): row[f"NOME {level}"]
                for row in table.to_dict("records")
                if _normalize_code(row[column], width)
            }
        )
    return municipalities, outputs[0], outputs[1]


def prepare_reference(
    root: Path, destination: Path, pilot_municipalities: list[str], *, chunk_size: int = 150_000
) -> dict:
    """Cria uma versão nova. Recusa sobrescrever uma referência existente."""
    if (destination / "reference.sqlite").exists():
        raise FileExistsError("Destino já preparado. Use uma nova pasta de versão.")
    municipalities, districts, subdistricts = load_dtb(root / "DTB_2022")
    registered = {m["codigo"] for m in municipalities}
    if not set(pilot_municipalities) <= registered:
        raise ValueError("Município configurado não consta da DTB")
    state_codes = {m[:2] for m in pilot_municipalities}
    files = [root / f"{uf}_{STATE_BY_CODE[uf]}.zip" for uf in sorted(state_codes)]
    for file in files:
        if not file.is_file():
            raise FileNotFoundError(file)
    destination.mkdir(parents=True, exist_ok=True)
    temporary_database = destination / "reference.sqlite.tmp"
    # Um arquivo parcial não pode ser confundido com uma versão pronta.
    if temporary_database.exists():
        raise FileExistsError("Há processamento parcial neste destino. Use outra pasta.")
    connection = sqlite3.connect(temporary_database)
    connection.executescript(SCHEMA)
    connection.executemany("INSERT INTO municipios VALUES (:codigo,:uf,:nome,:chave,0)", municipalities)
    quality: Counter = Counter()
    street_types: set[str] = set()
    titles: set[str] = set()
    try:
        for file in files:
            with zipfile.ZipFile(file) as archive:
                members = [n for n in archive.namelist() if n.lower().endswith(".csv")]
                if not members:
                    raise ValueError(f"CSV ausente em {file.name}")
                for member in members:
                    with archive.open(member) as csv:
                        chunks = pd.read_csv(
                            csv,
                            sep=";",
                            encoding="utf-8-sig",
                            dtype=str,
                            usecols=COLUMNS,
                            na_filter=False,
                            chunksize=chunk_size,
                        )
                        for chunk in chunks:
                            quality["linhas_lidas"] += len(chunk)
                            street_types.update(
                                normalize(x) for x in chunk.NOM_TIPO_SEGLOGR.unique() if x.strip()
                            )
                            titles.update(
                                normalize(x) for x in chunk.NOM_TITULO_SEGLOGR.unique() if x.strip()
                            )
                            filtered = chunk[chunk.COD_MUNICIPIO.isin(pilot_municipalities)].copy()
                            quality["linhas_no_recorte"] += len(filtered)
                            for field in COLUMNS:
                                quality[f"vazios_{field}"] += int((filtered[field].str.strip() == "").sum())
                            consistent = filtered.COD_UF == filtered.COD_MUNICIPIO.str[:2]
                            quality["uf_inconsistente"] += int((~consistent).sum())
                            usable = filtered.NOM_SEGLOGR.str.strip() != ""
                            quality["nome_ausente_descartado"] += int((~usable).sum())
                            filtered = filtered[consistent & usable].drop_duplicates()
                            streets, locations, postcodes = {}, {}, set()
                            for row in filtered.to_dict("records"):
                                municipality_code = row["COD_MUNICIPIO"]
                                kind, title, name = [row[c] for c in COLUMNS[-3:]]
                                street_record = identifier(municipality_code, kind, title, name)
                                text = " ".join(x for x in [kind, title, name] if x)
                                streets[street_record] = (
                                    street_record,
                                    municipality_code,
                                    kind,
                                    title,
                                    name,
                                    text,
                                    normalize(text),
                                )
                                district, sub = row["COD_DISTRITO"], row["COD_SUBDISTRITO"]
                                neighborhood = row["DSC_LOCALIDADE"]
                                location = identifier(street_record, district, sub, neighborhood)
                                district_name = (
                                    districts.get(district)
                                    if district.startswith(municipality_code)
                                    else None
                                )
                                subdistrict_name = subdistricts.get(sub) if sub.startswith(district) else None
                                if district and district_name is None:
                                    quality["distrito_sem_vinculo_em_linhas_distintas_por_bloco"] += 1
                                if sub and subdistrict_name is None and not sub.endswith("00"):
                                    quality["subdistrito_sem_vinculo_em_linhas_distintas_por_bloco"] += 1
                                locations[location] = (
                                    location,
                                    street_record,
                                    district,
                                    sub,
                                    district_name,
                                    subdistrict_name,
                                    neighborhood,
                                )
                                postcode = row["CEP"].strip()
                                if len(postcode) == 8 and postcode.isascii() and postcode.isdigit():
                                    postcodes.add((location, postcode))
                                elif postcode:
                                    quality["cep_invalido_em_linhas_distintas_por_bloco"] += 1
                            with connection:
                                connection.executemany(
                                    "INSERT OR IGNORE INTO logradouros VALUES (?,?,?,?,?,?,?)",
                                    streets.values(),
                                )
                                connection.executemany(
                                    "INSERT OR IGNORE INTO localizacoes VALUES (?,?,?,?,?,?,?)",
                                    locations.values(),
                                )
                                connection.executemany(
                                    "INSERT OR IGNORE INTO ceps VALUES (?,?)", sorted(postcodes)
                                )
                            LOG.info("preparacao", extra={"linhas_lidas": quality["linhas_lidas"]})
        found = {r[0] for r in connection.execute("SELECT DISTINCT codigo_municipio FROM logradouros")}
        if found != set(pilot_municipalities):
            raise ValueError(f"Recorte sem dados: {sorted(set(pilot_municipalities) - found)}")
        with connection:
            connection.executemany("UPDATE municipios SET coberto=1 WHERE codigo=?", [(m,) for m in found])
        catalog = pd.read_sql_query("SELECT * FROM logradouros ORDER BY id", connection)
        locations = pd.read_sql_query("SELECT * FROM localizacoes ORDER BY id", connection)
        postcodes_by_location: dict[str, list[str]] = {}
        for location, postcode in connection.execute(
            "SELECT localizacao_id,cep FROM ceps ORDER BY localizacao_id,cep"
        ):
            postcodes_by_location.setdefault(location, []).append(postcode)
        locations["ceps_json"] = [json.dumps(postcodes_by_location.get(x, [])) for x in locations.id]
        catalog.to_parquet(destination / "catalog.parquet", index=False)
        locations.to_parquet(destination / "locations.parquet", index=False)
        pd.DataFrame(municipalities).to_parquet(destination / "municipalities.parquet", index=False)
        quality["logradouros"] = len(catalog)
        quality["localizacoes"] = len(locations)
        quality["associacoes_cep"] = sum(map(len, postcodes_by_location.values()))
        write_json(destination / "quality.json", dict(quality))
        write_json(destination / "domains.json", {"tipos": sorted(street_types), "titulos": sorted(titles)})
        connection.close()
        temporary_database.replace(destination / "reference.sqlite")
        sources = files + sorted((root / "DTB_2022").glob("*.xls"))
        write_manifest(
            destination,
            cobertura=sorted(found),
            fontes={p.name: sha256(p) for p in sources},
            dados="CNEFE-2022/DTB-2022",
        )
    finally:
        connection.close()
    return dict(quality)
