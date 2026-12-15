import json
import random
import shutil

import pytest

from address_standardizer.artifacts import verify_manifest, write_manifest
from address_standardizer.datasets import (
    PARTITION_FILES,
    TEXT_ERRORS,
    family,
    generate_samples,
    place_variation,
    postcode_variation,
    split,
)
from address_standardizer.evaluation import validate_labels, validate_partitions, wilson
from address_standardizer.modeling import select_threshold
from address_standardizer.schemas import AddressInput


def test_families_precede_corruption():
    assert family("RUA SÃO JOÃO") == family(" rua  sao joao ")
    assert split("RUA SÃO JOÃO") == split(" rua sao joao ")


def test_samples_are_not_overwritten(reference, tmp_path):
    generate_samples(reference, tmp_path, max_families=100)
    with pytest.raises(FileExistsError):
        generate_samples(reference, tmp_path)


@pytest.mark.parametrize(
    ("field", "name", "short", "omission"),
    [
        ("municipio", "Santa Cruz do Sul", "STA CRUZ DO SUL", "SANTA CRUZ"),
        ("bairro", "Jardim das Flores", "JD DAS FLORES", "JARDIM FLORES"),
    ],
)
def test_place_errors(field, name, short, omission):
    rng = random.Random(42)
    examples = {place_variation(name, field, rng) for _ in range(2000)}
    assert {kind for _, kind in examples} == set(TEXT_ERRORS)
    assert (short, "abreviacao") in examples and (omission, "omissao") in examples
    assert place_variation(None, field, rng) == (None, "nao_informado")


def test_postcode_variations_preserve_contract():
    rng = random.Random(42)
    for original in ("01001000", "01111-111", "00000000"):
        for _ in range(250):
            value, kind = postcode_variation(original, rng)
            address = AddressInput(uf="SP", municipio="São Paulo", logradouro="Rua A", cep=value)
            assert address.cep == value and not address.invalid_postcode
            if kind not in {"formatacao", "exato"}:
                assert value.replace("-", "") != original.replace("-", "")


def test_artifact_integrity(reference, tmp_path):
    artifact_dir = tmp_path / "copia"
    shutil.copytree(reference, artifact_dir)
    verify_manifest(artifact_dir)
    (artifact_dir / "domains.json").write_text("{}")
    with pytest.raises(ValueError, match="corrompido"):
        verify_manifest(artifact_dir)


def test_manifest_prevents_path_escape(reference, tmp_path):
    artifact_dir = tmp_path / "copia"
    shutil.copytree(reference, artifact_dir)
    m = write_manifest(artifact_dir)
    m["arquivos"]["../segredo"] = "qualquer"
    (artifact_dir / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(ValueError):
        verify_manifest(artifact_dir)


def test_remote_snapshot_materialized_and_checked(reference, tmp_path, monkeypatch):
    from address_standardizer.api import resolve_artifact_dir
    from address_standardizer.artifacts import sha256

    revision = "a" * 40
    digest = sha256(reference / "manifest.json")
    for name, value in {
        "HF_HOME": str(tmp_path),
        "CNEFE_HF_REPO": "piloto/artefatos",
        "CNEFE_HF_REVISION": revision,
        "CNEFE_HF_MANIFEST_SHA256": digest,
    }.items():
        monkeypatch.setenv(name, value)

    def download(repo, *, repo_type, revision, local_dir):
        assert (repo, repo_type, revision) == ("piloto/artefatos", "dataset", "a" * 40)
        if not local_dir.exists():
            shutil.copytree(reference, local_dir)
        return str(local_dir)

    monkeypatch.setattr("huggingface_hub.snapshot_download", download)
    directory = resolve_artifact_dir()
    assert directory == tmp_path / "cnefe" / revision / digest
    (directory / "domains.json").write_text("danificado")
    with pytest.raises(ValueError, match="corrompido"):
        resolve_artifact_dir()


def test_small_sample_cannot_claim_precision():
    row = {"probabilidade": 0.99, "compativel": True}
    assert select_threshold([row] * 10)["limiar"] is None
    assert select_threshold([row] * 100)["limiar"] == 0.5
    assert wilson(100, 100)[0] > 0.95


def test_unreviewed_manual_query_rejected(engine):
    r = {
        "id": "m1",
        "origem": "manual",
        "revisado": False,
        "anotador": "",
        "entrada": {"uf": "SP", "municipio": "Araçatuba", "logradouro": "RUA BRASIL"},
        "logradouros_aceitaveis": [],
        "localizacoes_aceitaveis": [],
    }
    with pytest.raises(ValueError, match="revisadas"):
        validate_labels(engine, [r], manual=True)


def test_partition_leakage_rejected(reference, tmp_path):
    from address_standardizer.artifacts import sha256, write_json
    from address_standardizer.datasets import write_jsonl

    files = {}
    for p in ("treino", "validacao", "calibracao", "teste"):
        path = tmp_path / PARTITION_FILES[p]
        write_jsonl(path, [{"familia": "MESMA-FAMILIA", "particao": p}])
        files[path.name] = sha256(path)
    write_json(
        tmp_path / "manifest.json",
        {"referencia_sha256": sha256(reference / "reference.sqlite"), "arquivos": files},
    )
    with pytest.raises(ValueError, match="Vazamento"):
        validate_partitions(reference, tmp_path)
