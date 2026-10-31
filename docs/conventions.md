# Convenções de nomes

O projeto usa inglês nas interfaces de desenvolvimento: pacote `address_standardizer`, módulos, classes, funções, variáveis, testes, comandos de terminal, opções e variáveis de ambiente. Comentários, docstrings, documentação e mensagens para o pesquisador permanecem em português.

Exemplos: `SearchEngine`, `Retriever`, `AddressInput`, `StandardizationResponse`, `build_embeddings`, `prepare_reference`, `select_threshold`, `verify_manifest`. Módulos seguem `snake_case`; classes seguem `PascalCase`; constantes seguem `UPPER_SNAKE_CASE`.

As pastas de trabalho são `src/`, `tests/`, `scripts/`, `docs/`, `data/`, `artifacts/` e `results/`. Os arquivos técnicos incluem `manifest.json`, `reference.sqlite`, `catalog.parquet`, `ranker-hybrid.joblib`, `requirements-dev.lock` e `.env.example`.

Permanecem em português por serem contratos de dados, e não convenções de implementação:

- Campos HTTP e atributos dos modelos que espelham o contrato: `municipio`, `logradouro`, `bairro`, `numero`, `candidatos` e os estados de correspondência. O endpoint continua `POST /v1/padronizar`.
- Nomes e códigos oficiais de arquivos/colunas do IBGE, sem alteração dos ZIPs ou XLS originais.
- Chaves dos metadados persistidos e rótulos de partição da versão 1. As consultas sintéticas conservam `particao: treino/validacao/calibracao/teste`, mas ficam nos arquivos `train.jsonl`, `validation.jsonl`, `calibration.jsonl` e `test.jsonl`.

A migração de nomes reaproveitou a referência e os coeficientes existentes. Os hashes afetados por mudança de caminhos/metadados foram atualizados; o registro local está em `results/naming-migration.json`. As respostas de 12 consultas reais foram comparadas antes/depois, sem diferenças nos candidatos, scores, probabilidades ou número formatado.

Identificadores de publicação: Space `thiagoparra/padronizador-enderecos-cnefe`; GitHub `padronizador-enderecos-cnefe`; dataset `thiagoparra/padronizador-enderecos-cnefe-artifacts`. Esses nomes estão preparados localmente; não significam que repositórios remotos já foram criados.
