# Lotes assíncronos privados

A pilha independente `cnefe-batches` em `us-east-2` recebe mensagens FIFO e chama
`cnefe-national-api` por IAM. Cada invocação do consumidor aguarda o Lambda
nacional. Ambos ocupam concorrência regional e consomem créditos. A configuração
não altera os endpoints, a imagem nacional nem os Spaces.

## CSV assíncrono

Em AWS Lambda no Streamlit, autentique-se com a senha da banca e escolha
**CSV assíncrono**. Envie até 1.000 endereços em UTF-8 (1 MiB). Guarde a chave
privada antes de fechar a página. Use Atualizar andamento ou Retomar um trabalho.
O acesso expira em 24 horas e o link de download em até 5 minutos. O S3 tem
regra de expiração em dois dias. A exclusão física pelo ciclo de vida e pelo
TTL do DynamoDB ocorre em segundo plano.

A URL IAM é a saída JobsEndpoint da pilha, configurada em CNEFE_JOBS_URL.
Use o cliente assinado job_request em streamlit-ui/providers.py. Gere uma
chave aleatória com secrets.token_hex(32) por trabalho e mantenha-a privada.
As três rotas exigem assinatura SigV4 e o cabeçalho X-Job-Key.

| Método | Caminho | Contrato |
|---|---|---|
| POST | `/v1/jobs` | CSV bruto, X-Max-Correspondencias entre 1 e 10. Retorna 202, job_id e total |
| GET | `/v1/jobs/{job_id}` | status, total, processados, falhas, expires em segundos Unix |
| GET | `/v1/jobs/{job_id}/resultado` | URL temporária do CSV ou 409 durante o processamento |

Exemplo de entrada com separador ponto e vírgula ou vírgula

```csv
id;uf;municipio;logradouro;numero;bairro;cep
001;SP;Araçatuba;r s paulo;001 b;;
002;PR;curtiba;r das flores;;;
```

O serviço guarda o CSV no S3 e envia referências à fila em blocos de 100.
Cada bloco usa uma chamada à rota AWS `/internal/csv` da função de inferência.
Atualize a função convencional e o alias SnapStart ativo antes da fila.
Arquivos antigos mantêm a divisão em blocos de 20. A rota síncrona continua
limitada a 20. O limite de correspondências vale por endereço.
Quatro grupos FIFO compartilhados distribuem os blocos em rodízio. O gatilho
limita o consumo a quatro execuções simultâneas. Cada consumidor aguarda uma
inferência, totalizando até oito execuções regionais para esse fluxo. A cota
de dez deixa margem de duas execuções, sem reserva exclusiva.
O consumidor registra cada bloco uma vez no DynamoDB, consolida pela ordem
original e preserva uma linha para cada erro ou ausência de resultados.
Repita um envio interrompido com o mesmo arquivo, limite e chave. Uma chave
diferente inicia outro trabalho. O resultado pode incluir mais de uma linha
por entrada. A versão do motor é a ativa ao processar cada bloco.

## Operação no PowerShell para o cliente FIFO original

Use o ambiente do projeto com o pacote instalado em modo editável, boto3
e o perfil AWS autorizado. Nesta máquina, o SDK também está em `.cache/aws-client`.

```powershell
$env:AWS_PROFILE = 'cnefe'
$env:AWS_REGION = 'us-east-2'
$env:PYTHONPATH = '.cache/aws-client;src'
.\.venv\Scripts\python.exe deployment/sqs/client.py enviar deployment/sqs/example.json
.\.venv\Scripts\python.exe deployment/sqs/client.py status
.\.venv\Scripts\python.exe deployment/sqs/client.py coletar
```

O envio aceita o JSON de /v1/padronizar/lote com até 20 itens e envelope
de até 64 KiB. Anote o UUID exibido. Para repetir o mesmo envio após falha
de comunicação use `--job UUID`. A deduplicação FIFO é temporária, por isso
mantenha um identificador único por trabalho. Não há garantia de execução única.

O status mostra contagens aproximadas. Use um único coletor confiável para
todos os trabalhos. Cada coleta espera até 20 segundos e salva o próximo
resultado em `results/sqs/<UUID>.json` antes de confirmar a mensagem. Repita
se necessário. O arquivo local permanece até ser excluído. Não há isolamento
entre usuários nem consulta remota por UUID. Use dados sintéticos na demonstração.

As filas privadas usam criptografia gerenciada pelo SQS. Entrada e saída
retêm mensagens por até 24 horas. Uma falha técnica pode bloquear o respectivo grupo
de entrada pelo tempo de invisibilidade de 30 minutos. Após três recebimentos
sem sucesso, o SQS encaminha a mensagem à fila de falhas, com retenção de
72 horas. Erros por endereço seguem no resultado do lote. Não há reenvio
automático a partir da fila de falhas.

## Implantação independente

Em uma conta nova, após implantar a API nacional, execute `python deployment/sqs/bootstrap.py`
uma vez para criar as duas funções IAM. Em seguida execute `python deployment/sqs/jobs_iam.py` para configurar os acessos do consumidor, serviço e usuário Streamlit previamente criado. Na conta atual elas já existem.
Com a AWS CLI no PATH, execute da raiz do repositório:

```powershell
python deployment/sqs/deploy.py
$account = aws sts get-caller-identity --query Account --output text
$api = aws lambda get-function-configuration --function-name cnefe-national-api --query FunctionArn --output text
aws cloudformation deploy --stack-name cnefe-batches --template-file build/sqs.yaml --role-arn "arn:aws:iam::${account}:role/cnefe-sqs-cloudformation" --parameter-overrides "ApiArn=$api" Active=true --tags "Project=Padronizador Enderecos CNEFE"
```

Para pausar o consumo, repita a implantação com `Active=false`. A retenção
continua valendo. A publicação do consumidor é independente dos fluxos de
entrega da API. O consumidor usa a versão vigente da função no processamento.


## Entrega

Na main, execute **Publicar processamento assíncrono** no GitHub Actions
para atualizar a pilha existente e testar dois lotes com download. A função
OIDC deve ter acesso ao CloudFormation para cnefe-batches e invocação pela
URL IAM de cnefe-jobs. Publique a interface separadamente com o destino ui.
O teste consome créditos da conta. Evite executá-lo com o gatilho pausado.
