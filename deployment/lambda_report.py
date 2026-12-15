"""Cruza os tempos do cliente com os relatórios de execução do Lambda no CloudWatch."""

import argparse
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from address_standardizer.artifacts import write_json
from deployment.benchmark import percentile

FUNCTION = "cnefe-national-api"
REGION = "us-east-2"
# Preço de lista de referência para x86 na primeira faixa em Ohio, sem franquia.
USD_GB_SECOND = 0.0000166667
USD_REQUEST = 0.20 / 1_000_000


def parse_report(line: str) -> dict[str, float]:
    """Os REPORT em texto incluem Init Duration quando o ambiente é inicializado."""
    return {
        key: float(value)
        for key, value in re.findall(
            r"(Billed Duration|Init Duration|Duration|Memory Size|Max Memory Used): ([0-9.]+)", line
        )
    }


def summarize_billing(rows: list[dict], reports: dict) -> dict:
    """O denominador é a quantidade de invocações, excluindo recusas antes da execução."""
    items = [(row, reports[row["request_id"]]) for row in rows if row.get("request_id") in reports]
    # Não projetar custo parcial se houver falhas técnicas ou atraso na entrega dos logs.
    if len(items) != len([row for row in rows if row["status"] != 429]) or any(
        row["status"] == 429 or not row["ok"] for row, _ in items
    ):
        raise ValueError("Há respostas sem REPORT ou falhas de execução. Verifique os registros.")
    if not items:
        return {"invocacoes": 0}
    cold = [(row, report) for row, report in items if "Init Duration" in report]
    billed = sum(report["Billed Duration"] for _, report in items) / 1000
    gb_s = sum(report["Billed Duration"] * report["Memory Size"] for _, report in items) / 1024000
    gross = gb_s * USD_GB_SECOND + len(items) * USD_REQUEST
    return {
        "invocacoes": len(items),
        "fluxos_de_log": len({report["stream"] for _, report in items}),
        "memoria_maxima_mb": max(report["Max Memory Used"] for _, report in items),
        "init_ms": percentile([report["Init Duration"] for _, report in cold]),
        "cliente_com_init_ms": percentile([row["ms"] for row, _ in cold]),
        "cliente_sem_init_ms": percentile(
            [row["ms"] for row, report in items if "Init Duration" not in report]
        ),
        "duracao_faturavel_s": round(billed, 3),
        "gb_s": round(gb_s, 5),
        "usd_bruto": round(gross, 7),
        "usd_bruto_por_mil": round(gross * 1000 / len(items), 6),
    }


def collect(groups: dict[str, list[dict]]) -> dict:
    import boto3

    rows = [row for group in groups.values() for row in group]
    starts = [datetime.fromisoformat(row["start"]) for row in rows]
    start = min(starts).replace(second=0, microsecond=0)
    end = max(
        stamp + timedelta(milliseconds=max(row["ms"], 0)) for stamp, row in zip(starts, rows, strict=True)
    ).replace(second=0, microsecond=0) + timedelta(minutes=1)
    ids = {row["request_id"] for row in rows if row.get("request_id")}
    logs = boto3.client("logs", region_name=REGION)
    reports = {}
    for page in logs.get_paginator("filter_log_events").paginate(
        logGroupName=f"/aws/lambda/{FUNCTION}",
        startTime=int(start.timestamp() * 1000),
        endTime=int(end.timestamp() * 1000),
        filterPattern='"REPORT RequestId"',
    ):
        for event in page["events"]:
            line = event["message"]
            match = re.search(r"REPORT RequestId: (\S+)", line)
            if match and match[1] in ids:
                reports[match[1]] = dict(parse_report(line), stream=event["logStreamName"])

    # Estas métricas são de toda a função por minuto, inclusive eventuais chamadas externas.
    metrics = boto3.client("cloudwatch", region_name=REGION)
    stats = {}
    for name, stat in (("ConcurrentExecutions", "Maximum"), ("Throttles", "Sum"), ("Invocations", "Sum")):
        points = metrics.get_metric_statistics(
            Namespace="AWS/Lambda",
            MetricName=name,
            Dimensions=[{"Name": "FunctionName", "Value": FUNCTION}],
            StartTime=start,
            EndTime=end,
            Statistics=[stat],
            Period=60,
        )["Datapoints"]
        stats[name] = {p["Timestamp"].isoformat(): p[stat] for p in points}

    return {
        "metricas_por_minuto": stats,
        "fases": {key: summarize_billing(group, reports) for key, group in groups.items()},
    }


def main(root: Path) -> None:
    folder = root / "aws"
    groups = {"preparo": json.loads((folder / "warm.json").read_text(encoding="utf-8"))}
    for path in sorted(folder.glob("*rps.jsonl")):
        groups[path.stem] = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    write_json(folder / "billing.json", collect(groups))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Diretório do ensaio que contém a pasta aws")
    main(parser.parse_args().output)
