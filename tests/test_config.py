import stat

from data_mask.config import (Config, Layout, Rule, approve_layout, approved_layout, load_config,
                              load_terms, save_config, save_terms)


def test_home_mode(home, monkeypatch):
    from data_mask import config
    path = config.home()
    assert path == home and stat.S_IMODE(path.stat().st_mode) == 0o700


def test_config_roundtrip(home, tmp_path):
    cfg = load_config()
    assert cfg.work_dirs == [] and cfg.rules == []
    cfg.work_dirs = [tmp_path / "work"]
    cfg.exclude_domains = {"github.com"}
    cfg.rules = [Rule("EMPNO", r"E\d{6}", ["사번"])]
    save_config(cfg)
    again = load_config()
    assert again.work_dirs == [tmp_path / "work"] and again.exclude_domains == {"github.com"}
    assert again.rules == [Rule("EMPNO", r"E\d{6}", ["사번"])]
    assert stat.S_IMODE((home / "config.json").stat().st_mode) == 0o600


def test_terms_roundtrip_and_loaded_into_config(home):
    save_terms(["service-a"])
    assert load_terms() == ["service-a"] and load_config().terms == ["service-a"]
    assert stat.S_IMODE((home / "terms.json").stat().st_mode) == 0o600


def test_version_changes_with_rules_and_terms(home):
    before = load_config().version()
    save_terms(["service-a"])
    middle = load_config().version()
    cfg = load_config()
    cfg.rules = [Rule("EMPNO", r"E\d{6}", [])]
    assert len({before, middle, cfg.version()}) == 3


def test_layout_approval(home):
    assert approved_layout("abc") is None
    approve_layout("abc", Layout(header_row=2, mask_cols={"사번": "EMPNO"}, keep_cols={"이름"}))
    assert approved_layout("abc") == Layout(header_row=2, mask_cols={"사번": "EMPNO"}, keep_cols={"이름"})
