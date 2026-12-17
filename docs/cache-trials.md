# Leitura municipal no Lambda com SnapStart

O ensaio usa funções temporárias privadas em us-east-2, a imagem do alias
`cnefe-national-snap:live` e um adaptador de medição. Consome créditos.
Requer o plano gratuito ativo, credenciais AWS, boto3, dependências do projeto
e, para E, os arquivos da mesma versão em `build/national-D` e o bucket de jobs.
Execute da raiz com o projeto instalado.

```sh
python -m deployment.aws.cache_trials --executar --modos ABCDE
python -m deployment.aws.cache_trials --executar --modos AG
python -m deployment.aws.cache_trials --executar --modos A --exato-primeiro
```

Cada perfil executa sete pares sequenciais para a rua "r s paulo". O controle
invertido troca os dois primeiros pares para separar a primeira leitura de São
Paulo do efeito da grafia. Compare cada variante com A da mesma execução.
O JSON local em `results` registra o tempo do cliente em ms, as etapas da API,
a memória máxima reportada e as diferenças de score. A preparação de E restaura
o ambiente antes da primeira medição e fica separada em `setup_e`.
Ao interromper o processo à força, confira funções, tags ECR e objetos S3
com o identificador impresso no início. A saída normal usa ExitStack para limpeza.

| Perfil | Estratégia | Pico observado em MB em 16/12/2026 |
|---|---|---:|
| A | Leitura original | 2535 e 2539 |
| B | LRU de arquivos de até 480 MiB no total | 2719 |
| C | Mesmo LRU com pré-carga dos 10 maiores municípios | 3000 |
| D | Até 50 maiores, apenas 17 couberam nos 480 MiB | 3008 |
| E | S3 sob demanda, validação SHA-256 e LRU de 480 MiB | 2556 |
| G | Três maiores, LRU de 260 MiB e reaproveitamento do MiniLM por consulta | 2862 |

A pré-carga nacional (F) exigiria 5325 MiB só para os arquivos dos 5570
municípios, acima dos 3008 MB disponíveis nesta conta. C e D deixam margem
insuficiente. G combina três mudanças e não permite atribuir o ganho a uma
delas isoladamente. O adaptador pressupõe consultas serializadas. Uma única
restauração por perfil não estima o p95 de inicialização. Antes de promover
mudanças, medir separadamente o reaproveitamento do vetor e repetir com
ambientes independentes, alternando a ordem e incluindo municípios fora da pré-carga.
