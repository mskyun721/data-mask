import pytest
from openpyxl import load_workbook

from conftest import make_workbook
from data_mask import clipboard
from data_mask.cli import main
from data_mask.config import load_config, load_terms
from data_mask.jobs import Job, active_job


def make_csv(path, text):
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def fake_clipboard(monkeypatch):
    box = {"text": ""}
    monkeypatch.setattr(clipboard, "read", lambda: box["text"])
    monkeypatch.setattr(clipboard, "write", lambda text: box.__setitem__("text", text))
    return box


def test_mask_prints_no_values(home, tmp_path, capsys):
    src = make_csv(tmp_path / "a.csv", "이름,연락처\n홍길동,010-1234-5678\n")
    assert main(["mask", str(src)]) == 0
    out = capsys.readouterr().out
    assert "홍길동" not in out and "010-1234-5678" not in out
    assert "NAME" in out and "a.csv" in out and str(active_job().masked_for(src)) in out


def test_mask_column_options(home, tmp_path, capsys):
    src = make_csv(tmp_path / "a.csv", "사번,이름\nE001,홍길동\n")
    assert main(["mask", str(src), "--mask-col", "사번=EMPNO", "--keep-col", "이름"]) == 0
    assert active_job().masked_for(src).read_text(encoding="utf-8").splitlines()[1] == "MASK_EMPNO_1,홍길동"


def test_unmask_writes_next_to_original_without_overwrite(home, tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    src = make_workbook(data / "고객.xlsx", {"S": [["이름"], ["홍길동"]]})
    main(["mask", str(src)])
    job = active_job()
    result = job.work_dir / "고객.xlsx"            # 모델이 원본과 같은 이름으로 결과를 저장한 경우
    result.write_bytes(job.masked_for(src).read_bytes())
    capsys.readouterr()
    assert main(["unmask", str(result)]) == 0
    out = capsys.readouterr().out
    restored = data / "고객 (2).xlsx"
    assert restored.is_file() and str(restored) in out and "홍길동" not in out
    assert load_workbook(restored)["S"]["A2"].value == "홍길동"
    assert load_workbook(src)["S"]["A2"].value == "홍길동"           # 원본은 그대로
    assert active_job().outputs() == [restored] and active_job().pending_results() == []


def test_unmask_again_reuses_own_output(home, tmp_path):
    src = make_csv(tmp_path / "a.csv", "이름\n홍길동\n")
    main(["mask", str(src)])
    result = active_job().work_dir / "merged.csv"
    result.write_text("이름\nMASK_NAME_1\n", encoding="utf-8")
    main(["unmask", str(result)])
    result.write_text("이름,상태\nMASK_NAME_1,ok\n", encoding="utf-8")
    main(["unmask", str(result)])
    assert (tmp_path / "merged.csv").read_text(encoding="utf-8") == "이름,상태\n홍길동,ok\n"
    assert not (tmp_path / "merged (2).csv").exists()


def test_unmask_exit_code_on_unknown_tokens(home, tmp_path, capsys):
    src = make_csv(tmp_path / "a.csv", "이름\n홍길동\n")
    main(["mask", str(src)])
    result = active_job().work_dir / "r.csv"
    result.write_text("이름\nMASK_NAME_1\nMASK_NAME_77\n", encoding="utf-8")
    assert main(["unmask", str(result)]) == 2
    assert "1" in capsys.readouterr().out


def test_unmask_report_flag(home, tmp_path):
    a = make_csv(tmp_path / "a.csv", "이메일\nHong@Example.com\nhong@example.com\n")
    main(["mask", str(a)])
    result = active_job().work_dir / "r.csv"
    result.write_text("이메일\nMASK_EMAIL_1\n", encoding="utf-8")
    main(["unmask", str(result)])
    assert not (tmp_path / "r.csv.variants.txt").exists()
    main(["unmask", str(result), "--report"])
    assert "Hong@Example.com" in (tmp_path / "r.csv.variants.txt").read_text(encoding="utf-8")


def test_unmask_after_finish_fails(home, tmp_path, capsys):
    src = make_csv(tmp_path / "a.csv", "이름\n홍길동\n")
    main(["mask", str(src)])
    result = tmp_path / "r.csv"
    result.write_text("이름\nMASK_NAME_1\n", encoding="utf-8")
    assert main(["finish"]) == 0 and Job.all() == []
    assert main(["unmask", str(result)]) == 1


def test_paste_and_unmask_clipboard(home, fake_clipboard, capsys):
    fake_clipboard["text"] = "user=홍길동 from 10.20.3.14"
    assert main(["paste"]) == 0
    assert fake_clipboard["text"] == "user=MASK_NAME_1 from MASK_IP_1"
    assert "홍길동" not in capsys.readouterr().out
    fake_clipboard["text"] = "MASK_NAME_1 님이 MASK_IP_1 에서 접속"
    assert main(["unmask", "--clipboard"]) == 0
    assert fake_clipboard["text"] == "홍길동 님이 10.20.3.14 에서 접속"


def test_dict_commands_and_tty_guard(home, capsys):
    assert main(["dict", "add", "service-a", "가나상사"]) == 0
    assert load_terms() == ["service-a", "가나상사"]
    capsys.readouterr()
    assert main(["dict", "list"]) == 1                      # 표준 출력이 터미널이 아님
    assert "service-a" not in capsys.readouterr().out
    assert main(["dict", "remove", "service-a"]) == 0 and load_terms() == ["가나상사"]
    assert main(["dict", "clear"]) == 0 and load_terms() == []


def test_rule_commands(home, tmp_path, capsys):
    assert main(["rule", "add", "EMPNO", "--pattern", r"E\d{6}", "--header", "사번,직원번호"]) == 0
    rule = load_config().rules[0]
    assert (rule.name, rule.pattern, rule.headers) == ("EMPNO", r"E\d{6}", ["사번", "직원번호"])
    assert main(["rule", "add", "empno"]) == 1 and main(["rule", "add", "NAME", "--header", "x"]) == 1
    assert main(["rule", "add", "BAD", "--pattern", "("]) == 1
    assert main(["rule", "list"]) == 0 and "EMPNO" in capsys.readouterr().out
    src = make_csv(tmp_path / "a.csv", "직원번호,메모\n77,E001234 문의\n")
    main(["mask", str(src)])
    assert active_job().masked_for(src).read_text(encoding="utf-8").splitlines()[1] == "MASK_EMPNO_1,MASK_EMPNO_2 문의"
    assert main(["rule", "remove", "EMPNO"]) == 0 and load_config().rules == []


def test_finish_and_status(home, tmp_path, capsys):
    src = make_csv(tmp_path / "a.csv", "이름\n홍길동\n")
    main(["mask", str(src), "--job", "one"])
    main(["mask", str(src), "--job", "two"])
    capsys.readouterr()
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "one" in out and "two" in out and "홍길동" not in out
    assert main(["finish", "--job", "one"]) == 0 and [j.id for j in Job.all()] == ["two"]
    assert main(["finish", "--all"]) == 0 and Job.all() == []


def test_config_work_dir_and_exclude(home, tmp_path):
    assert main(["config", "work-dir", "add", str(tmp_path)]) == 0
    assert load_config().work_dirs == [tmp_path]
    assert main(["config", "exclude-domain", "add", "github.com"]) == 0
    assert load_config().exclude_domains == {"github.com"}
    assert main(["config", "work-dir", "remove", str(tmp_path)]) == 0 and load_config().work_dirs == []
    assert main(["config", "show"]) == 0
