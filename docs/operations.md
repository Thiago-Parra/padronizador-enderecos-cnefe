# Operação e desempenho

## Serviço

FastAPI serve uma versão de artefatos por processo. SQLite, catálogo, localizações, índices e encoder são carregados na inicialização. O serviço fica vivo, mas não pronto, se a integridade falhar. `/v1/padronizar` retorna 503 nesse caso. O download remoto exige commit fixo e SHA256 do manifesto; os demais arquivos são verificados pelo manifesto antes da desserialização.

O contêiner usa usuário sem privilégios, um worker e uma thread de BLAS/PyTorch. O número de workers deve ser alterado somente após medir memória e latência. Não há cache de respostas. Os logs estruturados da aplicação contêm duração, caminho e situação, sem município, rua, bairro, CEP ou número consultados. O acesso Uvicorn fica desativado para não registrar URLs arbitrárias de clientes.

## Docker local

Com o Docker Desktop em execução, no modo de contêineres Linux:

```powershell
docker build -t padronizador-enderecos-cnefe:0.1.0 .
$artifactPath = (Resolve-Path artifacts/pilot).Path
docker run --rm -p 7860:7860 --mount "type=bind,source=$artifactPath,target=/home/app/artifacts/pilot,readonly" padronizador-enderecos-cnefe:0.1.0
```

O build Linux foi validado no Docker Desktop, com imagem-base fixada por digest e PyTorch CPU. O contêiner respondeu às consultas com os artefatos reais e passou pela verificação de invariância do número. Isso ainda não mede a infraestrutura do Hugging Face.

Nesta máquina, a validação deixou o contêiner `cnefe-local-test` disponível em **http://127.0.0.1:7860/docs**, vinculado apenas à interface local. Para interromper e retomar essa instância:

```powershell
docker stop cnefe-local-test
docker start cnefe-local-test
```

A execução com `cnefe serve` usa a mesma porta; encerre a instância Docker antes de iniciar o servidor Python diretamente. Os resultados locais estão no [relatório de implementação](results/implementation.md).

## Carga

Referência de uso: 1.000 consultas/dia equivale a cerca de 0,012 consulta/s em média, mas picos precisam ser testados separadamente. Essa referência é uma hipótese de capacidade para o piloto, não uma previsão de usuários.

Use a partição de validação para carga e um cliente fora do servidor para medir rede. O gerador tem taxa aberta: ele programa envios sem esperar a resposta anterior e inclui o atraso do cliente, evitando esconder saturação. Consulta prontidão e faz aquecimento antes do intervalo medido.

```powershell
cnefe load-test --url API_URL --queries data/synthetic-v1/validation.jsonl --output results/load-5rps.json --rps 5 --seconds 600
cnefe load-test --url API_URL --queries data/synthetic-v1/validation.jsonl --output results/peak-10rps.json --rps 10 --seconds 60
```

Aceitação sustentada: p95 ≤1.000 ms incluindo transporte, menos de 1% de erros técnicos e nenhuma entrada inválida no teste. Os caminhos exato e aproximado são reportados separados. A carga de pico caracteriza saturação; não é o critério sustentado. Teste em `127.0.0.1` é apenas diagnóstico local.

Inicialização e retorno de suspensão devem ter relatório próprio: registre o instante do primeiro acesso e o instante em que `/prontidao` passa a responder 200. Não use esses tempos no p95 quente. O log `api_pronta` informa o carregamento interno; ele não mede toda a suspensão/reinicialização do provedor.

```powershell
.\.venv\Scripts\python.exe scripts/wait_for_readiness.py --url API_URL --output results/startup.json
```

Para medir suspensão, execute esse comando antes de outro acesso acordar o Space. Se a aplicação já estiver pronta, o resultado será apenas o tempo de uma consulta de prontidão.

## GTX 1070 Ti na outra máquina

A GTX 1070 Ti não foi testada nesta execução. As dependências locais atuais servem ao ambiente CPU validado; não se deve supor que o wheel CUDA mais recente suporte essa placa.

1. Na outra máquina, crie um ambiente virtual separado e registre versão do driver com `nvidia-smi`.
2. Instale uma combinação oficial de PyTorch/CUDA que inclua a arquitetura da placa; confirme isso na documentação vigente do PyTorch. Não altere o ambiente da API para experimentar CUDA.
3. Execute `cnefe diagnose-gpu`: o comando informa CUDA, arquitetura, nome da placa e realiza uma multiplicação na GPU.
4. Teste o encoder real em uma **nova pasta de artefatos**: `cnefe embeddings --artifacts CAMINHO --device cuda --batch-size 8`. Aumente o lote apenas se houver memória disponível.
5. Registre versões e duração; compare similaridades/recuperação com CPU com tolerância numérica, sem exigir igualdade de bytes.

Se CUDA não funcionar, o processamento CPU permanece disponível. Os embeddings deste piloto já foram gerados em CPU. Não houve contratação de GPU ou de serviço remoto de treinamento.

## Limitações operacionais

O serviço é uma demonstração pública sem autenticação. Entradas têm limites de tamanho e a recuperação é limitada a 3 municípios × 100 ruas, mas abuso de tráfego pode ocupar CPU e causar indisponibilidade. Isso deve ser medido e, se necessário, tratado com controle de concorrência antes de uso além da demonstração. Não há compromisso de disponibilidade contínua em CPU Basic; mantenha a versão local pronta para a apresentação.
