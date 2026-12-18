"""Contrato público: o número é somente formatado, nunca validado na referência."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    field_validator,
    model_validator,
)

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
                "complemento": " bloco  b, apto 03 ",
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
    complemento: str | None = Field(
        default=None, max_length=300, description="Apenas formatado, sem validação no CNEFE."
    )
    cep: str | None = Field(
        default=None,
        description="Oito dígitos, com hífen opcional. Um CEP inválido é ignorado e gera o aviso cep_invalido_ignorado.",
    )
    _invalid_postcode: bool = PrivateAttr(default=False)
    max_correspondencias: int = Field(default=10, ge=1, le=10, strict=True)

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

    @field_validator("bairro", "numero", "complemento", "cep")
    @classmethod
    def optional_blank(cls, value: str | None) -> str | None:
        return value if value and value.strip() else None

    @model_validator(mode="wrap")
    @classmethod
    def handle_invalid_postcode(cls, data: Any, handler: ModelWrapValidatorHandler):
        value = data.get("cep") if isinstance(data, dict) else None
        invalid = value is not None and (
            not isinstance(value, str)
            or (bool(value.strip()) and not re.fullmatch(r"[0-9]{5}-?[0-9]{3}", value.strip()))
        )
        # O motor recebe None. Só o indicador privado permanece para montar a resposta.
        address = handler({**data, "cep": None} if invalid else data)
        if invalid:
            address._invalid_postcode = True
        return address

    @property
    def invalid_postcode(self) -> bool:
        return self._invalid_postcode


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
    origens_recuperacao_logradouro: list[str]
    origens_recuperacao_municipio: list[str]
    probabilidade: float | None = Field(default=None, ge=0, le=1)
    baixa_confianca: bool
    avisos: list[str]


class StandardizationResponse(BaseModel):
    situacao: Literal["correspondencia_exata_logradouro", "candidatos", "sem_resultados", "fora_cobertura"]
    numero_formatado: str | None
    complemento_formatado: str | None
    tratamento_complemento: Literal["apenas_formatado", "nao_informado"]
    tratamento_numero: Literal["apenas_formatado", "nao_informado"]
    candidatos: list[Candidate]
    avisos: list[str]
    versoes: dict[str, str]
    cobertura: list[str]


class BatchItem(BaseModel):
    id: str = Field(min_length=1, max_length=150)
    endereco: dict[str, Any]


class BatchInput(BaseModel):
    enderecos: list[BatchItem] = Field(min_length=1, max_length=20)
    max_correspondencias: int = Field(default=10, ge=1, le=10, strict=True)


class WorkerBatchInput(BatchInput):
    """Lote de inferência do consumidor de CSV na AWS."""

    enderecos: list[BatchItem] = Field(min_length=1, max_length=100)


class BatchResult(BaseModel):
    id: str
    resultado: StandardizationResponse | None = None
    erro: str | None = None
