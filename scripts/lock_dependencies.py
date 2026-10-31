"""Registra versões instaladas; o lock de execução exclui ferramentas de treino."""

from importlib.metadata import distribution, distributions
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def main():
    pending = ["padronizador-enderecos-cnefe", "sentence-transformers"]
    selected_packages = {}
    while pending:
        name = canonicalize_name(pending.pop())
        if name in selected_packages:
            continue
        package = distribution(name)
        selected_packages[name] = package.version
        for text in package.requires or []:
            requirement = Requirement(text)
            if requirement.marker is None or requirement.marker.evaluate({"extra": ""}):
                pending.append(requirement.name)
    selected_packages.pop("padronizador-enderecos-cnefe")
    header = "# Gerado de ambiente Python 3.12 validado. Torch CPU instalado separadamente no Docker.\n"
    Path("requirements-runtime.lock").write_text(
        header
        + "\n".join(f"{name}=={version}" for name, version in sorted(selected_packages.items()))
        + "\n",
        encoding="utf-8",
    )
    all_packages = sorted(
        (canonicalize_name(p.metadata["Name"]), p.version)
        for p in distributions()
        if canonicalize_name(p.metadata["Name"]) != "padronizador-enderecos-cnefe"
    )
    Path("requirements-dev.lock").write_text(
        "# Ambiente completo; pywin32 restrito ao Windows. Instale o projeto com --no-deps depois.\n"
        + "\n".join(
            f"{name}=={version}" + ('; sys_platform == "win32"' if name == "pywin32" else "")
            for name, version in all_packages
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
