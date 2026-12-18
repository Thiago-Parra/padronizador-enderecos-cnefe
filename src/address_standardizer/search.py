"""Busca hierárquica com evidências explícitas e expansão das localizações."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from threading import Lock

import joblib
import numpy as np
import pandas as pd
from rapidfuzz.distance import DamerauLevenshtein
from threadpoolctl import threadpool_limits

from address_standardizer.artifacts import code_fingerprint, sha256, verify_manifest
from address_standardizer.features import extract_features, initial_score, location_counts, rank_signals
from address_standardizer.normalization import compare_field, format_number, normalize, street_hypotheses
from address_standardizer.retrieval import Retriever, fuse_rankings
from address_standardizer.schemas import AddressInput, Candidate, StandardizationResponse


class SearchEngine:
    def __init__(
        self, artifact_dir: Path, strategy: str = "tfidf", *, verify: bool = True, load_model: bool = True
    ):
        self.artifact_dir, self.strategy = artifact_dir, strategy
        if (artifact_dir / "freeze.json").exists():
            frozen = json.loads((artifact_dir / "freeze.json").read_text(encoding="utf-8"))
            if frozen["codigo_sha256"] != code_fingerprint():
                raise ValueError("Código diferente da versão congelada")
        # Limite global do processo, definido uma vez. Não restaurar limites
        # dentro de consultas concorrentes (BLAS compartilha esse estado).
        self._thread_limit = threadpool_limits(limits=1)
        self.manifest = (
            verify_manifest(artifact_dir)
            if verify
            else json.loads((artifact_dir / "manifest.json").read_text(encoding="utf-8"))
        )
        # O SQLite é a referência consultável. Carregamos somente o recorte
        # publicado em memória; Parquet permanece no processamento offline.
        with sqlite3.connect(
            f"{(artifact_dir / 'reference.sqlite').resolve().as_uri()}?mode=ro", uri=True
        ) as database:
            self.catalog = pd.read_sql_query("SELECT * FROM logradouros ORDER BY id", database)
            locations = pd.read_sql_query("SELECT * FROM localizacoes ORDER BY id", database)
            postcodes_by_location = defaultdict(list)
            for location_id, postcode in database.execute(
                "SELECT localizacao_id,cep FROM ceps ORDER BY localizacao_id,cep"
            ):
                postcodes_by_location[location_id].append(postcode)
        self.streets = self.catalog.to_dict("records")
        self.municipalities = pd.read_parquet(artifact_dir / "municipalities.parquet").to_dict("records")
        self.municipalities_by_code = {m["codigo"]: m for m in self.municipalities}
        self.coverage = set(self.manifest["cobertura"])
        self.locations: dict[str, list[dict]] = defaultdict(list)
        locations = locations.replace({np.nan: None})
        for location in locations.to_dict("records"):
            location["ceps"] = postcodes_by_location[location["id"]]
            self.locations[location["logradouro_id"]].append(location)
        self.exact_matches: dict[tuple[str, str], list[int]] = defaultdict(list)
        for i, street_record in enumerate(self.streets):
            self.exact_matches[(street_record["codigo_municipio"], street_record["chave"])].append(i)
        domains = json.loads((artifact_dir / "domains.json").read_text(encoding="utf-8"))
        self.street_types, self.titles = set(domains["tipos"]), set(domains["titulos"])
        configuration = artifact_dir / "cluster_config.json"
        config = json.loads(configuration.read_text(encoding="utf-8")) if configuration.exists() else {}
        self.recuperador = Retriever(
            artifact_dir, self.catalog, strategy, config.get("k", 32), config.get("sondagens", 2)
        )
        self.municipality_vectors: dict[str, np.ndarray] = {}
        self.municipality_vectors_lock = Lock()
        self.model = None
        model_path = artifact_dir / f"ranker-{strategy}.joblib"
        if load_model and model_path.exists():
            self.model = joblib.load(model_path)
            if self.model["referencia_sha256"] != sha256(artifact_dir / "reference.sqlite"):
                raise ValueError("Ranqueador treinado em outra referência")
        self.versions = {
            "codigo": self.manifest["codigo"],
            "dados": self.manifest["dados"],
            "manifesto": sha256(artifact_dir / "manifest.json"),
            "estrategia": strategy,
            "ranqueador": self.model["versao"] if self.model else "nao_treinado",
            "ranqueador_sha256": sha256(model_path) if self.model else "nao_treinado",
            "encoder": self.manifest.get("embeddings", {}).get("revisao", "indisponivel")
            if strategy != "tfidf"
            else "nao_utilizado",
        }

    def search_municipalities(self, uf: str, name: str) -> list[dict]:
        candidates = [(i, m) for i, m in enumerate(self.municipalities) if m["uf"] == uf]
        exact_matches = [m for _, m in candidates if m["chave"] == normalize(name)]
        if exact_matches:
            return [
                {**m, "origens_recuperacao": ["regra_exata"]}
                for m in sorted(exact_matches, key=lambda m: (m["nome"] != name, m["codigo"]))
            ]
        vector = self.recuperador.indexes["vetorizador_municipios"].transform([normalize(name)])
        positions = [i for i, _ in candidates]
        if not positions:
            return []
        scores = (self.recuperador.indexes["matriz_municipios"][positions] @ vector.T).toarray().ravel()
        if self.recuperador.strategy == "hybrid":
            encoder = self.recuperador.encoder
            # O catálogo da DTB é fixo durante a vida do processo. Gere vetores uma vez por UF.
            with self.municipality_vectors_lock:
                if uf not in self.municipality_vectors:
                    self.municipality_vectors[uf] = encoder.encode(
                        [m["nome"] for _, m in candidates],
                        normalize_embeddings=True,
                        show_progress_bar=False,
                    )
                vectors = self.municipality_vectors[uf]
            query = encoder.encode([name], normalize_embeddings=True, show_progress_bar=False)[0]
            lexical_order = np.argsort(-scores, kind="stable")[:3]
            dense = vectors @ query
            dense_order = np.argsort(-dense, kind="stable")[:3]
            selected = fuse_rankings(lexical_order, dense_order, limit=3)
            lex = rank_signals(scores, lexical_order, selected)
            sem = rank_signals(dense, dense_order, selected)
            return [
                {
                    **candidates[i][1],
                    "retrieval_features": (scores[i], dense[i], *lex[i], *sem[i]),
                    "origens_recuperacao": [
                        source
                        for source, order in (("tfidf", lexical_order), ("embeddings", dense_order))
                        if i in order
                    ],
                }
                for i in selected
            ]
        scored = []
        lex = rank_signals(scores, np.argsort(-scores, kind="stable")[:3], range(len(scores)))
        for i, ((_, municipality), similarity) in enumerate(zip(candidates, scores)):
            edit_similarity = DamerauLevenshtein.normalized_similarity(normalize(name), municipality["chave"])
            scored.append(
                (
                    0.5 * float(similarity) + 0.5 * edit_similarity,
                    {**municipality, "retrieval_features": (similarity, 0.0, *lex[i], 0.0, 0.0)},
                )
            )
        return [
            {**m, "origens_recuperacao": ["tfidf", "distancia_edicao"]}
            for _, m in sorted(scored, key=lambda x: (-x[0], x[1]["codigo"]))[:3]
        ]

    def retrieve_internal(self, input_data: AddressInput) -> tuple[list[dict], list[str], list[dict]]:
        """Inclui IDs internos somente para avaliação/treino; a API os remove."""
        fields = input_data.model_dump()
        if fields["cep"]:
            fields["cep"] = fields["cep"].strip().replace("-", "")
        municipalities = self.search_municipalities(input_data.uf.strip().upper(), input_data.municipio)
        return self.retrieve_for_municipalities(input_data, fields, municipalities)

    def retrieve_for_municipalities(self, input_data, fields, municipalities):
        warnings = []
        if any(m["codigo"] not in self.coverage for m in municipalities):
            warnings.append("municipios_candidatos_fora_da_cobertura")
        hypotheses = street_hypotheses(input_data.logradouro, self.street_types, self.titles)
        variants = list(dict.fromkeys(h["texto"] for h in hypotheses))
        query = None
        internal_candidates = []
        for municipality in municipalities:
            statistics = {"universo": 0, "vetores_avaliados": 0}
            signals = {}
            if municipality["codigo"] not in self.coverage:
                continue
            exact_rows = self.exact_matches.get(
                (municipality["codigo"], normalize(input_data.logradouro)), []
            )
            if exact_rows:
                # Literal ganha de normalizado; preservamos todas as localizações
                # de todas as decomposições CNEFE com texto realmente idêntico.
                literal_matches = [i for i in exact_rows if self.streets[i]["texto"] == input_data.logradouro]
                retrieved = [(i, 1.0, 0.0, ["regra_exata"]) for i in (literal_matches or exact_rows)]
            else:
                if query is None:
                    query = self.recuperador.query(input_data.logradouro, variants)
                retrieved = self.recuperador.retrieve(
                    municipality["codigo"], query, statistics=statistics, signals=signals
                )
            for index, tfidf, embedding, sources in retrieved:
                street_record = self.streets[index]
                exact = municipality["chave"] == normalize(input_data.municipio) and street_record[
                    "chave"
                ] == normalize(input_data.logradouro)
                locations = self.locations[street_record["id"]]
                counts = location_counts(locations, fields)
                for location in locations:
                    features = extract_features(
                        fields,
                        street_record,
                        location,
                        municipality,
                        hypotheses,
                        tfidf,
                        embedding,
                        signals.get(index, (0.0,) * 4),
                        counts,
                    )
                    internal_candidates.append(
                        {
                            "rua": street_record,
                            "local": location,
                            "municipio": municipality,
                            "atributos": features,
                            "origens_recuperacao_logradouro": sources,
                            "busca_vetorial": statistics,
                            "exato": exact,
                        }
                    )
        return internal_candidates, warnings, municipalities

    def rank(self, internal_candidates: list[dict]) -> list[dict]:
        if not internal_candidates:
            return []
        approximate_candidates = [c for c in internal_candidates if not c["exato"]]
        for candidate in internal_candidates:
            x = candidate["atributos"]
            candidate["probabilidade"] = None
            candidate["baixa_confianca"] = not candidate["exato"]
            # Evidências auxiliares só desempatarão matches exatos.
            candidate["score"] = (0.5 * x[10] + 0.5 * x[13]) if candidate["exato"] else initial_score(x)
        if approximate_candidates and self.model:
            x = np.array([c["atributos"] for c in approximate_candidates])
            # Artefatos anteriores ao atributo de prefixo usam as primeiras 16 colunas.
            ranker = self.model["ranqueador"]
            scores = ranker.decision_function(x[:, : getattr(ranker, "n_features_in_", x.shape[1])])
            probabilities = self.model["calibrador"].predict_proba(scores.reshape(-1, 1))[:, 1]
            threshold = self.model.get("limiar")
            for candidate, probability in zip(approximate_candidates, probabilities):
                candidate["probabilidade"] = float(probability)
                candidate["score"] = float(probability)
                candidate["baixa_confianca"] = threshold is None or probability < threshold
        return sorted(
            internal_candidates, key=lambda c: (not c["exato"], -c["score"], c["rua"]["id"], c["local"]["id"])
        )

    def diagnose(self, input_data: AddressInput) -> tuple[list[dict], list[str], list[dict]]:
        internal_candidates, warnings, municipalities = self.retrieve_internal(input_data)
        return self.rank(internal_candidates), warnings, municipalities

    def standardize(self, input_data: AddressInput) -> StandardizationResponse:
        internal_candidates, warnings, municipalities = self.diagnose(input_data)
        outputs = []
        for c in internal_candidates[: input_data.max_correspondencias]:
            street_record, location, municipality = c["rua"], c["local"], c["municipio"]
            candidate_warnings = []
            if not c["exato"] and not self.model:
                candidate_warnings.append("probabilidade_indisponivel_modelo_nao_treinado")
            if c["baixa_confianca"]:
                candidate_warnings.append("baixa_confianca")
            if location["distrito"] is None:
                candidate_warnings.append("distrito_sem_nome_na_dtb")
            postcode = input_data.cep.strip().replace("-", "") if input_data.cep else None
            postcode_match = (
                "nao_informado"
                if postcode is None
                else (
                    ("exato_literal" if input_data.cep == postcode else "exato_normalizado")
                    if postcode in location["ceps"]
                    else "divergente"
                )
            )
            matches = {
                "uf": compare_field(input_data.uf, municipality["uf"]),
                "municipio": compare_field(input_data.municipio, municipality["nome"], approximate=True),
                "logradouro": compare_field(input_data.logradouro, street_record["texto"], approximate=True),
                "bairro": compare_field(input_data.bairro, location["bairro"]),
                "cep": postcode_match,
                "distrito": "nao_comparado",
                "subdistrito": "nao_comparado",
                "tipo_logradouro": "nao_comparado",
                "titulo_logradouro": "nao_comparado",
                "nome_logradouro": "nao_comparado",
            }
            if any(matches[k] == "divergente" for k in ("bairro", "cep")):
                candidate_warnings.append("evidencia_auxiliar_divergente")
            outputs.append(
                Candidate(
                    uf=municipality["uf"],
                    municipio=municipality["nome"],
                    distrito=location["distrito"],
                    subdistrito=location["subdistrito"],
                    bairro=location["bairro"],
                    tipo_logradouro=street_record["tipo"],
                    titulo_logradouro=street_record["titulo"],
                    nome_logradouro=street_record["nome"],
                    logradouro=street_record["texto"],
                    correspondencias=matches,
                    origem_campos={
                        "uf": "DTB_2022",
                        "logradouro": "CNEFE_2022",
                        "municipio": "DTB_2022",
                        "distrito": "DTB_2022",
                        "subdistrito": "DTB_2022",
                        "bairro": "CNEFE_2022.DSC_LOCALIDADE",
                        "tipo_logradouro": "CNEFE_2022",
                        "titulo_logradouro": "CNEFE_2022",
                        "nome_logradouro": "CNEFE_2022",
                    },
                    score_ordenacao=c["score"],
                    origens_recuperacao_logradouro=c["origens_recuperacao_logradouro"],
                    origens_recuperacao_municipio=municipality["origens_recuperacao"],
                    probabilidade=c["probabilidade"],
                    baixa_confianca=c["baixa_confianca"],
                    avisos=candidate_warnings,
                )
            )
        status = "candidatos"
        if not internal_candidates:
            status = (
                "fora_cobertura"
                if municipalities and all(m["codigo"] not in self.coverage for m in municipalities)
                else "sem_resultados"
            )
        elif internal_candidates[0]["exato"]:
            status = "correspondencia_exata_logradouro"
        if len(internal_candidates) > 10:
            warnings.append("lista_limitada_a_dez_candidatos")
        if any(c.baixa_confianca for c in outputs):
            warnings.append("ha_candidatos_de_baixa_confianca")
        if len({c["local"]["id"] for c in internal_candidates if c["exato"]}) > 1:
            warnings.append("logradouro_com_multiplas_localizacoes")
        number = format_number(input_data.numero)
        complement = format_number(input_data.complemento)
        return StandardizationResponse(
            situacao=status,
            numero_formatado=number,
            complemento_formatado=complement,
            tratamento_complemento="apenas_formatado" if complement else "nao_informado",
            tratamento_numero="apenas_formatado" if number is not None else "nao_informado",
            candidatos=outputs,
            avisos=warnings,
            versoes=self.versions,
            cobertura=[self.municipalities_by_code[c]["nome"] for c in sorted(self.coverage)],
        )
