# Revisão manual e resultados para a pré-banca de 19/12/2026

## Trabalho futuro

A pré-banca de 19/12 usa a avaliação sintética. A revisão humana independente
fica para uma etapa posterior. O roteiro abaixo documenta como retomá-la.

### Como revisar

Na raiz do projeto, com o ambiente Python ativo, o pacote instalado e as
dependências de `streamlit-ui/requirements.txt`, execute

```sh
python -m streamlit run scripts/review.py --global.developmentMode false --server.address 127.0.0.1 --server.port 8517
```

Abra [a interface local](http://127.0.0.1:8517). Ela usa a amostra original
em `data/manual-review/queries.jsonl` e o catálogo em `artifacts/pilot/reference.sqlite`.
As consultas à referência são literais após normalização. Nenhum modelo é invocado.

1. Informe o revisor, filtre a cidade e escolha uma tarefa pendente. A referência
   indica a rua de origem. Escreva uma consulta independente, com ou sem erros.
2. Examine bairro, distrito, subdistrito e CEP. Procure outras ruas por trechos.
   Selecione todas as localizações compatíveis, inclusive em casos ambíguos.
   Se uma resposta válida estiver fora da partição de teste, deixe a tarefa
   pendente e documente a necessidade de substituição antes de congelar a amostra.
3. Nas 50 tarefas sem correspondente, verifique grafias alternativas e registre
   a justificativa. O bloqueio de igualdade normalizada sozinho não prova ausência.
4. Confirme e salve antes de trocar de tarefa. O filtro de pendentes avança
   após salvar. Em Revisadas, salvar substitui a anotação anterior. Use uma sessão
   por vez. Faça uma cópia do banco local antes de uma segunda revisão.
5. Exporte as revisadas em JSONL. O arquivo parcial serve para acompanhamento.
   O avaliador final exige 200 consultas de Araçatuba, 150 de Birigui e 150
   de Campinas. Não publique os arquivos. A identificação da amostra no nome
   do banco SQLite depende do conteúdo original, inclusive das quebras de linha.

O objetivo é medir erros formulados por pessoas a partir de referências
sorteadas. Isso não caracteriza uma amostra de tráfego real nem permite estimar
o desempenho manual em todas as UFs. Até 17/12, 0 de 500 revisões confirmadas.

## Validação sintética do piloto

Em 1.900 consultas com correspondente, antes da mudança na busca municipal,
o acerto no primeiro logradouro empatou entre TF-IDF e híbrido. A diferença
de Recall@10 equivale a uma consulta. A evidência não demonstra superioridade
geral do híbrido. Os tempos são locais, apenas para buscas aproximadas.

| Recuperação | Top 1 | Recall@10 de ruas distintas | p95 |
|---|---:|---:|---:|
| TF-IDF | 99,05% | 99,74% | 15,95 ms |
| Embeddings | 96,37% | 97,05% | 36,58 ms |
| Híbrida | 99,05% | 99,79% | 40,60 ms |
| Embeddings com clusters | 94,63% | 95,21% | 29,95 ms |

Fonte local em `docs/results/validation.md`. A revalidação híbrida com busca
municipal híbrida obteve 99,00% de Top 1 e 99,74% de Recall@10.

## Teste sintético nacional

Dos 200 mil exemplos, 29.935 foram reservados ao teste. Os indicadores de
acerto abaixo incluem as falhas de recuperação entre os 29.054 casos com
correspondente. O Brier e o tempo de pontuação usam 5.897.541 pares aproximados.

| Ranqueador | Top 1 rua | Recall@10 | Top 1 localização | Brier | Pontuação dos pares |
|---|---:|---:|---:|---:|---:|
| Regressão logística | 97,12% | 98,86% | 96,98% | 0,000479 | 1,26 s |
| Random forest | 97,09% | 98,86% | 96,98% | 0,000313 | 10,29 s |

A logística atingiu as metas de 90% e 98% neste conjunto. O intervalo de
Wilson de 95% para Top 1 foi de 96,92% a 97,30%. A escolha operacional favoreceu
a velocidade de pontuação. A floresta obteve menor Brier. Não se pode atribuir
à API inteira a diferença de tempo medida na etapa de pontuação.

Com corte de 0,59, 23.512 de 26.018 primeiras sugestões aproximadas ficaram
sem aviso (90,37%). Dessas, 23.194 eram compatíveis (98,65%). Contando todas
as posições, a cobertura foi 11,48% e a precisão 95,68%. O número não foi
validado. Fontes locais em `docs/national-rankers.md` e nos
arquivos locais `results/national-rankers-v2/comparison*.json` e `top1-coverage.json`.

## Latência e limites de comparação

* No ensaio de carga nacional da logística v2 em CPU
  Basic, o p95 foi 435 ms a 5/s por dez minutos e 422 ms a 10/s por um minuto.
  As 3.600 chamadas retornaram HTTP 200. Foi solicitada uma sugestão por consulta.
* Em um [ensaio separado](snapstart.md), a primeira chamada levou 31.734 ms
  no Lambda convencional, 2.646 ms no SnapStart e 3.215 ms no Space. Uma
  observação por configuração não estima p95. O Space podia estar aquecido.
  Fonte local em `results/cnefe-snap-8836209cb0.json`.
* No ensaio local do commit 9827a8b, 20 medições aquecidas por versão e
  entrada, em ordem alternada, produziram respostas iguais. A mediana caiu
  de 170 para 146 ms em “s paulo”, de 94 para 70 ms em “rio jneiro” e de
  103 para 78 ms em “curtiba”. O controle “Sao Paulo” ficou em 104 ms.
  Fonte local em `results/reuse-9827a8b.json`. Falta medir em produção.
* A [pré-carga municipal](cache-trials.md) atingiu o limite de memória em uma
  variante. Os ensaios síncronos não medem o tempo de conclusão da fila SQS.
