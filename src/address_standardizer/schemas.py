"""Contrato público: o número é somente formatado, nunca validado na referência."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from address_standardizer.normalization import UFS


class AddressInput(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        json_schema_extra={
            "example": {
                "uf": "SP",
                "municipio": "Araçatuba",
                "logradouro": "R. Dr. José Bonifácio",
                "numero": " 0012  a ",
                "bairro": None,
                "cep": None,
            }
        },
    )
    uf: str = Field(min_length=2, max_length=10)
    municipio: str = Field(min_length=1, max_length=150)
    logradouro: str = Field(min_length=1, max_length=300)
    bairro: str | None = Field(default=None, max_length=200)
    numero: str | None = Field(default=None, max_length=100)
    cep: str | None = Field(default=None, max_length=32)

    @field_validator("uf")
    @classmethod
    def validate_state(cls, value: str) -> str:
        if value.strip().upper() not in UFS:
            raise ValueError("Informe uma sigla de UF válida; UF não aceita aproximação")
        return value

    @field_validator("municipio", "logradouro")
    @classmethod
    def non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Campo obrigatório não pode conter somente espaços")
        return value

    @field_validator("bairro", "numero", "cep")
    @classmethod
    def optional_blank(cls, value: str | None) -> str | None:
        return value if value and value.strip() else None

    @field_validator("cep")
    @classmethod
    def validate_postcode(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"[0-9]{5}-?[0-9]{3}", value.strip()):
            raise ValueError("CEP deve conter oito dígitos, com hífen opcional")
        return value


class Candidate(BaseModel):
    uf: str
    municipio: str
    distrito: str | None
    subdistrito: str | None
    bairro: str
    tipo_logradouro: str
    titulo_logradouro: str
    nome_logradouro: str
    logradouro: str
    correspondencias: dict[str, str]
    origem_campos: dict[str, str]
    score_ordenacao: float = Field(ge=0, le=1)
    probabilidade: float | None = Field(default=None, ge=0, le=1)
    baixa_confianca: bool
    avisos: list[str]


class StandardizationResponse(BaseModel):
    situacao: Literal["correspondencia_exata_logradouro", "candidatos", "sem_resultados", "fora_cobertura"]
    numero_formatado: str | None
    tratamento_numero: Literal["apenas_formatado", "nao_informado"]
    candidatos: list[Candidate]
    avisos: list[str]
    versoes: dict[str, str]
    cobertura: list[str]
