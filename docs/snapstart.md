# Ensaio de inicialização do Lambda nacional

## Janela temporária de produção

A pilha separada `cnefe-national-snap` usa a imagem da função nacional
no momento da criação. Mantenha o modelo e a referência estáveis durante a janela.
O alias `live` recebe uma URL IAM própria. A API original continua disponível.
A ativação exige a versão do Streamlit que lê CNEFE_SNAP_URL e CNEFE_SNAP_UNTIL,
perfil AWS administrativo do projeto e acesso ao Space da interface.

```powershell
$env:AWS_PROFILE = 'cnefe'
$env:PYTHONPATH = '.cache/aws-client;src'
.\.venv\Scripts\python.exe -m deployment.aws.snap_window preparar --ultimo-dia 2026-12-20
.\.venv\Scripts\python.exe -m deployment.aws.snap_window verificar --ultimo-dia 2026-12-20
.\.venv\Scripts\python.exe -m deployment.aws.snap_window ativar --ultimo-dia 2026-12-20
```

Use `preparar` uma única vez, com a pilha ausente. A ativação valida a paridade
com o Space nacional e muda o consumidor e a interface. O prazo é verificado
em cada execução do Streamlit e em cada invocação do consumidor. A partir
de 21/12 às 00h de Brasília, eles reutilizam o destino original. Às 00h05,
o EventBridge Scheduler solicita a exclusão da pilha específica pelo seu ARN.
Confira depois o estado DELETE_COMPLETE e a ausência de versões em cache.
O agendamento não remove os papéis IAM, a tag ECR ou variáveis expiradas.
Para antecipar a volta dos clientes à API original, use `reverter` com
o mesmo último dia. A cobrança de cache permanece até a exclusão da versão.

## Medição isolada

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
