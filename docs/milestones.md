# Marcos da pré-banca de 19/12/2026

O [roteiro e a verificação atualizados](prebanca.md) substituem o cronograma
original abaixo. A avaliação desta etapa é sintética. A revisão humana foi
transferida para trabalho futuro.

## Planejamento original

| Prazo em 2026 | Entrega verificável |
|---|---|
| 07/11 | Contrato, Araçatuba e protocolo de avaliação |
| 14/11 | Busca exata, baseline e primeira implantação pública |
| 21/11 | Três municípios, MiniLM, híbrida e clusters |
| 28/11 | Ranqueamento, calibração e 500 consultas revisadas |
| 05/12 | Congelamento, avaliação final e carga pública |
| 11/12 | Ensaio da apresentação e alternativa local |
| 12/12 | Pré-banca |

## Pendências registradas durante o piloto

- **Pesquisador:** revisar as 500 consultas, resolver ambiguidades e registrar anotações.
- **Validação no ambiente final:** medir a retomada após suspensão. A API foi publicada em CPU Basic e passou pelo ensaio público sustentado com p95 de 229 ms. Os relatórios brutos ficam em `results/hf-*.json`.
- **Outra máquina:** verificar a GTX 1070 Ti antes de fixar um ambiente CUDA.
- **Entrega acadêmica:** revisar o protocolo com o orientador, congelar a versão escolhida, executar o teste final uma vez, escrever a análise e preparar a apresentação.

As métricas de validação sintética servem à escolha técnica. Não antecipam o resultado manual nem certificam a meta de latência no Hugging Face.
