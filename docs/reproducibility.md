# Reprodução do piloto de três municípios

Para a versão nacional, consulte o [roteiro da pré-banca](prebanca.md),
o [manifesto de produção](../deployment/release.json) e os
[resultados nacionais](manual-review.md#teste-sintético-nacional).

Execute os comandos na raiz. Substitua `cnefe` por `.\.venv\Scripts\cnefe.exe` no PowerShell sem ambiente ativado. Crie uma pasta nova ao refazer a preparação ou alterar a referência; não sobrescreva a versão congelada.

## Dados e índices

```powershell
cnefe prepare --root . --artifacts artifacts/pilot-v2 --municipalities 3502804 3506508 3509502
cnefe index --artifacts artifacts/pilot-v2
cnefe embeddings --artifacts artifacts/pilot-v2 --device cpu
cnefe clusters --artifacts artifacts/pilot-v2
cnefe verify --artifacts artifacts/pilot-v2
```

A preparação precisa dos ZIPs das UFs selecionadas e dos três XLS da DTB em `DTB_2022`. A configuração pode receber outros códigos, sem alterar o programa. O relatório `quality.json` registra vazios, descartes e vínculos territoriais ausentes. Contadores territoriais são calculados sobre linhas distintas por bloco e têm essa unidade explícita no nome. `00` de subdistrito indica ausência de subdivisão, sem inventar um nome.

A agregação usa município, componentes originais do logradouro, códigos de distrito/subdistrito e localidade original. As diferenças de número, modificador e complemento desaparecem. Cada localização conserva o conjunto de CEPs observados. SQLite usa chaves estrangeiras; índices e Parquet seguem a mesma ordenação por ID. A API carrega o recorte SQLite em memória, adequado ao piloto. Uma expansão nacional exigirá particionar o carregamento por UF/município e repetir os testes de memória.

O encoder é `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, revisão `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`, vetores de 384 dimensões normalizados em L2. Textos iguais reutilizam o vetor. O download ocorre na preparação; o serviço carrega o encoder local, sem resolver `main` na inicialização.

## Experimentos

```powershell
cnefe generate-samples --output data/synthetic-v1 --families 3000 --variations 4
cnefe manual-review --output data/manual-review/queries.jsonl
cnefe select-clusters --samples data/synthetic-v1 --output results/experiments/clusters.json
cnefe train --samples data/synthetic-v1 --strategy tfidf
cnefe train --samples data/synthetic-v1 --strategy embeddings
cnefe train --samples data/synthetic-v1 --strategy hybrid
cnefe train --samples data/synthetic-v1 --strategy clusters
.\.venv\Scripts\python.exe scripts/revalidate_experiments.py
cnefe select
```

Os comandos acima usam `artifacts/pilot` por padrão. Passe `--artifacts` em **todos** eles para outra versão. A busca de clusters testa k=8/16/32/64 e 1/2/4 sondagens, escolhendo recuperação, top1 e latência na validação. A comparação final das quatro estratégias usa top1, Recall@10 e memória, respeitando p95 local ≤1.000 ms e RSS ≤12 GB. Esse filtro local não substitui a carga pública.

O TF-IDF usa n-gramas de caracteres de 3 a 5 para logradouros e de 2 a 4 para municípios. Na estratégia híbrida, a busca aproximada combina TF-IDF e MiniLM por fusão de posições recíprocas (RRF). Preserva até três municípios da UF e até 100 logradouros por município antes de expandir as localizações. No baseline TF-IDF, a similaridade de embedding fica em zero.

MLflow registra parâmetros, hashes, métricas e relatórios em SQLite local (`mlflow.db`) e artefatos locais. Não é um serviço remoto:

```powershell
.\.venv\Scripts\mlflow.exe ui --backend-store-uri sqlite:///mlflow.db --host 127.0.0.1 --port 5000
```

## Congelamento e teste final

Conclua a seleção e a revisão manual antes do marco de congelamento. Não use erros do teste final para alterar esta versão:

```powershell
cnefe freeze
cnefe evaluate --strategy SELECTED_STRATEGY --queries data/synthetic-v1/test.jsonl --output results/test-synthetic.json
cnefe evaluate --strategy SELECTED_STRATEGY --queries data/manual-review/queries.jsonl --output results/test-manual.json
```

`evaluate` recusa teste final sem congelamento, artefatos alterados, estratégia diferente da congelada e revisão manual incompleta. `train`, `index`, `embeddings`, `clusters` e seleção recusam modificar uma pasta congelada. Os relatórios de avaliação não sobrescrevem arquivos existentes. A revalidação usa os coeficientes já ajustados, executa cada estratégia em processo isolado e recalcula apenas o limiar na validação; os relatórios anteriores são preservados em `results/experiments/history` e no MLflow.

## Rastreabilidade

`manifest.json` inclui versão do código, fontes e SHA256 dos arquivos. Cada treinamento registra a referência e o manifesto das amostras. Mantenha esses arquivos, os JSON de métricas, os locks e o commit Git usados no relatório do TCC. Artefatos joblib são código serializado: carregue apenas os produzidos pelo projeto; a integridade remota é conferida antes de desserializar.
