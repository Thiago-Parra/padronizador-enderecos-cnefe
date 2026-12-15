"""Comandos reproduzíveis: cnefe --help. Importações pesadas são tardias."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Piloto CNEFE 2022 — padronização de logradouros")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in (
        "prepare",
        "index",
        "embeddings",
        "clusters",
        "generate-samples",
        "manual-review",
        "train",
        "select-clusters",
        "select",
        "freeze",
        "evaluate",
        "serve",
        "package",
        "verify",
    ):
        p = sub.add_parser(name)
        p.add_argument("--artifacts", type=Path, default=Path("artifacts/pilot"))
        if name == "prepare":
            p.add_argument("--root", type=Path, default=Path("."))
            scope = p.add_mutually_exclusive_group()
            scope.add_argument("--municipalities", nargs="+", default=["3502804", "3506508", "3509502"])
            scope.add_argument("--state", type=str.upper, help="Inclui todos os municípios da UF na DTB.")
        if name == "embeddings":
            p.add_argument("--device", default="cpu", choices=["cpu", "cuda"])
            p.add_argument("--revision", default="e8f8c211226b894fcb81acc59f3b34ba3efd5f42")
            p.add_argument("--batch-size", type=int, default=32)
        if name in {"generate-samples", "manual-review", "select-clusters", "evaluate", "package"}:
            p.add_argument("--output", type=Path, required=True)
        if name == "generate-samples":
            p.add_argument("--families", type=int, default=3000)
            p.add_argument("--variations", type=int, default=4)
        if name in {"train", "select-clusters"}:
            p.add_argument("--samples", type=Path, required=True)
        if name in {"train", "select"}:
            p.add_argument("--reports", type=Path, default=Path("results/experiments"))
        if name in {"train", "evaluate"}:
            p.add_argument("--strategy", choices=["tfidf", "embeddings", "hybrid", "clusters"], required=True)
        if name == "train":
            p.add_argument("--mlflow-uri", default="sqlite:///mlflow.db")
        if name == "evaluate":
            p.add_argument("--queries", type=Path, required=True)
        if name == "serve":
            p.add_argument("--port", type=int, default=7860)
            p.add_argument("--host", default="127.0.0.1")
            p.add_argument("--strategy", choices=["tfidf", "embeddings", "hybrid", "clusters"])
    load_parser = sub.add_parser("load-test")
    load_parser.add_argument("--url", required=True)
    load_parser.add_argument("--queries", type=Path, required=True)
    load_parser.add_argument("--output", type=Path, required=True)
    load_parser.add_argument("--rps", type=float, default=5)
    load_parser.add_argument("--seconds", type=int, default=600)
    sub.add_parser("diagnose-gpu")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    c, result = args.command, None
    if c == "prepare":
        from address_standardizer.data import load_dtb, prepare_reference

        municipalities = args.municipalities
        if args.state:
            municipalities = [m["codigo"] for m in load_dtb(args.root / "DTB_2022")[0] if m["uf"] == args.state]
            if not municipalities:
                parser.error("UF sem municípios na DTB 2022.")
        result = prepare_reference(args.root, args.artifacts, municipalities)
    elif c in {"index", "embeddings", "clusters"}:
        from address_standardizer.modeling import ensure_mutable
        from address_standardizer.retrieval import build_clusters, build_embeddings, build_indexes

        ensure_mutable(args.artifacts)
        if c == "index":
            result = build_indexes(args.artifacts)
        elif c == "clusters":
            result = build_clusters(args.artifacts)
        else:
            result = build_embeddings(
                args.artifacts, device=args.device, revision=args.revision, batch_size=args.batch_size
            )
    elif c in {"generate-samples", "manual-review"}:
        from address_standardizer.datasets import generate_samples, prepare_manual_review

        result = (
            generate_samples(
                args.artifacts, args.output, max_families=args.families, variations=args.variations
            )
            if c == "generate-samples"
            else prepare_manual_review(args.artifacts, args.output)
        )
    elif c in {"train", "select-clusters", "select", "freeze"}:
        from address_standardizer.modeling import freeze, select_clusters, select_strategy, train

        if c == "train":
            result = train(
                args.artifacts, args.samples, args.strategy, args.reports, mlflow_uri=args.mlflow_uri
            )
        elif c == "select-clusters":
            result = select_clusters(args.artifacts, args.samples, args.output)
        elif c == "select":
            result = select_strategy(args.artifacts, args.reports)
        else:
            result = freeze(args.artifacts)
    elif c == "evaluate":
        from address_standardizer.evaluation import evaluate

        result = evaluate(args.artifacts, args.queries, args.strategy, args.output)
    elif c == "serve":
        import os

        import uvicorn

        os.environ["CNEFE_ARTIFACTS"] = str(args.artifacts)
        if args.strategy:
            os.environ["CNEFE_STRATEGY"] = args.strategy
        uvicorn.run("address_standardizer.api:app", host=args.host, port=args.port, access_log=False)
    elif c == "load-test":
        from address_standardizer.load_testing import run_load_test

        result = asyncio.run(
            run_load_test(args.url, args.queries, args.output, rps=args.rps, seconds=args.seconds)
        )
    elif c == "verify":
        from address_standardizer.artifacts import verify_manifest

        result = verify_manifest(args.artifacts)
    elif c == "package":
        from address_standardizer.deployment import package_release

        result = package_release(Path("."), args.artifacts, args.output)
    else:
        from address_standardizer.deployment import diagnose_gpu

        result = diagnose_gpu()
    if result is not None:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
