"""Consolida relatórios existentes, sem executar testes ou ajustar modelos."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path


def main():
    # Cache dentro do projeto, sem depender de permissão na pasta de perfil.
    os.environ.setdefault("MPLCONFIGDIR", str(Path(".cache/matplotlib").resolve()))
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    parser = argparse.ArgumentParser()
    parser.add_argument("--reports", type=Path, default=Path("results/experiments"))
    parser.add_argument("--output", type=Path, default=Path("docs/results"))
    args = parser.parse_args()
    data = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.reports.glob("validation-*.json"))]
    if not data:
        raise ValueError("Nenhum experimento disponível")
    args.output.mkdir(parents=True, exist_ok=True)
    rows = [
        "# Resultados de validação sintética",
        "",
        "Resultados para seleção técnica, antes do teste final. Não substituem as 500 consultas humanas nem a carga pública.",
        "",
        "| Recuperação + ranqueador calibrado | Consultas com resposta | Top1 | Recall@10 | Acerto da lista pública | p95 aproximado local (ms) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for d in data:
        m = d["metricas"]
        rows.append(
            f"| {d['estrategia']} | {m['top1_logradouro']['n']} | {m['top1_logradouro']['valor']:.2%} | "
            f"{m['recall10_logradouros']['valor']:.2%} | {m['acerto_lista_devolvida']['valor']:.2%} | "
            f"{m['latencia_local_ms']['aproximado']['p95']:.2f} |"
        )
    rows += [
        "",
        "![Métricas com intervalos de confiança](validation.png)",
        "",
        "Os intervalos são bootstrap por família (95%). As latências medem inferência local quente, sem rede; RSS inclui o processo de avaliação e não é medição isolada do servidor.",
        "",
        "![Confiabilidade dos pares](calibration.png)",
        "",
        "A curva usa todos os pares aproximados recuperados. A maioria é negativa; interprete Brier junto com top1, recuperação e precisão da lista.",
        "",
    ]
    (args.output / "validation.md").write_text("\n".join(rows), encoding="utf-8")
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), layout="constrained")
    for axis, metric, title, target in zip(
        axes,
        ("top1_logradouro", "recall10_logradouros"),
        ("Acerto do primeiro logradouro", "Recall@10 de nomes distintos"),
        (0.9, 0.98),
    ):
        values = [d["metricas"][metric]["valor"] for d in data]
        intervals = [d["metricas"][metric]["ic95_bootstrap_familias"] for d in data]
        axis.errorbar(
            range(len(data)),
            values,
            yerr=[
                [v - ic[0] for v, ic in zip(values, intervals)],
                [ic[1] - v for v, ic in zip(values, intervals)],
            ],
            fmt="o",
            capsize=4,
            color="#175a8a",
        )
        axis.axhline(target, color="#a54b32", linestyle="--", label=f"Meta {target:.0%}")
        axis.set_xticks(range(len(data)), [d["estrategia"] for d in data])
        axis.set_ylim(max(0, min(target - 0.01, min(ic[0] for ic in intervals) - 0.03)), 1.005)
        axis.set_title(title)
        axis.set_ylabel("Proporção de consultas")
        axis.grid(axis="y", alpha=0.2)
        axis.legend()
    fig.savefig(args.output / "validation.png", dpi=180)
    plt.close(fig)
    fig, axis = plt.subplots(figsize=(6, 5), layout="constrained")
    axis.plot([0, 1], [0, 1], "--", color="gray", label="Calibração ideal")
    for d in data:
        points = d.get("calibracao", {}).get("confiabilidade", [])
        axis.plot(
            [p["probabilidade_media"] for p in points],
            [p["frequencia_positiva"] for p in points],
            marker="o",
            label=d["estrategia"],
        )
    axis.set(
        xlabel="Probabilidade média prevista",
        ylabel="Frequência de pares compatíveis",
        xlim=(0, 1),
        ylim=(0, 1),
    )
    axis.legend()
    axis.grid(alpha=0.2)
    fig.savefig(args.output / "calibration.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    main()
