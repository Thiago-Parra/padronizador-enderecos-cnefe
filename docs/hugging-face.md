# Publicação para thiagoparra

Nomes definidos para o projeto:

| Uso | Nome |
|---|---|
| Space | `thiagoparra/padronizador-enderecos-cnefe` |
| GitHub | `padronizador-enderecos-cnefe` (na sua conta GitHub) |
| Dataset de artefatos | `thiagoparra/padronizador-enderecos-cnefe-artifacts` |

O Space hospeda o serviço. O GitHub guarda código e documentação. O dataset guarda a versão agregada da referência, vetores, índices e modelos, evitando enviar os ZIPs nacionais ao Space.

## Criar o Space corretamente

1. Entre no Hugging Face como **thiagoparra**. Na documentação consultada em 31/10/2026, criar Docker Spaces exige **PRO** para conta pessoal; a contratação deve ser feita por você. CPU Basic não tem cobrança por hora e oferece 2 vCPU e 16 GB de RAM. [Regras e recursos oficiais](https://huggingface.co/docs/hub/spaces-overview).
2. Abra [Create new Space](https://huggingface.co/new-space). Owner: **thiagoparra**. Space name: **padronizador-enderecos-cnefe**.
3. Em SDK, escolha **Docker**, template **Blank**. Selecione **CPU Basic** e visibilidade **Public**. O README deste projeto já declara `sdk: docker` e `app_port: 7860`. [Configuração Docker](https://huggingface.co/docs/hub/spaces-sdks-docker).
4. Crie o Space. O build inicial pode ficar sem aplicação até o envio do pacote abaixo. Em **Settings**, confira o hardware e cadastre as variáveis indicadas no pacote.

PRO é uma assinatura renovável; serviços por uso são cobrados separadamente. Este projeto não chama Inference Providers, Endpoints ou Jobs e não solicita upgrades de hardware nem armazenamento pago. Mantenha CPU Basic. Confira o valor e as condições da assinatura na contratação; não trate PRO como teto geral para toda a conta. [Cobrança oficial](https://huggingface.co/docs/hub/billing).

## Preparar e enviar artefatos

O empacotador é local e não publica nada. Ele verifica os hashes e copia apenas os arquivos previstos no manifesto, sem ZIPs, XLS, `.venv`, tokens ou resultados de treino:

```powershell
.\.venv\Scripts\cnefe.exe package --output results/release-v1
```

Se `results/release-v1` já estiver preparado nesta máquina, use esse pacote diretamente. Para gerar outra versão, escolha uma pasta nova: o comando evita sobrescrever uma entrega existente.

Crie um **dataset público** chamado `padronizador-enderecos-cnefe-artifacts` em [New dataset](https://huggingface.co/new-dataset). Faça autenticação pelo terminal, nunca colando tokens em código, README ou chat:

```powershell
.\.venv\Scripts\hf.exe auth login
.\.venv\Scripts\hf.exe upload thiagoparra/padronizador-enderecos-cnefe-artifacts results/release-v1/artifacts . --repo-type dataset
```

No histórico do dataset, copie o **hash completo do commit**, de 40 caracteres. Em **Settings → Variables and secrets** do Space, adicione como **Variables**:

| Variável | Valor |
|---|---|
| `CNEFE_HF_REPO` | `thiagoparra/padronizador-enderecos-cnefe-artifacts` |
| `CNEFE_HF_REVISION` | Commit completo do dataset, nunca `main` |
| `CNEFE_HF_MANIFEST_SHA256` | Valor gerado em `results/release-v1/deployment.json` |

Não é necessário token no Space para um dataset público. Se optar por dataset privado, acrescente `HF_TOKEN` como **Secret** com acesso de leitura restrito. O login usado para upload fica apenas na sua máquina.

Envie o código do pacote para o Space já criado:

```powershell
.\.venv\Scripts\hf.exe upload thiagoparra/padronizador-enderecos-cnefe results/release-v1/space . --repo-type space
```

O pacote contém `README.md`, `Dockerfile`, lock de execução, `pyproject.toml` e `src/`. O servidor escolhe `selection.json`; só configure `CNEFE_STRATEGY` se quiser substituir explicitamente essa escolha. Não envie a pasta raiz inteira: ela contém os dados nacionais.

## Verificar a aplicação

Após o build, abra a URL pública fornecida pelo próprio Space. O endereço esperado para esse nome é `https://thiagoparra-padronizador-enderecos-cnefe.hf.space`, sujeito ao endereço exibido na interface.

- `/saude` confirma que o processo responde.
- `/prontidao` deve retornar HTTP 200, versão e hashes. HTTP 503 indica que o carregamento/verificação não terminou corretamente.
- `/docs` permite enviar uma consulta de demonstração.
- `/metricas` expõe contadores e histogramas, sem conteúdo dos endereços.

A publicação ainda depende da sua assinatura e criação do Space. O build Linux foi validado localmente no Docker Desktop; o Space fará seu próprio build. Se ele falhar, guarde o log e corrija a incompatibilidade em uma nova versão, mantendo os artefatos anteriores para reprodução.

## GitHub

Crie um repositório vazio chamado **padronizador-enderecos-cnefe**. A conta GitHub pode ter login diferente de `thiagoparra`; use a URL exibida pelo GitHub. O projeto já inclui `.gitignore` e testes em GitHub Actions. Antes de enviar, confira `git status` para garantir que nenhum ZIP, XLS, ambiente virtual, artefato ou segredo esteja sendo incluído.

```powershell
git init
git add .gitignore .dockerignore .github pyproject.toml requirements-runtime.lock requirements-dev.lock README.md Dockerfile src tests scripts docs .env.example
git commit -m "Implementa piloto de padronizacao de logradouros CNEFE"
git branch -M main
git remote add origin YOUR_REPOSITORY_URL
git push -u origin main
```

Esses comandos são instruções para a criação/publicação posterior; nenhum repositório remoto foi criado por esta implementação.
