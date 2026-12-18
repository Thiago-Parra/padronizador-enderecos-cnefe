# Versão da pré-banca de 19/12/2026

## Roteiro de demonstração

1. Abra a [interface](https://thiagoparra-padronizador-enderecos-cnefe-ui.hf.space/)
   e confira a [prontidão nacional](https://thiagoparra-padronizador-enderecos-cnefe-br-hibrido.hf.space/prontidao).
   Verifique as 27 UFs. Use o Hugging Face para a demonstração principal.
2. Consulte **SP / Araçatuba / RUA BRASIL** com número `001 b` e complemento
   `000 bloco  b`. Mostre a regra exata, as localizações e a formatação
   para `1 B` e `BLOCO B`. A base não valida imóvel, número ou complemento.
3. Consulte **RJ / rio jneiro / r s paulo** com CEP `123`. Mostre o aviso
   de CEP ignorado e abra os detalhes da recuperação. Explique a busca
   por até três municípios e a ordenação das sugestões pela regressão logística.
   A probabilidade indica compatibilidade e pode haver várias respostas válidas.
4. Se o acesso AWS estiver disponível, compare a mesma entrada nos dois ambientes.
   Distinga o tempo dentro da API do tempo observado pelo Streamlit. A diferença
   inclui rede e infraestrutura. Uma chamada isolada não estima o p95.
5. Se a interface falhar, use o [Swagger da API nacional](https://thiagoparra-padronizador-enderecos-cnefe-br-hibrido.hf.space/docs).
   Sem internet, inicie previamente `.\.venv\Scripts\cnefe.exe serve` na máquina
   com `artifacts/pilot` preparado. Use [Swagger local](http://127.0.0.1:7860/docs)
   com Araçatuba e compare `RUA BRASIL` e `R. Brasil`. O piloto usa outro
   ranqueador e cobre apenas Araçatuba, Birigui e Campinas.

## Conferência de 18/12/2026

O [Space da API](https://huggingface.co/spaces/thiagoparra/padronizador-enderecos-cnefe-br-hibrido/commit/a18ed7a57c196ca19de1de789e6c26c230ecb5de),
o Lambda convencional e o SnapStart (alias `live`, versão 5) passaram na
verificação de prontidão, consulta individual e lote de três entradas de
[`deployment/check.py`](../deployment/check.py). O desvio máximo nos scores
foi inferior a 0,000001. O [Space da interface](https://huggingface.co/spaces/thiagoparra/padronizador-enderecos-cnefe-ui/commit/c1fe52f976c0f951645e6fd3286dbfed5920e1c1)
estava ativo. Essas verificações não repetem o ensaio de carga nem o fluxo assíncrono.

Ao discutir os [resultados nacionais](manual-review.md#teste-sintético-nacional),
use 29.054 consultas sintéticas com correspondente conhecido para Top 1 e
Recall@10. A precisão de 98,65% no corte de 0,59 diz respeito às primeiras
sugestões aproximadas sem aviso. A cobertura nesse recorte foi de 90,37%.
O piloto empatou em Top 1 entre TF-IDF e híbrido. A comparação nacional
entre ranqueadores não demonstra superioridade da recuperação híbrida.

## Registro histórico de 17/12/2026

O código publicado em 17/12 corresponde ao commit `e7655f7744a80eb7c435db23545bc2dc7bdd55f1`.
A tag `v1.0.0-prebanca` inclui também este registro. A única mudança de inferência
desde a versão anterior foi reutilizar o vetor da rua dentro da consulta.
Continuam sendo pesquisados até três municípios. A revisão humana fica como
trabalho futuro. Os [indicadores de acerto](manual-review.md) são sintéticos.

### Identificação dos artefatos em 17/12

* [Manifesto nacional](../deployment/release.json) com hashes estaduais e do encoder,
  revisão `19d579e69173f7f071b603c4f37cd1e97dcc79f4` do pacote CNEFE e DTB 2022.
* MiniLM multilíngue `paraphrase-multilingual-MiniLM-L12-v2`,
  revisão `e8f8c211226b894fcb81acc59f3b34ba3efd5f42`.
* Regressão logística calibrada `logistica-nacional-123d835fa9e9-f35`, corte 0,59,
  SHA-256 `e4146afd5e2e2b84a6662bfb194bfb4914a3c5b85504d86a006f848b0c8437e7`.
  MLflow local em `cnefe-nacional`, execução `dc03cb1ea9d14f05a6a33fb567c4aff6`.
* Dependências em [produção](../requirements-runtime.lock) e [desenvolvimento](../requirements-dev.lock).
* [Space CPU Basic](https://huggingface.co/spaces/thiagoparra/padronizador-enderecos-cnefe-br-hibrido/commit/9b665e9879eea3f8de68941481ecb4bb192e5577).
  [Publicação](https://github.com/Thiago-Parra/padronizador-enderecos-cnefe/actions/runs/49974621519).
* [Lambda convencional](https://github.com/Thiago-Parra/padronizador-enderecos-cnefe/actions/runs/49974624197)
  em us-east-2, imagem D com digest
  `sha256:b8d201f84134988d7d9e2597e5a662ddeb062f5fd273138c8a79fceb7ceeecaa`.
* SnapStart, versão 2 do alias `live`, imagem
  `sha256:ad4a0235bdfaafe3e3eba1cc47ac1c8ea2c136ce2570e661eb8db3097b2baad8`.
  A versão 1 foi excluída. A interface e o consumidor voltam à função convencional
  em 21/12 às 00h de Brasília. A [exclusão da pilha](snapstart.md) está agendada
  para 00h05. Confirmar a execução após esse horário.

### Verificação em produção em 17/12

Tempos em ms no cliente local, incluindo rede. Cada célula mostra as três
chamadas sequenciais em ordem, arredondadas. Os ambientes foram medidos
separadamente, com conexões HTTP independentes e o limite padrão de dez.
As quatro primeiras linhas usam Araçatuba ou Aracatuuba, RUA BRASIL ou
r s paulo. A classificação considera a primeira sugestão.

| Município e rua em SP | Hugging Face | Lambda convencional | SnapStart |
|---|---|---|---|
| Exatos | 570 / 562 / 659 | 31732 / 650 / 685 | 2481 / 669 / 661 |
| Exato e aproximada | 744 / 645 / 668 | 868 / 797 / 732 | 895 / 731 / 730 |
| Aproximado e exata | 699 / 681 / 679 | 2599 / 766 / 755 | 2741 / 808 / 763 |
| Ambos aproximados | 816 / 722 / 755 | 915 / 799 / 843 | 916 / 832 / 836 |
| s paulo e r s paulo | 856 / 798 / 834 | 2198 / 900 / 912 | 1849 / 949 / 913 |

As 15 respostas de cada variante AWS preservaram candidatos e ordem do
Space. Diferença máxima de score de 3,77 × 10⁻⁸. Na [amostra nacional](../deployment/queries.json)
de 54 entradas, 28 resultados do SnapStart coincidiram exatamente com o Space
após separar as versões. A diferença máxima foi 3,56 × 10⁻⁷, abaixo da
tolerância de 10⁻⁶. O CSV sintético via SQS retornou 21 resultados em dois
lotes, com ordem e número formatado preservados.

A primeira chamada observada não garante ambiente frio. As primeiras leituras
continuam sujeitas a picos. Estas medições não isolam o efeito do MiniLM nem
substituem o teste sustentado de p95. Os [testes anteriores](manual-review.md)
documentam outras versões e condições.
