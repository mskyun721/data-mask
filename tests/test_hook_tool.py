import json
import shlex

import pytest

from conftest import make_workbook
from data_mask import hook
from data_mask.cli import do_unmask
from data_mask.config import Layout, approve_layout, home, load_config
from data_mask.files import layout_signature
from data_mask.hook import run
from data_mask.jobs import Job, mask_into_job


def tool(name, tool_input, cwd, sid="s1"):
    return {"hook_event_name": "PreToolUse", "session_id": sid, "cwd": str(cwd), "tool_name": name,
            "tool_input": tool_input}


def out(result):
    return result.get("hookSpecificOutput", {})


def denied(result):
    return out(result).get("permissionDecision") == "deny"


@pytest.fixture
def setup(work):
    """작업 폴더에 등록·마스킹된 엑셀 하나."""
    src = make_workbook(work / "고객 목록.xlsx", {"S": [["이름", "상태"], ["홍길동", "미납"]]})
    approve_layout(layout_signature(src), Layout())
    job = Job.open("s1")
    mask_into_job(job, src, load_config())
    return work, src, job.masked_for(src), job


def test_read_original_is_rewritten(setup):
    work, src, masked, _ = setup
    result = run(tool("Read", {"file_path": str(src), "limit": 10}, work))
    assert out(result)["updatedInput"] == {"file_path": str(masked), "limit": 10}
    assert "permissionDecision" not in out(result)


def test_bash_paths_rewritten(setup):
    work, src, masked, _ = setup
    for command in [f'python3 -c "import pandas as pd; pd.read_excel(\'{src}\')"', f"head {shlex.quote(str(src))}",
                    "head './고객 목록.xlsx'"]:
        updated = out(run(tool("Bash", {"command": command, "timeout": 5}, work)))["updatedInput"]
        assert str(masked) in updated["command"] and "고객 목록.xlsx" not in updated["command"]
        assert updated["timeout"] == 5


def test_script_content_rewritten(setup):
    work, src, masked, job = setup
    script = job.work_dir / "merge.py"
    result = run(tool("Write", {"file_path": str(script), "content": f"df = read('{src}')\n"}, work))
    assert out(result)["updatedInput"] == {"file_path": str(script), "content": f"df = read('{masked}')\n"}


def test_unseen_data_file_masked_on_the_fly(setup):
    work, _, _, job = setup
    same_layout = make_workbook(work / "2월.xlsx", {"S": [["이름", "상태"], ["김철수", "완납"]]})
    result = run(tool("Bash", {"command": "python3 x.py 2월.xlsx"}, work))
    assert str(job.masked_for(same_layout)) in out(result)["updatedInput"]["command"]
    new_layout = make_workbook(work / "new.xlsx", {"S": [["성명", "주소"], ["김철수", "서울"]]})
    assert denied(run(tool("Read", {"file_path": str(new_layout)}, work)))
    log = work / "app.log"
    log.write_text("user=홍길동\n", encoding="utf-8")
    assert out(run(tool("Read", {"file_path": str(log)}, work)))["updatedInput"]["file_path"] == str(job.masked_for(log))


def test_passthrough_and_denied_extensions(setup):
    work, _, _, _ = setup
    for name in ["run.py", "q.sql"]:
        (work / name).write_text("x")
        assert run(tool("Read", {"file_path": str(work / name)}, work)) == {}
    for name in ["old.xls", "memo.docx", "scan.pdf", "noext"]:
        (work / name).write_bytes(b"x")
        assert denied(run(tool("Read", {"file_path": str(work / name)}, work))), name
        assert denied(run(tool("Bash", {"command": f"cat {name}"}, work))), name


def test_masked_copy_is_read_only_and_work_dir_is_free(setup):
    work, src, masked, job = setup
    assert denied(run(tool("Edit", {"file_path": str(masked), "old_string": "a", "new_string": "b"}, work)))
    assert denied(run(tool("Write", {"file_path": str(src), "content": "x"}, work)))      # 원본 덮어쓰기
    assert run(tool("Write", {"file_path": str(job.work_dir / "out.csv"), "content": "x"}, work)) == {}
    assert run(tool("Read", {"file_path": str(masked)}, work)) == {}


def test_folder_level_bash_denied(setup):
    work, _, _, job = setup
    for command in ["cat *.xlsx", f"cat {work}/*", f"grep -r 홍 {work}", "find . -name '*.xlsx' -exec cat {} +",
                    "python3 -c \"import glob; print(glob.glob('*.xlsx'))\""]:
        assert denied(run(tool("Bash", {"command": command}, work))), command
    for command in ["ls", f"ls -la {work}", "ls *.xlsx", f"python3 {job.work_dir}/merge.py", "pwd",
                    f"python3 -c \"import glob; print(glob.glob('{job.masked_dir}/*'))\""]:
        assert not denied(run(tool("Bash", {"command": command}, work))), command


def test_grep_tool_on_work_folder_denied(setup):
    work, _, _, job = setup
    assert denied(run(tool("Grep", {"pattern": "홍"}, work)))
    assert denied(run(tool("Grep", {"pattern": "홍", "path": str(work)}, work)))
    assert not denied(run(tool("Grep", {"pattern": "MASK", "path": str(job.masked_dir)}, work)))
    assert not denied(run(tool("Glob", {"pattern": "*.xlsx"}, work)))


def test_home_dir_denied_except_own_job(setup):
    work, _, _, job = setup
    other = Job.open("other")
    for path in [job.root / "vault.db", home() / "terms.json", other.masked_dir / "a.csv", home()]:
        assert denied(run(tool("Read", {"file_path": str(path)}, work))), path
        assert denied(run(tool("Bash", {"command": f"sqlite3 {path} .dump"}, work))), path
    assert denied(run(tool("Bash", {"command": "cat ~/.data-mask/terms.json"}, work)))


def test_restored_output_denied(setup):
    work, _, masked, job = setup
    result = job.work_dir / "merged.xlsx"
    result.write_bytes(masked.read_bytes())
    restored = do_unmask(result, job, cwd=work).dst
    assert denied(run(tool("Read", {"file_path": str(restored)}, work)))
    assert denied(run(tool("Bash", {"command": f"python3 -c \"open('{restored}')\""}, work)))
    assert denied(run(tool("Bash", {"command": "head merged.xlsx"}, work)))


def test_data_mask_commands(setup):
    work, _, _, job = setup
    result = job.work_dir / "merged.csv"
    result.write_text("MASK_NAME_1\n")
    assert run(tool("Bash", {"command": f"data-mask unmask {result}"}, work)) == {}
    assert run(tool("Bash", {"command": "data-mask rule add EMPNO --header 사번"}, work)) == {}
    assert denied(run(tool("Bash", {"command": "data-mask dict list"}, work)))


def test_no_secret_in_any_response(setup):
    work, src, _, _ = setup
    responses = [run(tool("Read", {"file_path": str(src)}, work)), run(tool("Bash", {"command": "cat *.xlsx"}, work))]
    assert "홍길동" not in json.dumps(responses, ensure_ascii=False)


def test_error_in_pre_tool_denies(setup, monkeypatch):
    work, src, _, _ = setup

    def boom(*args, **kwargs):
        raise RuntimeError("홍길동")
    monkeypatch.setattr(hook, "extract_paths", boom)
    result = run(tool("Bash", {"command": "ls"}, work))
    assert denied(result) and "홍길동" not in json.dumps(result, ensure_ascii=False)
