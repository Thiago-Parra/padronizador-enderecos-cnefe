# Artefatos do piloto CNEFE

Referência agregada do CNEFE 2022 e nomes territoriais da DTB 2022, fornecidos pelo IBGE. Cobertura: Araçatuba (3502804), Birigui (3506508) e Campinas (3509502), São Paulo. Fontes locais e seus SHA256 constam de `manifest.json`.

A base tem granularidade de logradouro e localização. Não contém números, modificadores, complementos ou o identificador original de endereço do CNEFE. A API não comprova existência de imóveis nem entregabilidade. A referência de 2022 pode estar desatualizada e conter grafias inconsistentes; o projeto preserva essas grafias.

O encoder pré-treinado vem de [Sentence Transformers: paraphrase-multilingual-MiniLM-L12-v2](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2), revisão `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`. O modelo declara licença Apache 2.0; a cópia correspondente está em `LICENSE-encoder.txt` no pacote de artefatos. Os pesos não foram ajustados pelo projeto. Vetores foram normalizados em L2.

Os ranqueadores e calibradores foram ajustados sobre pares sintéticos separados por famílias. Consulte `model-*.json`, os relatórios de validação e a documentação científica do código. Probabilidades são compatibilidade com campos comparáveis informados, condicionada à referência e ao processo de recuperação. A avaliação manual final ainda depende da revisão humana das 500 tarefas.

Os arquivos joblib devem ser usados somente com procedência e integridade verificadas. Fixe o commit do dataset e o SHA256 do manifesto na configuração da API. Os IDs internos são hashes técnicos, sem caráter oficial.

Esta publicação é um trabalho acadêmico e não constitui serviço oficial do IBGE.
