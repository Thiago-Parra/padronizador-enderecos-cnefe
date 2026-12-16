# MLflow local com SQLite

Na raiz do projeto, use o Python 3.12 do ambiente virtual. O servidor é opcional
para treinar e serve apenas para consultar o histórico nesta máquina.

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[ml]'
.\scripts\start-mlflow.ps1
```

Abra [MLflow local](http://127.0.0.1:5050) e use Ctrl+C no terminal para parar.
O servidor aceita conexões de loopback. Evite expor a porta ou carregar
arquivos joblib de terceiros. O projeto executa o treino localmente com Python.
O executor de jobs do servidor MLflow no Windows não participa do fluxo.

## Conferência dos experimentos

| Experimento | Conteúdo inicial |
|---|---|
| cnefe-pre-banca | Dez execuções anteriores de recuperação e validação |
| cnefe-previa | Três modelos com a amostra preliminar de 1.010 consultas |
| cnefe-nacional | Cinco modelos com 200 mil consultas sintéticas |

Em Experiments, selecione as execuções nacionais com 35 atributos e compare
`validacao.top1_street`, `validacao.recall10_street`, `validacao.brier`,
`validacao.scoring_seconds`, `limiar.validacao.precisao` e
`limiar.validacao.cobertura`. O tempo de pontuação é agregado sobre os pares
aproximados. A cobertura é a fração das sugestões aproximadas aceitas entre
as avaliadas. Compare o teste reservado somente após a decisão de seleção.

As execuções históricas têm a tag `origem=importado`. Seu horário indica a
importação. Os relatórios antigos não comprovam o commit de treinamento.
O artefato `publicacao.json` documenta os hashes estaduais conferidos contra
os manifestos da revisão em `deployment/release.json`. Os modelos registrados
recebem os atributos dos pares aproximados e devolvem probabilidades calibradas.
A recuperação, as regras exatas e o aviso de confiança pertencem à API.

```powershell
.\.venv\Scripts\python.exe scripts/tracking.py auditar
.\.venv\Scripts\python.exe scripts/tracking.py importar
```

Execute a importação apenas quando os relatórios e pacotes locais estiverem
presentes em `results/national-rankers-preview`, `results/national-rankers` e
`results/national-rankers-v2`. Ela também requer os manifestos em `data` e
os diretórios `results/street-locations-release` e `results/national-logistic-release-v2`
para verificar a publicação inicial. Repetir com os mesmos arquivos preserva
os IDs. A auditoria verifica o hash do pacote armazenado e compara previsões
em cinco vetores determinísticos por versão. Ela não reavalia o conjunto de teste.

## Novos treinos

Use uma pasta nova com as partições de pares já extraídas. Os comandos a seguir
treinam a regressão e validam o limiar. Troque a pasta pelo diretório preparado.

```powershell
.\.venv\Scripts\python.exe scripts/compare_national_rankers.py --root results/novo-treino --logistic-only
.\.venv\Scripts\python.exe scripts/validate_national_threshold.py --root results/novo-treino --model logistica
```

O primeiro comando salva o relatório e registra o ranqueador e o calibrador
ao terminar a avaliação. O segundo associa as métricas de limiar pelo SHA-256
do pacote. Para Random Forest, use `--random-forest-only` e `--model random_forest`.
O parâmetro `--sem-mlflow` conserva apenas os resultados em disco.

## Promoção manual

Em Models, abra `cnefe-nacional`. Os números abaixo correspondem ao registro
inicial desta máquina. Confira as versões na auditoria antes de repetir.

```powershell
.\.venv\Scripts\python.exe scripts/tracking.py alias challenger 4 --motivo "Comparação com floresta de 35 atributos"
.\.venv\Scripts\python.exe scripts/tracking.py alias champion 5 --motivo "Logística conferida nos 27 manifestos"
```

O comando de seleção de champion exige uma regressão logística com limiar
aprovado na validação. A troca de alias afeta apenas o registro. O empacotamento,
a atualização da referência e as implantações nos provedores continuam manuais.
Para reverter o alias, indique explicitamente a versão anterior e a justificativa.
Para reverter o serviço, restaure também o pacote anterior pelo fluxo de implantação.

## Backup

Com os escritores e o servidor parados, copie juntos `mlflow.db` e `mlruns/`.
O SQLite contém metadados e caminhos locais absolutos. Restaure na mesma pasta
ou ajuste as referências ao migrar. O arquivo `artifacts/backup-mlflow-inicial.db`
preserva o SQLite anterior à primeira importação, sem os arquivos de modelos.
Mantenha esses dados fora do Git.
