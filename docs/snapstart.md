# Ensaio de inicialização do Lambda nacional

Execute na raiz com o perfil AWS do projeto, boto3 e as dependências da API.
O comando cria recursos temporários em Ohio e pode consumir créditos.

```powershell
$env:AWS_PROFILE = "cnefe"
$env:PYTHONPATH = ".cache/aws-client;src"
.\.venv\Scripts\python.exe -m deployment.aws.snapstart --executar
```

O ensaio lê a imagem de produção por digest. Cria duas funções privadas com
3.008 MB, usando o mesmo papel de execução e o grupo de logs da API.
Uma usa a imagem original. A variante preserva as camadas, define o rótulo
`com.amazonaws.lambda.feature.snapstart=Allow` e desliga `AWS_LWA_ASYNC_INIT`
para aguardar a prontidão da aplicação antes da captura. A comparação mede
o efeito conjunto dessas mudanças. Consulte a [documentação da AWS para contêineres](https://docs.aws.amazon.com/lambda/latest/dg/snapstart-runtime-hooks-custom.html).

Cada rodada envia um lote de um endereço, alternando Rio de Janeiro e Curitiba.
As chamadas às versões publicadas usam o SDK Lambda. O Space recebe HTTP.
O cliente registra o tempo de ida e volta, verifica as respostas e salva
apenas métricas e digest em `results/cnefe-snap-*.json`. A primeira chamada
do Space pode reutilizar um processo existente. A amostra de uma inicialização
por configuração não estima o p95 de inicialização.

Ao sair, o script tenta remover as duas funções e a tag criada no ECR.
Em caso de interrupção abrupta, confira os recursos com o prefixo
`cnefe-snap-` e remova apenas os do ensaio interrompido. Há cobrança mínima
de três horas de cache por versão. Nenhum alias de produção é atualizado.
