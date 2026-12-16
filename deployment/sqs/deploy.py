"""Gera a pilha independente do consumidor sem bucket de empacotamento."""

from pathlib import Path
from textwrap import indent

ROOT = Path(__file__).resolve().parent


def render():
    source = (ROOT / "worker.py").read_text(encoding="utf-8")
    template = (ROOT / "template.yaml").read_text(encoding="utf-8")
    jobs = (ROOT / "jobs.py").read_text(encoding="utf-8")
    template = template.replace("          # JOBS_SOURCE", indent(jobs, " " * 10))
    return template.replace("          # WORKER_SOURCE", indent(source + "\n" + jobs, " " * 10))


if __name__ == "__main__":
    path = Path("build/sqs.yaml")
    path.parent.mkdir(exist_ok=True)
    path.write_text(render(), encoding="utf-8")
