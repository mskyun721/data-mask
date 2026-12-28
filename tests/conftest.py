import pytest


@pytest.fixture
def home(tmp_path, monkeypatch):
    path = tmp_path / "home"
    monkeypatch.setenv("DATA_MASK_HOME", str(path))
    return path


@pytest.fixture
def vault(tmp_path):
    from data_mask.vault import Vault
    with Vault(tmp_path / "vault.db") as v:
        yield v


@pytest.fixture
def cfg():
    from data_mask.config import Config
    return Config.default()
