---
title: Padronizador Enderecos CNEFE
emoji: 🏘️
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
---

# Padronizador Enderecos CNEFE

[Interface Streamlit](https://thiagoparra-padronizador-enderecos-cnefe-ui.hf.space/) · [API nacional](https://thiagoparra-padronizador-enderecos-cnefe-br-hibrido.hf.space/docs) · [Roteiro da pré-banca](docs/prebanca.md)

A API pública cobre 5.570 municípios da DTB 2022 nas 27 UFs. A busca aproximada combina TF-IDF e embeddings MiniLM para município e logradouro. Uma regressão logística calibrada ordena as sugestões. No [teste sintético nacional](docs/manual-review.md#teste-sintético-nacional), o primeiro logradouro foi correto em 97,12% dos casos com correspondente conhecido e o Recall@10 de logradouros distintos atingiu 98,86%. A revisão humana independente fica para trabalho futuro.

Projeto de TCC do MBA em Machine Learning in Production da UFSCar. API FastAPI que procura **UF → município → logradouro** no CNEFE 2022, com a DTB 2022 para nomes territoriais. A versão piloto cobre **Araçatuba, Birigui e Campinas**. A pré-banca está prevista para **19/12/2026**.

Número e complemento são opcionais. A API remove zeros iniciais, elimina espaços excedentes e converte letras para maiúsculas. Esses campos não participam da busca. A API não verifica imóveis, entregabilidade ou existência do endereço completo. Aproximações são sugestões; nenhuma correção é confirmada automaticamente. A grafia devolvida é a da referência, inclusive suas inconsistências.

## Implantação nacional

A mesma aplicação atende ao Hugging Face e ao perfil AWS Lambda. O Streamlit
mantém o Hugging Face aberto e permite à banca comparar resultados individuais
e lotes com o Lambda em Ohio mediante senha. Consulte o [registro de verificação](docs/prebanca.md)
e a [versão fixada dos artefatos](deployment/release.json).

## Executar o piloto local de três municípios

Prepare o ambiente e os [artefatos do piloto](docs/reproducibility.md) em `artifacts/pilot` antes de iniciar. No PowerShell:

```powershell
.\.venv\Scripts\cnefe.exe serve
```

Abra **http://127.0.0.1:7860/docs**. O comando usa a estratégia de `selection.json`, quando disponível; na ausência dela, usa o baseline TF-IDF. Para escolher explicitamente: `serve --strategy hybrid`.

```powershell
$query = @{uf='SP'; municipio='Araçatuba'; logradouro='R. Brasil'; numero=' 001 a '}
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:7860/v1/padronizar -ContentType 'application/json; charset=utf-8' -Body ([System.Text.Encoding]::UTF8.GetBytes(($query | ConvertTo-Json)))
```

Entrada obrigatória: `uf`, `municipio`, `logradouro`. Os campos opcionais são `bairro`, `numero`, `complemento`, `cep` (textos) e `max_correspondencias` (inteiro de 1 a 10, padrão 10). A API usa o CEP com oito dígitos ou no formato `00000-000`. Quando recebe um CEP inválido, realiza a consulta sem ele e inclui `cep_invalido_ignorado` em `avisos`, inclusive no resultado individual de um lote. CEP vazio, nulo ou omitido é considerado ausente sem aviso. Campos extras são rejeitados.

Cada candidato traz componentes do logradouro, município, distrito, subdistrito, localidade, evidências, score de ordenação e probabilidade calibrada quando houver modelo aproximado. Regras exatas têm `probabilidade: null`. O score exato serve apenas ao desempate por bairro/CEP; ele não é probabilidade. Mais de uma localização pode ser válida.

## Instalação nova

Python 3.12 é o ambiente validado. Instalação de desenvolvimento:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock
.\.venv\Scripts\python.exe -m pip install --no-deps -e .
.\.venv\Scripts\python.exe -m pytest -q
```

As versões resolvidas estão nos arquivos `requirements-*.lock`. O lock completo descreve o ambiente Windows de desenvolvimento; o Docker instala PyTorch CPU separadamente. A API nacional está publicada no Hugging Face em CPU Basic.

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
- [Indicadores sintéticos do piloto e da versão nacional](docs/manual-review.md)
- [Contrato OpenAPI](docs/openapi.json)
- [Experimentos registrados no MLflow](docs/mlflow.md)

O lote síncrono aceita até 20 endereços. Para arquivos maiores, o Streamlit oferece CSV assíncrono na AWS com acesso restrito, até 1.000 endereços e 1 MiB. O processamento usa lotes internos de até 100.
