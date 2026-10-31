---
title: Padronizador de endereços CNEFE
emoji: 🏘️
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
---

# Padronizador de endereços brasileiros — CNEFE

Projeto de TCC do MBA em Machine Learning in Production da UFSCar. API FastAPI que procura **UF → município → logradouro** no CNEFE 2022, com a DTB 2022 para nomes territoriais. A versão piloto cobre **Araçatuba, Birigui e Campinas**. Prazo de pré-banca: **12/12/2026**.

O número é opcional e apenas formatado. A API não verifica imóveis, entregabilidade ou existência do endereço completo. Aproximações são sugestões; nenhuma correção é confirmada automaticamente. A grafia devolvida é a da referência, inclusive suas inconsistências.

## Executar nesta máquina

O ambiente `.venv` e os artefatos em `artifacts/pilot` foram preparados localmente. No PowerShell:

```powershell
.\.venv\Scripts\cnefe.exe serve
```

Abra **http://127.0.0.1:7860/docs**. O comando usa a estratégia de `selection.json`, quando disponível; na ausência dela, usa o baseline TF-IDF. Para escolher explicitamente: `serve --strategy hybrid`.

```powershell
$query = @{uf='SP'; municipio='Araçatuba'; logradouro='R. Brasil'; numero=' 001 a '}
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:7860/v1/padronizar -ContentType 'application/json; charset=utf-8' -Body ([System.Text.Encoding]::UTF8.GetBytes(($query | ConvertTo-Json)))
```

Entrada obrigatória: `uf`, `municipio`, `logradouro`. Entrada opcional: `bairro`, `numero`, `cep`. Número e CEP são **strings**. CEP aceita oito dígitos ou `00000-000`. Campos extras são rejeitados.

Cada candidato traz componentes do logradouro, município, distrito, subdistrito, localidade, evidências, score de ordenação e probabilidade calibrada quando houver modelo aproximado. Regras exatas têm `probabilidade: null`. O score exato serve apenas ao desempate por bairro/CEP; ele não é probabilidade. Mais de uma localização pode ser válida.

## Instalação nova

Python 3.12 é o ambiente validado. Instalação de desenvolvimento:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
.\.venv\Scripts\python.exe -m pytest -q
```

As versões resolvidas estão nos arquivos `requirements-*.lock`. O lock completo descreve o ambiente Windows de desenvolvimento; o Docker instala PyTorch CPU separadamente. O build Linux e a execução HTTP com os artefatos reais foram validados localmente; a implantação no Hugging Face permanece pendente.

## Organização

| Caminho | Responsabilidade |
|---|---|
| `src/address_standardizer/data.py` | ZIP em blocos, DTB, agregação, Parquet e SQLite |
| `normalization.py`, `config/` | Igualdade conservadora, domínios e abreviações versionadas |
| `retrieval.py`, `search.py` | TF-IDF, MiniLM, união híbrida, clusters e busca hierárquica |
| `features.py`, `modeling.py` | Pares, regressão logística, calibração, seleção e congelamento |
| `datasets.py`, `evaluation.py` | Famílias independentes, erros sintéticos e métricas |
| `schemas.py`, `api.py` | Contrato HTTP, saúde, prontidão e métricas |
| `load_testing.py`, `deployment.py` | Carga HTTP e pacote revisável para publicação |
| `tests/` | Testes offline com ZIP sintético e DTB controlada |
| `docs/` | Reprodução, avaliação, operação e criação do Space |

Os ZIPs, XLS, ambiente virtual, amostras, artefatos e MLflow são ignorados pelo Git. O código nunca extrai a base de São Paulo inteira para CSV em disco. Identificadores internos determinísticos servem à rastreabilidade; não são identificadores oficiais nem aparecem na resposta pública.

## Reprodução e publicação

- [Etapas de dados, modelos e experimentos](docs/reproducibility.md)
- [Protocolo científico e revisão das 500 consultas](docs/evaluation.md)
- [Criação do Space no Hugging Face e repositório no GitHub](docs/hugging-face.md)
- [Operação, carga e diagnóstico de GPU](docs/operations.md)
- [Marcos e pendências da pré-banca](docs/milestones.md)
- [Convenções de nomes e compatibilidade](docs/conventions.md)
- [Resultados da validação sintética](docs/results/validation.md)
- [Estado da implementação e verificação local](docs/results/implementation.md)

Os resultados sintéticos não substituem a avaliação humana. A aceitação pública de 1.000 ms deve ser medida no Space, a partir de outro computador, com a API pronta.
