"""Índices de recuperação. O catálogo é público; os rótulos de teste não são usados."""

from __future__ import annotations

from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.cluster import MiniBatchKMeans
from sklearn.feature_extraction.text import TfidfVectorizer
from threadpoolctl import threadpool_limits

from address_standardizer.artifacts import write_json, write_manifest

ENCODER = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
STRATEGIES = ("tfidf", "embeddings", "hybrid", "clusters")


def build_indexes(artifact_dir: Path) -> dict:
    catalog = pd.read_parquet(artifact_dir / "catalog.parquet")
    municipalities = pd.read_parquet(artifact_dir / "municipalities.parquet")
    texts = sorted(catalog.chave.unique())
    position = {t: i for i, t in enumerate(texts)}
    vectorizer = TfidfVectorizer(
        analyzer="char_wb", ngram_range=(3, 5), dtype=np.float32, lowercase=False, norm="l2"
    )
    matrix = vectorizer.fit_transform(texts)
    municipality_vectorizer = TfidfVectorizer(
        analyzer="char_wb", ngram_range=(2, 4), dtype=np.float32, lowercase=False, norm="l2"
    )
    municipality_matrix = municipality_vectorizer.fit_transform(municipalities.chave)
    indexes = {
        "versao": 1,
        "vetorizador": vectorizer,
        "matriz": matrix,
        "posicao_texto": np.array([position[t] for t in catalog.chave]),
        "vetorizador_municipios": municipality_vectorizer,
        "matriz_municipios": municipality_matrix,
    }
    joblib.dump(indexes, artifact_dir / "indexes.joblib")
    write_manifest(artifact_dir, indice="tfidf-caracteres-3-5-v1")
    return {
        "logradouros": len(catalog),
        "textos_normalizados": len(texts),
        "vocabulario": len(vectorizer.vocabulary_),
    }


def build_embeddings(
    artifact_dir: Path, *, device: str = "cpu", revision: str | None = None, batch_size: int = 32
) -> dict:
    """Baixa uma revisão fixa e salva o encoder local, para servir sem downloads mutáveis."""
    from huggingface_hub import HfApi, snapshot_download
    from sentence_transformers import SentenceTransformer

    revision = revision or HfApi().model_info(ENCODER).sha
    if not revision or len(revision) != 40:
        raise ValueError("A revisão do encoder deve ser um commit completo")
    snapshot_download(
        ENCODER,
        revision=revision,
        local_dir=artifact_dir / "encoder",
        allow_patterns=["*.json", "*.txt", "*.safetensors", "*.model"],
        ignore_patterns=["onnx/*", "openvino/*"],
    )
    model = SentenceTransformer(str(artifact_dir / "encoder"), device=device, local_files_only=True)
    catalog = pd.read_parquet(artifact_dir / "catalog.parquet")
    texts = sorted(catalog.texto.unique())
    position = {t: i for i, t in enumerate(texts)}
    vectors = model.encode(
        texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=True,
    )
    np.save(artifact_dir / "vectors.npy", np.asarray(vectors, dtype=np.float32))
    np.save(artifact_dir / "vector_positions.npy", np.array([position[t] for t in catalog.texto]))
    metadata = {
        "encoder": ENCODER,
        "revisao": revision,
        "dimensao": int(vectors.shape[1]),
        "textos_unicos": len(texts),
        "normalizacao": "L2",
        "dispositivo_preparacao": device,
    }
    write_json(artifact_dir / "embeddings.json", metadata)
    write_manifest(artifact_dir, embeddings=metadata)
    return metadata


def build_clusters(artifact_dir: Path, counts: tuple[int, ...] = (8, 16, 32, 64)) -> dict:
    catalog = pd.read_parquet(artifact_dir / "catalog.parquet")
    vectors = np.load(artifact_dir / "vectors.npy", mmap_mode="r")
    positions = np.load(artifact_dir / "vector_positions.npy")
    result = {}
    with threadpool_limits(limits=1):
        for municipality, group in catalog.groupby("codigo_municipio", sort=True):
            rows = group.index.to_numpy()
            municipality_vectors = vectors[positions[rows]]
            alternatives = {}
            for k in sorted({min(k, len(rows)) for k in counts}):
                model = MiniBatchKMeans(n_clusters=k, random_state=42, batch_size=1024, n_init=3)
                labels = model.fit_predict(municipality_vectors)
                alternatives[k] = {
                    "centros": model.cluster_centers_,
                    "rotulos": labels,
                    "inercia": float(model.inertia_),
                }
            result[municipality] = {"linhas": rows, "alternativas": alternatives}
    joblib.dump(result, artifact_dir / "clusters.joblib")
    write_manifest(
        artifact_dir,
        clusterizacao={"algoritmo": "MiniBatchKMeans", "quantidades": list(counts), "semente": 42},
    )
    return {m: {k: v["inercia"] for k, v in x["alternativas"].items()} for m, x in result.items()}


