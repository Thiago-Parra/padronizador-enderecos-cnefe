"""Carrega referências estaduais verificadas com cache limitado."""

import json
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from time import perf_counter

from address_standardizer.municipal_storage import MunicipalStorageEngine
from address_standardizer.normalization import STATE_BY_CODE, format_number
from address_standardizer.schemas import AddressInput, StandardizationResponse
from address_standardizer.search import SearchEngine
from address_standardizer.timing import measure, record_timing


class NationalEngine:
    def __init__(
        self,
        root: Path,
        strategy: str = "tfidf",
        *,
        selective: bool = True,
        cache_size: int = 4,
        preload: bool = False,
        sqlite_in_memory: bool = False,
        tfidf_in_memory: bool = False,
        inference_only: bool = False,
        image_sizes: dict | None = None,
    ):
        if not 1 <= cache_size <= 27:
            raise ValueError("O cache deve comportar de 1 a 27 UFs")
        self.root = root
        self.strategy = strategy
        self.engines: OrderedDict[str, SearchEngine] = OrderedDict()
        self.selective = selective and strategy in {"tfidf", "hybrid"}
        self.sqlite_in_memory = sqlite_in_memory
        self.tfidf_in_memory = tfidf_in_memory
        if sqlite_in_memory and not self.selective:
            raise ValueError("SQLite em memória requer leitura seletiva")
        if inference_only and (strategy != "hybrid" or not self.selective):
            raise ValueError("O pacote compacto requer busca híbrida seletiva")
        self.inference_only = inference_only
        self.image_sizes = image_sizes
        self.encoder = None
        self.cache_size = cache_size if self.selective else 1
        self.index_loads = 0
        self.lock = Lock()
        self.states = frozenset(
            uf
            for uf in STATE_BY_CODE.values()
            if (root / uf / "manifest.json").is_file() and (root / uf / "indexes.joblib").is_file()
        )
        if not self.states:
            raise ValueError("Nenhuma referência estadual disponível")
        if self.selective and strategy == "hybrid":
            import torch
            from sentence_transformers import SentenceTransformer

            missing = sorted(uf for uf in self.states if not (root / uf / "embeddings.json").is_file())
            if missing:
                raise ValueError(f"UFs sem embeddings: {', '.join(missing)}")
            torch.set_num_threads(1)
            self.encoder = SentenceTransformer(str(root / "encoder"), device="cpu", local_files_only=True)
        self.versions = {"modo": "referencias_estaduais", "estrategia": strategy}
        if sqlite_in_memory:
            self.versions["sqlite"] = "memoria"
        layout = "A"
        if inference_only:
            layouts = {
                json.loads((root / uf / "manifest.json").read_text(encoding="utf8")).get("particao", "A")
                for uf in self.states
            }
            if len(layouts) != 1 or not layouts <= {"A", "B", "C", "D"}:
                raise ValueError("Partições incompatíveis entre UFs")
            layout = layouts.pop()
        if layout != "A":
            self.versions.update(tfidf="municipal", particao=layout)
        elif tfidf_in_memory and self.selective:
            self.versions["tfidf"] = "memoria"
        if preload:
            if self.cache_size < len(self.states):
                raise ValueError("O cache precisa comportar todas as UFs para pré-carregar")
            try:
                for uf in sorted(self.states):
                    self.load_state(uf)
                if self.encoder is not None:
                    # Exercita tokenização e inferência real antes da prontidão.
                    self.encoder.encode(["Rua São Paulo"], normalize_embeddings=True, show_progress_bar=False)
                    self.versions["minilm"] = "aquecido"
            except BaseException:
                self.close()
                raise

    def close(self):
        with self.lock:
            for engine in self.engines.values():
                if isinstance(engine, MunicipalStorageEngine):
                    engine.close()
            self.engines.clear()

    def load_state(self, uf: str):
        if len(self.engines) >= self.cache_size:
            _, evicted = self.engines.popitem(last=False)
            if isinstance(evicted, MunicipalStorageEngine):
                evicted.close()
        engine = (
            MunicipalStorageEngine(
                self.root / uf,
                self.encoder,
                sqlite_in_memory=self.sqlite_in_memory,
                tfidf_in_memory=self.tfidf_in_memory,
                inference_only=self.inference_only,
                image_sizes=self.image_sizes[uf] if self.image_sizes is not None else None,
            )
            if self.selective
            else SearchEngine(self.root / uf, self.strategy)
        )
        if any(engine.municipalities_by_code[code]["uf"] != uf for code in engine.coverage):
            if isinstance(engine, MunicipalStorageEngine):
                engine.close()
            raise ValueError("Referência estadual incompatível com a UF")
        self.engines[uf] = engine
        self.index_loads += 1

    def standardize(self, address: AddressInput):
        uf = address.uf.strip().upper()
        if uf not in self.states:
            number = format_number(address.numero)
            complement = format_number(address.complemento)
            return StandardizationResponse(
                situacao="fora_cobertura",
                numero_formatado=number,
                complemento_formatado=complement,
                tratamento_complemento="apenas_formatado" if complement else "nao_informado",
                tratamento_numero="apenas_formatado" if number is not None else "nao_informado",
                candidatos=[],
                avisos=["uf_sem_referencia_disponivel"],
                versoes=self.versions,
                cobertura=[],
            )
        # Serializa carregamento e uso para limitar a RAM mesmo entre UFs concorrentes.
        started = perf_counter()
        with self.lock:
            record_timing("fila", started)
            if uf not in self.engines:
                with measure("carga_uf"):
                    self.load_state(uf)
            self.engines.move_to_end(uf)
            return self.engines[uf].standardize(address)
