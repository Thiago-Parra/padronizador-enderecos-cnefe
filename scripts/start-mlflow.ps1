# Executar a partir de qualquer pasta. Ctrl+C encerra somente o servidor local.
$ErrorActionPreference = "Stop"
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $env:MLFLOW_DISABLE_TELEMETRY = "true"
    $env:MLFLOW_DISABLE_AGENT_HINT = "1"
    $env:MLFLOW_TRACKING_URI = "sqlite:///mlflow.db"
    & .\.venv\Scripts\python.exe -m mlflow server --host 127.0.0.1 --port 5050 --workers 1 --backend-store-uri sqlite:///mlflow.db --no-serve-artifacts --default-artifact-root ./mlruns
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
