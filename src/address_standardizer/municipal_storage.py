"""Busca nacional com leitura seletiva no SQLite e índice TF-IDF mapeado em disco."""

import json
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from threading import Lock
from types import SimpleNamespace

import joblib
import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix

from address_standardizer.artifacts import sha256, verify_manifest
from address_standardizer.features import rank_signals
from address_standardizer.municipal_catalog import CATALOG_FILE, VECTORS_FILE, MunicipalCatalog
from address_standardizer.normalization import normalize
from address_standardizer.retrieval import Retriever, fuse_rankings
from address_standardizer.search import SearchEngine
from address_standardizer.street_locations import LOCATIONS_FILE, StreetLocations
from address_standardizer.street_records import read_records
from address_standardizer.timing import measure

MUNICIPALITY_EMBEDDINGS_FILE = "municipality-embeddings.npz"


class MunicipalStorageEngine(SearchEngine):
    def __init__(
        self,
        path,
        encoder=None,
        *,
        sqlite_in_memory=False,
        tfidf_in_memory=False,
        inference_only=False,
        image_sizes=None,
    ):
        self.manifest = verify_manifest(path, inference_only=inference_only, image_sizes=image_sizes)
        self.coverage = set(self.manifest["cobertura"])
        self.municipalities = pd.read_parquet(path / "municipalities.parquet").to_dict("records")
        self.municipalities_by_code = {m["codigo"]: m for m in self.municipalities}
        self.database_uri = (path / "reference.sqlite").resolve().as_uri() + "?mode=ro"
        self.indexes = joblib.load(path / "indexes.joblib", mmap_mode="r")
        self.layout = self.manifest.get("particao", "A")
        self.path = path
        self.image_sizes = image_sizes if inference_only else None
        if self.layout != "A" and encoder is None:
            raise ValueError("Partição municipal requer busca híbrida")
        if tfidf_in_memory and self.layout == "A":
            # Copia apenas a matriz de logradouros. O SQLite e os embeddings
            # continuam com seus próprios modos de armazenamento.
            self.indexes["matriz"] = self.indexes["matriz"].copy()
        self.municipal_catalog = None
        if encoder is not None and CATALOG_FILE in self.manifest["arquivos"]:
            if VECTORS_FILE not in self.manifest["arquivos"]:
                raise ValueError("Manifesto sem os vetores municipais")
            self.municipal_catalog = MunicipalCatalog(path)
            if self.municipal_catalog.blocks.keys() != self.coverage:
                raise ValueError("Cobertura do catálogo municipal incompatível com a referência")
        elif self.layout not in {"C", "D"}:
            keys = pd.read_parquet(path / "catalog.parquet", columns=["chave"]).chave
            self.text_positions = {key: i for i, key in enumerate(sorted(keys.unique()))}
        strategy = "hybrid" if encoder is not None else "tfidf"
        self.recuperador = SimpleNamespace(strategy=strategy, indexes=self.indexes, encoder=encoder)
        self.municipality_vectors = {}
        self.municipality_vectors_lock = Lock()
        if encoder is not None and MUNICIPALITY_EMBEDDINGS_FILE in self.manifest["arquivos"]:
            with np.load(path / MUNICIPALITY_EMBEDDINGS_FILE) as data:
                codes = data["codes"]
                vectors = data["vectors"]
            states = {code[:2] for code in self.coverage}
            state_municipalities = [m for m in self.municipalities if m["codigo"][:2] in states]
            if (
                codes.tolist() != [m["codigo"] for m in state_municipalities]
                or vectors.shape != (len(codes), encoder.get_sentence_embedding_dimension())
                or not np.isfinite(vectors).all()
            ):
                raise ValueError("Embeddings municipais incompatíveis com a DTB ou com o encoder")
            for uf in {m["uf"] for m in state_municipalities}:
                positions = [i for i, m in enumerate(state_municipalities) if m["uf"] == uf]
                self.municipality_vectors[uf] = vectors[positions]
        if encoder is not None and self.municipal_catalog is None and self.layout not in {"C", "D"}:
            self.vectors = np.load(path / "vectors.npy", mmap_mode="r")
            texts = pd.read_parquet(path / "catalog.parquet", columns=["texto"]).texto
            self.dense_positions = {key: i for i, key in enumerate(sorted(texts.unique()))}
        domains = json.loads((path / "domains.json").read_text(encoding="utf-8"))
        self.street_types, self.titles = set(domains["tipos"]), set(domains["titulos"])
        self.model = None
        if encoder is not None and "ranker-hybrid.joblib" in self.manifest["arquivos"]:
            self.model = joblib.load(path / "ranker-hybrid.joblib")
            if self.model["referencia_sha256"] != self.manifest["arquivos"]["reference.sqlite"]:
                raise ValueError("Ranqueador treinado em outra referência")
        self.versions = {
            "codigo": self.manifest["codigo"],
            "dados": self.manifest["dados"],
            "manifesto": sha256(path / "manifest.json"),
            "estrategia": strategy,
            "ranqueador": self.model["versao"] if self.model else "nao_treinado",
            "ranqueador_sha256": self.manifest["arquivos"]["ranker-hybrid.joblib"]
            if self.model
            else "nao_treinado",
            "encoder": self.manifest.get("embeddings", {}).get("revisao", "nao_utilizado"),
        }
        self.memory_db = None
        self.street_locations = None
        if LOCATIONS_FILE in self.manifest["arquivos"]:
            self.street_locations = StreetLocations(path / LOCATIONS_FILE)
            self.versions["localizacoes"] = "artefato"
        if self.layout != "A":
            self.versions["tfidf"] = "municipal"
            self.versions["particao"] = self.layout
        elif tfidf_in_memory:
            self.versions["tfidf"] = "memoria"
        if self.municipality_vectors:
            self.versions["embeddings_municipais"] = "precalculados"
        if self.municipal_catalog is not None:
            self.versions["catalogo"] = "municipal"
        self.database_lock = Lock()
        if sqlite_in_memory:
            # O startup cria a conexão e as rotas síncronas a usam em outras threads.
            # O bloqueio protege a conexão, inclusive quando o motor é usado diretamente.
            database = sqlite3.connect(":memory:", check_same_thread=False)
            try:
                with closing(sqlite3.connect(self.database_uri, uri=True)) as source:
                    source.backup(database)
                database.row_factory = sqlite3.Row
                database.execute("PRAGMA query_only=ON")
            except BaseException:
                database.close()
                raise
            self.memory_db = database
            self.versions["sqlite"] = "memoria"

    @contextmanager
    def database(self):
        if self.memory_db is not None:
            with self.database_lock:
                yield self.memory_db
        else:
            with closing(sqlite3.connect(self.database_uri, uri=True)) as database:
                database.row_factory = sqlite3.Row
                yield database

    def close(self):
        with self.database_lock:
            if self.memory_db is not None:
                self.memory_db.close()

    def retrieve_internal(self, input_data):
        with measure("municipio"):
            municipalities = self.search_municipalities(input_data.uf.strip().upper(), input_data.municipio)
        fields = input_data.model_dump()
        if fields["cep"]:
            fields["cep"] = fields["cep"].strip().replace("-", "")
        # Os objetos da consulta ficam isolados da referência estadual compartilhada.
        query = object.__new__(SearchEngine)
        query.coverage = self.coverage
        query.street_types, query.titles = self.street_types, self.titles
        query.streets, query.locations, query.exact_matches = [], defaultdict(list), defaultdict(list)
        retriever = object.__new__(Retriever)
        retriever.strategy, retriever.encoder = "tfidf", None
        retriever.by_municipality = {}
        retriever.indexes = {**self.indexes, "posicao_texto": []}
        query.recuperador = retriever
        key = normalize(input_data.logradouro)
        street_signals = {}
        # A rua é a mesma em todas as hipóteses municipais. O vetor pertence
        # somente a esta consulta e só é calculado se a regra exata falhar.
        encoder = self.recuperador.encoder
        street_vector = None
        with self.database() as db:
            for municipality in municipalities:
                code = municipality["codigo"]
                if code not in self.coverage:
                    continue
                with measure("sqlite_exato"):
                    exact = db.execute(
                        "SELECT * FROM logradouros WHERE codigo_municipio=? AND chave=? ORDER BY id",
                        (code, key),
                    ).fetchall()
                if exact:
                    selected = exact
                    scores = {}
                else:
                    if encoder is not None and street_vector is None:
                        with measure("minilm"):
                            street_vector = encoder.encode(
                                [input_data.logradouro], normalize_embeddings=True, show_progress_bar=False
                            )[0]
                    selected, scores = self.approximate(db, code, input_data.logradouro, street_vector)
                street_ids = [row["id"] for row in selected]
                if self.street_locations is None:
                    with measure("sqlite_localizacoes"):
                        locations_by_street = self.load_locations(db, street_ids)
                else:
                    with measure("artefato_localizacoes"):
                        locations_by_street = self.street_locations.load(street_ids)
                for row in selected:
                    idx = len(query.streets)
                    query.streets.append(dict(row))
                    if exact:
                        query.exact_matches[(code, key)].append(idx)
                    else:
                        lexical, dense, sources, features = scores[row["id"]]
                        retriever.by_municipality.setdefault(code, []).append((idx, lexical, dense, sources))
                        street_signals[idx] = features
                    query.locations[row["id"]] = locations_by_street[row["id"]]
        retriever.query = lambda *_: None

        def retrieve(code, _, statistics, signals):
            rows = retriever.by_municipality.get(code, [])
            signals.update({i: street_signals[i] for i, *_ in rows})
            return rows

        retriever.retrieve = retrieve
        with measure("atributos"):
            return query.retrieve_for_municipalities(input_data, fields, municipalities)

    @staticmethod
    def load_locations(db, street_ids):
        locations_by_street = defaultdict(dict)
        # Limita os parâmetros também para ruas com muitas correspondências exatas.
        for offset in range(0, len(street_ids), 500):
            block = street_ids[offset : offset + 500]
            placeholders = ",".join("?" for _ in block)
            for local in db.execute(
                "SELECT l.*, c.cep FROM localizacoes l LEFT JOIN ceps c ON c.localizacao_id=l.id "
                f"WHERE l.logradouro_id IN ({placeholders}) ORDER BY l.logradouro_id, l.id, c.cep",
                block,
            ):
                locations = locations_by_street[local["logradouro_id"]]
                if local["id"] not in locations:
                    locations[local["id"]] = {**dict(local), "ceps": []}
                if local["cep"] is not None:
                    locations[local["id"]]["ceps"].append(local["cep"])
        return defaultdict(list, {key: list(rows.values()) for key, rows in locations_by_street.items()})

    def municipal_file(self, code, name):
        relative = f"municipalities/{code}/{name}"
        path = self.path / relative
        if self.image_sizes is not None and path.stat().st_size != self.image_sizes[relative]:
            raise ValueError(f"Tamanho inesperado: {relative}")
        return path

    def approximate(self, db, code, street, vector: np.ndarray | None):
        from address_standardizer.normalization import street_hypotheses

        catalog = self.municipal_catalog
        if self.layout != "A":
            with measure("tfidf_municipal"):
                with np.load(self.municipal_file(code, "tfidf.npz")) as data:
                    matrix = csr_matrix(
                        (data["data"], data["indices"], data["indptr"]), shape=tuple(data["shape"])
                    )
                    if self.layout in {"C", "D"}:
                        street_ids, matrix_rows = data["ids"], data["positions"]
                    else:
                        block = catalog.blocks[code]
                        street_ids, matrix_rows = catalog.ids[block], catalog.lexical_positions[block]
                if matrix.shape[0] != len(street_ids) or len(matrix_rows) != len(street_ids):
                    raise ValueError("Matriz municipal incompatível")
        elif catalog is None:
            with measure("sqlite_catalogo"):
                rows = db.execute(
                    "SELECT * FROM logradouros WHERE codigo_municipio=? ORDER BY id", (code,)
                ).fetchall()
            if not rows:
                return [], {}
            matrix_rows = np.asarray([self.text_positions[row["chave"]] for row in rows])
        else:
            block = catalog.blocks[code]
            matrix_rows = catalog.lexical_positions[block]
            street_ids = catalog.ids[block]
        variants = list(
            dict.fromkeys(h["texto"] for h in street_hypotheses(street, self.street_types, self.titles))
        )
        vectorizer = self.indexes["vetorizador"]
        with measure("tfidf"):
            if self.layout == "A":
                matrix = self.indexes["matriz"][matrix_rows]
            scores = (matrix @ vectorizer.transform(variants).T).toarray().max(axis=1)
            order = np.argsort(-scores, kind="stable")[:100]
        dense = np.zeros(len(matrix_rows))
        semantic_order = []
        selected = order
        if vector is not None:
            with measure("vetores"):
                if self.layout in {"C", "D"}:
                    vectors = np.load(self.municipal_file(code, "embeddings.npy"))
                    if len(vectors) != len(matrix_rows):
                        raise ValueError("Embeddings municipais incompatíveis")
                elif catalog is None:
                    vectors = self.vectors[[self.dense_positions[row["texto"]] for row in rows]]
                else:
                    # Materializa o bloco em ordem sequencial para medir a leitura à parte.
                    vectors = catalog.vectors[block].copy()
            with measure("similaridade"):
                dense = vectors @ vector
            semantic_order = np.argsort(-dense, kind="stable")[:100]
            selected = fuse_rankings(order, semantic_order, limit=100)
        lexical_members, semantic_members = set(order), set(semantic_order)
        lex = rank_signals(scores, order, selected, matrix_rows)
        sem = rank_signals(dense, semantic_order, selected, matrix_rows)
        if catalog is None and self.layout == "A":
            finalists = [rows[i] for i in selected]
        elif self.layout == "D":
            with measure("arquivo_finalistas"):
                finalists = read_records(self.municipal_file(code, "streets.bin"), code, street_ids, selected)
        else:
            ids = [item.decode("ascii") for item in street_ids[selected]]
            placeholders = ",".join("?" for _ in ids)
            with measure("sqlite_finalistas"):
                records = {
                    row["id"]: row
                    for row in db.execute(f"SELECT * FROM logradouros WHERE id IN ({placeholders})", ids)
                }
            finalists = [records[identifier] for identifier in ids]
        return finalists, {
            row["id"]: (
                float(scores[i]),
                float(dense[i]),
                [
                    name
                    for name, members in (("tfidf", lexical_members), ("embeddings", semantic_members))
                    if i in members
                ],
                (*lex[i], *sem.get(i, (0.0, 0.0))),
            )
            for i, row in zip(selected, finalists, strict=True)
        }
