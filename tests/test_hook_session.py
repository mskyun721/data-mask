import datetime
import json

from openpyxl import load_workbook

from conftest import make_workbook
from data_mask.config import Layout, approve_layout, load_config
from data_mask.files import layout_signature
from data_mask.hook import run
from data_mask.jobs import Job, mask_into_job


def event(name, cwd, sid="s1", **extra):
    return {"hook_event_name": name, "session_id": sid, "cwd": str(cwd), **extra}


def prepared(work, sid="s1"):
    src = make_workbook(work / "고객.xlsx", {"S": [["이름", "상태"], ["홍길동", "미납"]]})
    approve_layout(layout_signature(src), Layout())
    job = Job.open(sid)
    mask_into_job(job, src, load_config())
    return src, job


def test_stop_restores_results_automatically(work):
    src, job = prepared(work)
    result = job.work_dir / "미납.xlsx"
    result.write_bytes(job.masked_for(src).read_bytes())
    response = run(event("Stop", work))
    restored = work / "미납.xlsx"
    assert load_workbook(restored)["S"]["A2"].value == "홍길동"
    assert str(restored) in response["systemMessage"] and "홍길동" not in json.dumps(response, ensure_ascii=False)
    assert "hookSpecificOutput" not in response and "decision" not in response      # 모델에게는 아무것도 전달하지 않음
    assert Job.find("s1").pending_results() == []
    assert run(event("Stop", work)) == {}                                          # 바뀐 것이 없으면 조용히 끝남


def test_stop_reports_unknown_tokens(work):
    _, job = prepared(work)
    (job.work_dir / "r.csv").write_text("이름\nMASK_NAME_1\nMASK_NAME_9\n", encoding="utf-8")
    assert "1건" in run(event("Stop", work))["systemMessage"]


def test_session_end_deletes_job(work):
    _, job = prepared(work)
    root = job.root
    assert run(event("SessionEnd", work, reason="prompt_input_exit")) == {}
    assert not root.exists()


def test_session_end_restores_pending_then_deletes(work):
    src, job = prepared(work)
    (job.work_dir / "r.csv").write_text("이름\nMASK_NAME_1\n", encoding="utf-8")
    root = job.root
    run(event("SessionEnd", work, reason="other"))
    assert (work / "r.csv").read_text(encoding="utf-8") == "이름\n홍길동\n" and not root.exists()


def test_session_end_keeps_job_when_restore_fails(work):
    _, job = prepared(work)
    (job.work_dir / "broken.xlsx").write_bytes(b"not a workbook")
    root = job.root
    run(event("SessionEnd", work, reason="other"))
    assert root.exists()
    message = run(event("SessionStart", work, sid="s2", source="startup"))["systemMessage"]
    assert str(root) in message and "hookSpecificOutput" not in run(event("SessionStart", work, sid="s2"))


def test_session_start_sweeps_old_jobs(work):
    now = datetime.datetime.now()
    Job.open("old", now=now - datetime.timedelta(hours=25)).close()
    Job.open("fresh", now=now - datetime.timedelta(hours=1)).close()
    run(event("SessionStart", work, sid="s3", source="startup"))
    assert Job.find("old") is None and Job.find("fresh") is not None


def test_session_events_outside_work_dirs_do_nothing(work, tmp_path):
    _, job = prepared(work)
    other = tmp_path / "elsewhere"
    other.mkdir()
    assert run(event("SessionEnd", other)) == {} and job.root.exists()
