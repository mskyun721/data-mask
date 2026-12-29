"""전체 검토에서 나온 문제의 재현 테스트."""
import datetime
import io
import json
import sys

import pytest
from openpyxl import load_workbook

from conftest import make_workbook
from data_mask.cli import main
from data_mask.config import Layout, approve_layout, load_config
from data_mask.csvmask import mask_csv, unmask_csv
from data_mask.files import layout_signature
from data_mask.hook import run
from data_mask.jobs import Job, active_job, mask_into_job, sweep
from data_mask.kinds import Kind
from data_mask.textmask import count_tokens, unmask_text


def tool(name, tool_input, cwd, sid="s1"):
    return {"hook_event_name": "PreToolUse", "session_id": sid, "cwd": str(cwd), "tool_name": name,
            "tool_input": tool_input}


def denied(result):
    return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


def command_of(result):
    return result["hookSpecificOutput"]["updatedInput"]["command"]


@pytest.fixture
def data(work):
    folder = work / "data"
    folder.mkdir()
    src = folder / "cust.csv"
    src.write_text("이름,상태\n홍길동,미납\n", encoding="utf-8")
    approve_layout(layout_signature(src), Layout())
    job = Job.open("s1")
    mask_into_job(job, src, load_config())
    return work, src, job


# 1. cd 뒤의 상대 경로
def test_cd_then_relative_path_is_rewritten(data):
    work, src, job = data
    masked = str(job.masked_for(src))
    assert masked in command_of(run(tool("Bash", {"command": "cd data && head -5 cust.csv"}, work)))
    code = f"cd {work}/data && python3 -c \"import pandas as pd; pd.read_csv('cust.csv')\""
    assert masked in command_of(run(tool("Bash", {"command": code}, work)))


def test_relative_escape_to_vault_denied(data):
    work, _, job = data
    assert denied(run(tool("Bash", {"command": f"cd {job.work_dir} && sqlite3 ../vault.db .dump"}, work)))


# 2. 종류와 맞지 않는 값이 든 컬럼
def test_value_not_fitting_column_kind_is_still_masked(tmp_path, vault, cfg):
    src = tmp_path / "a.csv"
    src.write_text("이름,연락처\n김철수,kim1@example.com\n이영희,lee1@example.com\n박민수,hong@example.com\n", encoding="utf-8")
    mask_csv(src, tmp_path / "m.csv", vault, cfg)
    masked = (tmp_path / "m.csv").read_text(encoding="utf-8")
    assert "example.com" not in masked
    rows = masked.splitlines()
    assert len({rows[1].split(",")[1], rows[2].split(",")[1], rows[3].split(",")[1]}) == 3
    unmask_csv(tmp_path / "m.csv", tmp_path / "r.csv", vault)
    assert (tmp_path / "r.csv").read_bytes() == src.read_bytes()


# 3. 폴더 목록 함수
def test_listing_call_needs_literal_under_job_dirs(data):
    work, _, job = data
    leak = f"python3 -c \"import glob; open('{job.work_dir}/all.csv','w').write(str(glob.glob('data/*.csv')))\""
    assert denied(run(tool("Bash", {"command": leak}, work)))
    fine = f"python3 -c \"import glob; print(glob.glob('{job.masked_dir}/*.csv'))\""
    assert not denied(run(tool("Bash", {"command": fine}, work)))


def test_script_content_is_checked(data):
    work, src, job = data
    script = str(job.work_dir / "merge.py")
    listing = "import glob, pandas as pd\nfor f in glob.glob('data/*.csv'):\n    pd.read_csv(f)\n"
    assert denied(run(tool("Write", {"file_path": script, "content": listing}, work)))
    other = work / "data" / "other.csv"
    other.write_text("성명,주소\n김철수,서울\n", encoding="utf-8")       # 승인되지 않은 양식
    assert denied(run(tool("Write", {"file_path": script, "content": "pd.read_csv('data/other.csv')\n"}, work)))
    ok = run(tool("Write", {"file_path": script, "content": "pd.read_csv('data/cust.csv')\n"}, work))
    assert str(job.masked_for(src)) in ok["hookSpecificOutput"]["updatedInput"]["content"]


# 4. 작업 폴더 밖의 문서 형식
def test_document_formats_denied_anywhere(data, tmp_path):
    work, _, _ = data
    outside = tmp_path / "downloads"
    outside.mkdir()
    for name in ["고객.xls", "보고.docx", "스캔.pdf", "명단.hwp"]:
        (outside / name).write_bytes(b"x")
        assert denied(run(tool("Read", {"file_path": str(outside / name)}, work))), name
    (outside / "notes.h").write_text("x")
    assert run(tool("Read", {"file_path": str(outside / "notes.h")}, work)) == {}


