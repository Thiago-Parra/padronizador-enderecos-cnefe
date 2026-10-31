import json
import shutil

import pytest

from address_standardizer.artifacts import verify_manifest, write_manifest
from address_standardizer.datasets import PARTITION_FILES, family, generate_samples, split
from address_standardizer.evaluation import validate_labels, validate_partitions, wilson
from address_standardizer.modeling import select_threshold


def test_families_precede_corruption():
    assert family("RUA SÃO JOÃO") == family(" rua  sao joao ")
    assert split("RUA SÃO JOÃO") == split(" rua sao joao ")


def test_samples_are_not_overwritten(reference, tmp_path):
    generate_samples(reference, tmp_path, max_families=100)
    with pytest.raises(FileExistsError):
        generate_samples(reference, tmp_path)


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
