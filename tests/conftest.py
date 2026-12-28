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


def make_workbook(path, sheets):
    """합성 통합 문서를 만든다. sheets: {시트 이름: [[행], ...]}"""
    from openpyxl import Workbook
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
    wb.save(path)
    return path


@pytest.fixture
def work(home, tmp_path):
    """작업 폴더로 등록된 디렉터리."""
    from data_mask.config import load_config, save_config
    folder = tmp_path / "work"
    folder.mkdir()
    cfg = load_config()
    cfg.work_dirs = [folder]
    save_config(cfg)
    return folder


@pytest.fixture
def fake_clipboard(monkeypatch):
    from data_mask import clipboard
    box = {"text": None}
    monkeypatch.setattr(clipboard, "read", lambda: box["text"])
    monkeypatch.setattr(clipboard, "write", lambda text: box.__setitem__("text", text))
    return box
