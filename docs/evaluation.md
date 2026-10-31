# Protocolo de avaliação

## Unidade de decisão

Uma sugestão é compatível com os campos comparáveis informados. Não é confirmação do número, do imóvel ou de uma entrega. Uma consulta pode aceitar várias localizações e várias grafias de referência; probabilidades individuais não somam necessariamente 1. Regras exatas têm evidência determinística e não recebem probabilidade artificial.

## Partições e prevenção de vazamento

A família é o SHA256 do texto completo do logradouro normalizado, independentemente do município. O hash define treino/validação/calibração/teste nas proporções aproximadas 60/15/10/15, antes de criar variações. O catálogo consultável permanece completo: indexar as referências é permitido; usar rótulos do teste no ajuste não é.

Essa definição evita vazamento entre variações da mesma string, mas não garante que nomes semanticamente aparentados (por exemplo, títulos diferentes para a mesma pessoa) fiquem juntos. Essa é uma limitação a declarar no TCC. A amostra sintética também contém negativos fictícios fáceis; seu desempenho não representa sozinho nomes plausíveis ausentes do catálogo.

A referência é mantida em sua grafia original. A rotina de corrupção inclui abreviação, omissão, inserção, exclusão, duplicação, transposição, teclado, fonética e combinações. Quando uma operação não se aplica, o gerador usa uma corrupção alternativa; a categoria registra a intenção da operação, não um diagnóstico linguístico perfeito. Casos exatos e normalizados também são medidos.

## Ranqueamento e calibração

Regressão logística sobre 16 atributos: edição de município/logradouro/nome, Jaro-Winkler, tokens, TF-IDF, cosseno de embedding, fonética, expansão de abreviação, presença e concordância de bairro/CEP, compatibilidade de tipo/título. `StandardScaler` é ajustado somente no treino. O ranqueador balanceia classes; o calibrador logístico usa todos os pares recuperados na partição de calibração, sem balanceamento ou amostragem de negativos. A calibração deve preservar a ordem (coeficiente positivo).

O limiar de aviso é escolhido exclusivamente na validação, considerando **todos os candidatos aproximados efetivamente devolvidos**, inclusive consultas sem resposta. Há piso de probabilidade 0,5 e exigência de pelo menos 30 famílias aceitas. Tanto o limite inferior de Wilson quanto o de bootstrap por família devem alcançar 95% de precisão. Se não houver evidência suficiente, todo aproximado conserva o aviso. Isso é evidência na distribuição de validação; a verificação em consultas humanas permanece necessária.

## Métricas

- Top1 do logradouro: primeiro nome distinto pertence ao conjunto aceitável.
- Recall@10: presença de ao menos um logradouro aceitável entre os dez nomes distintos; equivalente a sucesso@10 quando há alternativas aceitáveis.
- Recuperação: presença de resposta aceitável no conjunto recuperado antes de limitar a lista pública.
- Top1 da localização e acerto entre os dez candidatos **realmente devolvidos**.
- Precisão das sugestões sem aviso, quantidade e tratamento dos casos sem correspondente.
- Brier e curva de confiabilidade dos pares aproximados; a forte presença de negativos pode tornar Brier baixo sem boa qualidade do top1.
- Latência local por caminho exato/aproximado, RSS do processo e carga HTTP separada.

Os relatórios incluem contagens, Wilson 95% e bootstrap de famílias (500 reamostragens, semente 42). Resultados sintéticos e manuais ficam separados. Metas de 90% top1 e 98% Recall@10 se aplicam aos casos com correspondente. Desvios devem ser relatados, sem ajuste com o teste final.

## Revisão manual: 500 tarefas

O arquivo `data/manual-review/queries.jsonl` contém **tarefas pendentes**, 200 de Araçatuba, 150 de Birigui e 150 de Campinas. Nenhuma linha foi declarada revisada automaticamente. As referências foram sorteadas de famílias reservadas ao teste; as consultas serão escritas por uma pessoa, independentemente do gerador sintético.

1. Abra uma linha JSON e examine `referencia_para_revisao`; formule uma consulta plausível em `entrada`, sem usar o gerador nem as respostas do sistema como rótulo.
2. Varie tipos de erro; inclua omissão de título, abreviações ambíguas, homônimos, localidade ausente e evidências divergentes. A quota é conferida pela cidade da referência sorteada; a entrada pode conter erro no nome do município.
3. Para tarefas `sem_correspondente`, escreva uma rua plausível ausente da referência e confira a ausência diretamente no catálogo. Mantenha as duas listas aceitáveis vazias. Não crie apenas uma corrupção de uma rua existente.
4. Nos positivos, preencha **todos** os `logradouros_aceitaveis` e `localizacoes_aceitaveis`. Sem bairro/CEP que diferenciem locais, aceite todos os contextos compatíveis. IDs são internos, encontrados no SQLite/Parquet; não são `COD_UNICO_ENDERECO`.
5. Registre `tipo_erro`, `anotador`, `observacoes` e somente então `revisado: true`. Preserve o identificador da tarefa e a família reservada. Se uma ambiguidade envolver família de treino, substitua a tarefa por outra de teste e documente a decisão.
6. Uma segunda pessoa deve conferir ambiguidades e negativos quando possível. Não corrija rótulos olhando a saída do modelo depois do congelamento sem registrar a revisão metodológica.

Consulta SQL útil para investigar a referência, sem chamar o modelo:

```sql
SELECT r.id AS logradouro_id, r.texto, l.id AS localizacao_id,
       l.distrito, l.subdistrito, l.bairro
FROM logradouros r JOIN localizacoes l ON l.logradouro_id = r.id
WHERE r.codigo_municipio = '3502804' AND r.chave LIKE '%BRASIL%'
ORDER BY r.id, l.id;
```

O avaliador rejeita tarefas não revisadas, IDs inexistentes, localizações que não pertencem às ruas rotuladas e famílias fora do teste. A revisão humana é uma entrega do pesquisador; o código não substitui essa etapa.
