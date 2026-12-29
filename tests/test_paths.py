import shlex

from data_mask.paths import extract_paths, rewrite_command


def found(text, cwd):
    return [(p.name, text[s:e]) for p, s, e in extract_paths(text, cwd)]


def test_extract_forms(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "data").mkdir()
    for name in ["a.xlsx", "고객 목록.xlsx", "b.csv"]:
        (tmp_path / "data" / name).write_text("x")
    cwd = tmp_path / "data"
    assert found("a.xlsx 정리해줘", cwd) == [("a.xlsx", "a.xlsx")]
    assert found("./a.xlsx를 b.csv와 합쳐줘", cwd) == [("a.xlsx", "./a.xlsx"), ("b.csv", "b.csv")]
    assert found(f'"{cwd}/고객 목록.xlsx" 미납만', cwd) == [("고객 목록.xlsx", f"{cwd}/고객 목록.xlsx")]
    assert found("~/data/고객 목록.xlsx 미납만 정리", cwd) == [("고객 목록.xlsx", "~/data/고객 목록.xlsx")]
    assert found(r"고객\ 목록.xlsx 열어줘", cwd) == [("고객 목록.xlsx", r"고객\ 목록.xlsx")]
    assert found("pd.read_excel('a.xlsx')", cwd) == [("a.xlsx", "a.xlsx")]
    assert found("없는파일.xlsx 과 그냥 문장.", cwd) == []


def test_rewrite_command_forms(tmp_path):
    cwd = tmp_path / "data"
    cwd.mkdir()
    src = cwd / "고객 목록.xlsx"
    src.write_text("x")
    masked = tmp_path / "jobs" / "masked" / "고객_목록.xlsx"
    mapping = {src: masked}
    for command in [f"head {shlex.quote(str(src))}", "head './고객 목록.xlsx'", r"head 고객\ 목록.xlsx",
                    f'python3 -c "import pandas as pd; pd.read_excel(\'{src}\')"']:
        out = rewrite_command(command, mapping, cwd)
        assert str(masked) in out and "고객 목록.xlsx" not in out, command


def test_rewrite_does_not_touch_other_names(tmp_path):
    cwd = tmp_path
    (cwd / "a.csv").write_text("x")
    out = rewrite_command("cat a.csv data.csv mya.csv", {cwd / "a.csv": tmp_path / "m" / "a.csv"}, cwd)
    assert out == f"cat {tmp_path / 'm' / 'a.csv'} data.csv mya.csv"