class Retriever:
    def __init__(
        self,
        artifact_dir: Path,
        catalog: pd.DataFrame,
        strategy: str,
        cluster_count: int = 32,
        probes: int = 2,
    ):
        if strategy not in STRATEGIES:
            raise ValueError(f"Estratégia desconhecida: {strategy}")
        self.strategy = strategy
        self.indexes = joblib.load(artifact_dir / "indexes.joblib")
        self.by_municipality = {m: g.index.to_numpy() for m, g in catalog.groupby("codigo_municipio")}
        self.encoder = None
        self.k = cluster_count
        self.probes = probes
        if strategy != "tfidf":
            import torch
            from sentence_transformers import SentenceTransformer

            torch.set_num_threads(1)
            self.vectors = np.load(artifact_dir / "vectors.npy", mmap_mode="r")
            self.vector_positions = np.load(artifact_dir / "vector_positions.npy")
            self.encoder = SentenceTransformer(
                str(artifact_dir / "encoder"), device="cpu", local_files_only=True
            )
        self.clusters = joblib.load(artifact_dir / "clusters.joblib") if strategy == "clusters" else {}

    def query(self, text: str, variants: list[str]) -> tuple:
        sparse = self.indexes["vetorizador"].transform(variants)
        dense = None
        if self.encoder is not None:
            dense = self.encoder.encode([text], normalize_embeddings=True, show_progress_bar=False)[0]
        return sparse, dense

    def retrieve(
        self, municipality: str, query: tuple, limit: int = 100, statistics: dict | None = None
    ) -> list[tuple[int, float, float]]:
        rows = self.by_municipality.get(municipality, np.array([], dtype=int))
        if not len(rows):
            return []
        sparse, dense = query
        positions = self.indexes["posicao_texto"][rows]
        lexical_scores = np.zeros(len(rows), dtype=np.float32)
        if self.strategy in {"tfidf", "hybrid"}:
            lexical_scores = (self.indexes["matriz"][positions] @ sparse.T).toarray().max(axis=1)
        semantic_scores = np.zeros(len(rows), dtype=np.float32)
        if dense is not None and self.strategy != "clusters":
            semantic_scores = self.vectors[self.vector_positions[rows]] @ dense
        lexical_order = np.argsort(-lexical_scores, kind="stable")[:limit]
        dense_order = np.argsort(-semantic_scores, kind="stable")[:limit]
        if self.strategy == "tfidf":
            selected = lexical_order
        elif self.strategy == "embeddings":
            selected = dense_order
        elif self.strategy == "hybrid":
            # União de dois conjuntos, ordenada por reciprocal rank fusion.
            # O resultado continua limitado a 100, para comparação de custo justa.
            rrf: dict[int, float] = {}
            for order in (lexical_order, dense_order):
                for rank, index in enumerate(order):
                    rrf[int(index)] = rrf.get(int(index), 0) + 1 / (60 + rank + 1)
            selected = sorted(rrf, key=lambda i: (-rrf[i], i))[:limit]
        else:
            alternatives = self.clusters[municipality]["alternativas"]
            k = min(alternatives, key=lambda x: (abs(x - self.k), x))
            data = alternatives[k]
            distances = np.sum((data["centros"] - dense) ** 2, axis=1)
            neighbors = np.argsort(distances, kind="stable")[: self.probes]
            allowed = np.flatnonzero(np.isin(data["rotulos"], neighbors))
            # A poda antecede os produtos escalares: medir redução real da busca,
            # não apenas filtrar depois de comparar todos os vetores.
            semantic_scores[allowed] = self.vectors[self.vector_positions[rows[allowed]]] @ dense
            selected = allowed[np.argsort(-semantic_scores[allowed], kind="stable")[:limit]]
        if self.strategy in {"embeddings", "clusters"} and len(selected):
            # TF-IDF é atributo do ranqueador nestas estratégias: basta calcular
            # para os candidatos recuperados, preservando a redução por clusters.
            lexical_scores[selected] = (
                (self.indexes["matriz"][positions[selected]] @ sparse.T).toarray().max(axis=1)
            )
        if statistics is not None:
            statistics.update(
                {
                    "universo": len(rows),
                    "vetores_avaliados": (
                        len(allowed) if self.strategy == "clusters" else len(rows) if dense is not None else 0
                    ),
                }
            )
        return [(int(rows[i]), float(lexical_scores[i]), float(semantic_scores[i])) for i in selected]