# 5. hook 실행 파일의 오류·시간 초과
def test_hook_entry_blocks_when_hook_crashes(work, monkeypatch, capsys):
    from data_mask import hook, hookmain

    def boom(event):
        raise RuntimeError("홍길동")
    monkeypatch.setattr(hook, "run", boom)
    event = {"hook_event_name": "PreToolUse", "cwd": str(work), "session_id": "s", "tool_name": "Bash",
             "tool_input": {"command": "ls"}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    assert hookmain.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny" and "홍길동" not in json.dumps(out, ensure_ascii=False)


def test_hook_entry_blocks_on_deadline(work, monkeypatch, capsys):
    import time

    from data_mask import hook, hookmain
    monkeypatch.setattr(hookmain, "DEADLINE_SECONDS", 1)
    monkeypatch.setattr(hook, "run", lambda event: time.sleep(5) or {})
    event = {"hook_event_name": "UserPromptSubmit", "cwd": str(work), "session_id": "s", "prompt": "x"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    hookmain.main()
    assert json.loads(capsys.readouterr().out)["decision"] == "block"


# 6. 다른 세션의 작업 삭제와 표식 번호 재사용
def test_sweep_uses_last_activity(home):
    now = datetime.datetime(2026, 12, 28, 12, 0)
    job = Job.open("long", now=now - datetime.timedelta(hours=30))
    job.touch(now - datetime.timedelta(hours=1))
    job.close()
    Job.open("idle", now=now - datetime.timedelta(hours=30)).close()
    assert sweep(now) == ["idle"] and Job.find("long") is not None


def test_recreated_job_does_not_reuse_token_numbers(home):
    job = Job.open("s1")
    old = job.vault.token_for(Kind.NAME, "원래사람")
    job.vault.commit()
    job.delete()
    again = Job.open("s1")
    new = again.vault.token_for(Kind.NAME, "다른사람")
    assert new != old and again.vault.restore_value(old) is None


def test_job_without_created_does_not_break_sweep(home):
    job = Job.open("x")
    job.set_meta("created", None)
    job.set_meta("last_used", None)
    job.close()
    sweep(datetime.datetime.now())


# 7. 지원 형식 밖의 결과 파일
def test_markdown_result_is_restored_before_delete(data):
    work, _, job = data
    (job.work_dir / "report.md").write_text("# 결과\n- MASK_NAME_1: 미납\n", encoding="utf-8")
    (job.work_dir / "merge.py").write_text("print('MASK_NAME_1')\n", encoding="utf-8")
    run({"hook_event_name": "SessionEnd", "session_id": "s1", "cwd": str(work), "reason": "other"})
    assert (work / "data" / "report.md").read_text(encoding="utf-8") == "# 결과\n- 홍길동: 미납\n"
    assert not (work / "data" / "merge.py").exists() and Job.find("s1") is None


# 8. 붙어 있는 표식
def test_joined_tokens(vault):
    name, phone = vault.token_for(Kind.NAME, "가나다"), vault.token_for(Kind.PHONE, "010-1234-5678")
    assert unmask_text(f"{name}_{phone} key_{name}", vault) == ("가나다_010-1234-5678 key_가나다", 3, 0)
    assert count_tokens(f"key_{name}") == 1 and count_tokens("XMASK_IP_3") == 0


# 9. 컬럼 규칙 저장
def test_column_options_persist_for_refresh_and_hook(work):
    import os
    src = work / "a.csv"
    src.write_text("사번,이름\nE001,홍길동\n", encoding="utf-8")
    assert main(["mask", str(src), "--mask-col", "사번=EMPNO"]) == 0
    src.write_text("사번,이름\nE001,홍길동\nE777777,김철수\n", encoding="utf-8")
    os.utime(src, ns=(7, 7))
    result = run({"hook_event_name": "UserPromptSubmit", "session_id": "s9", "cwd": str(work), "prompt": "a.csv 정리"})
    assert "decision" not in result                                   # 규칙을 준 양식은 승인된 것으로 본다
    assert "E777777" not in Job.find("s9").masked_for(src).read_text(encoding="utf-8")
    assert "사번 → EMPNO" in result["systemMessage"]


# 10. 명령줄 오류 메시지
def test_cli_error_message_has_no_values(home, tmp_path, capsys):
    src = tmp_path / "a.csv"
    src.write_text("이름\n홍\x0b길동\n", encoding="utf-8")
    main(["mask", str(src)])
    result = make_workbook(active_job().work_dir / "r.xlsx", {"S": [["이름"], ["MASK_NAME_1"]]})
    code = main(["unmask", str(result)])
    captured = capsys.readouterr()
    assert "길동" not in captured.out + captured.err
    assert code == 0 and load_workbook(tmp_path / "r.xlsx")["S"]["A2"].value == "홍길동"


def test_cli_unexpected_error_is_generic(home, monkeypatch, capsys):
    from data_mask import cli

    def boom(args):
        raise RuntimeError("홍길동")
    monkeypatch.setattr(cli, "_cmd_status", boom)
    assert main(["status"]) == 1
    assert "홍길동" not in capsys.readouterr().err


# 15. 다른 hook 과 한 항목을 같이 쓰는 경우
def test_uninstall_keeps_neighbour_hook_in_same_entry(tmp_path, home):
    from data_mask.install import apply_install, apply_uninstall
    settings = tmp_path / "settings.json"
    apply_install(settings, tmp_path / "skills")
    data = json.loads(settings.read_text())
    data["hooks"]["Stop"][0]["hooks"].insert(0, {"type": "command", "command": "my-guard"})
    settings.write_text(json.dumps(data))
    apply_uninstall(settings, tmp_path / "skills")
    assert json.loads(settings.read_text()) == {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "my-guard"}]}]}}
