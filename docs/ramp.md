# Rampa de carga da API nacional

Execute da raiz com o ambiente de desenvolvimento e boto3, usando o perfil
AWS com permissão de invocar as URLs IAM em us-east-2. Os comandos atingem
produção e consomem créditos. Execute um ambiente por vez, apenas durante
a janela autorizada do SnapStart. Escolha uma pasta nova a cada ensaio.

```powershell
python -m deployment.ramp --executar hf results/rampa
python -m deployment.ramp --executar lambda results/rampa
python -m deployment.ramp --executar snapstart results/rampa
python -m deployment.ramp_summary results/rampa
```

Cada segundo n recebe n disparos espaçados uniformemente, de 1 a 100, sem
repetição automática em erro. Há até 5.050 POSTs individuais por ambiente.
A sequência percorre ciclicamente as 54 entradas de `deployment/queries.json`
com uma sugestão, municípios exatos e ruas alternadamente exatas e alteradas.
O cliente reaproveita conexões HTTP. Não há aquecimento explícito na série
principal e o estado inicial do provedor não é controlado.

O gerador interrompe os envios ao atingir 200 requisições em voo, 15 s sem
sucesso ou pelo menos 90% de falhas entre 30 ou mais respostas nos últimos
5 s. Aguarda o término das pendentes, com timeout individual de 65 s.
Uma parada preventiva pode ocorrer com a API ainda disponível.

Os CSVs individuais usam ponto decimal, ordem de conclusão e separador
de ponto e vírgula. O consolidado `consultas.csv` usa vírgula decimal e ordem
de envio por ambiente. Para gráficos, use `inicio_s` no eixo horizontal,
`latencia_ms` no vertical, `ambiente` como série e `valido` para separar erros.
O tempo inclui conexão, rede, espera, leitura da resposta e verificação do
JSON. A assinatura AWS antecede a medição. O campo `atraso_ms` mede desvio
do instante planejado e pode ser ligeiramente negativo. `server_timing`
conserva a instrumentação enviada pelo servidor.

Em `por-segundo.csv`, o segundo corresponde à janela **planejada** de envio.
O último segundo pode estar incompleto. Os percentis usam apenas HTTP 200
com candidatos. Para vazão efetiva, conte as respostas válidas pelo campo
`segundo_fim` do arquivo detalhado. O segundo de 100 consultas não mede
a capacidade sustentada. Compare a mesma faixa de carga entre ambientes.

Se houver um teste complementar em `aquecido/lambda.csv` com seu respectivo
JSON, o resumo o separa como `lambda_aquecido`. Para reproduzir essa condição,
envie dez consultas concorrentes ao Lambda convencional antes da nova rampa,
salvando-a na subpasta `aquecido`. As chamadas de preparação não entram nas
métricas. O aquecimento não garante alocação de dez instâncias distintas.

## Repetição do Space e do SnapStart com parada no décimo erro

```powershell
python -m deployment.ramp --executar --dez-erros hf results/rampa/hf-repeat
python -m deployment.ramp --executar --dez-erros snapstart results/rampa/snapstart-repeat
python -m deployment.ramp_summary results/rampa
```

Nesta modalidade, somente dez falhas acumuladas interrompem novos envios
antes do fim da rampa. Contam HTTP diferente de 200, erro de transporte,
timeout individual de 65 s, JSON inválido e ausência de candidatos.
Requisições já iniciadas terminam normalmente e podem elevar o total de
erros acima de dez. O limite do pool passa de 200 para 5.050 conexões para
não enfileirar artificialmente a carga no cliente. A execução original
permanece na pasta principal. O resumo inclui as repetições disponíveis
como `hf_repeticao` e `snapstart_repeticao`. Grava os consolidados em
`snapstart-repeat` quando a repetição do Lambda está disponível e em
`hf-repeat` quando só o Space foi repetido. Compare janelas de mesma
duração, considerando o atraso do gerador e a quantidade de respostas úteis.
