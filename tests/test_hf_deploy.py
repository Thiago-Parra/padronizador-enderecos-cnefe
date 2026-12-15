"""Proteções da publicação nos Spaces, sem chamadas externas."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deployment.huggingface import deploy


def runtime(sha="nova", hardware="cpu-basic", stage="RUNNING"):
    return SimpleNamespace(hardware=hardware, requested_hardware="cpu-basic", stage=stage, raw={"sha": sha})


def test_wait_for_new_image(monkeypatch):
    api = Mock()
    api.space_info.side_effect = [
        SimpleNamespace(sha="nova", runtime=runtime("antiga")),
        SimpleNamespace(sha="nova", runtime=runtime()),
    ]
    monkeypatch.setattr(deploy.time, "sleep", lambda _: None)
    deploy.wait_for_revision(api, "space", "nova")
    assert api.space_info.call_count == 2


def test_deployment_guards():
    deploy.check_hardware(runtime(hardware=None, stage="SLEEPING"))
    with pytest.raises(ValueError):
        deploy.check_hardware(runtime(hardware="cpu-upgrade"))
    api = Mock()
    api.space_info.return_value = SimpleNamespace(sha="outra")
    with pytest.raises(RuntimeError, match="Outra publicação"):
        deploy.wait_for_revision(api, "space", "nova")
    api.space_info.return_value = SimpleNamespace(sha="nova", runtime=runtime(stage="BUILD_ERROR"))
    with pytest.raises(RuntimeError, match="BUILD_ERROR"):
        deploy.wait_for_revision(api, "space", "nova")


def test_separate_packages():
    ui = {op.path_in_repo for op in deploy.operations("ui")}
    api = {op.path_in_repo for op in deploy.operations("api")}
    assert ui == {"app.py", "providers.py", "Dockerfile", "README.md", "requirements.txt"}
    assert ui & api == {"Dockerfile"}
    assert {"deployment/release.json", "src/address_standardizer/api.py"} <= api
