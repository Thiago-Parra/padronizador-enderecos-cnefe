# Versão da pré-banca de 19/12/2026

O código publicado em 17/12 corresponde ao commit `e7655f7744a80eb7c435db23545bc2dc7bdd55f1`.
A tag `v1.0.0-prebanca` inclui também este registro. A única mudança de inferência
desde a versão anterior foi reutilizar o vetor da rua dentro da consulta.
Continuam sendo pesquisados até três municípios. A revisão humana fica como
trabalho futuro. Os [indicadores de acerto](manual-review.md) são sintéticos.

## Identificação dos artefatos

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

## Verificação em produção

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
