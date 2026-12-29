import json

from conftest import make_workbook
from data_mask import hook
from data_mask.hook import run
from data_mask.jobs import Job, active_job


def ev(prompt, cwd, sid="s1"):
    return {"hook_event_name": "UserPromptSubmit", "session_id": sid, "cwd": str(cwd), "prompt": prompt}


def dump(result):
    return json.dumps(result, ensure_ascii=False)


def customers(work):
    return make_workbook(work / "고객 목록.xlsx", {"S": [["이름", "연락처", "상태"], ["홍길동", "010-1234-5678", "미납"]]})


def test_outside_work_dirs_is_noop(work, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    assert run(ev("hong@example.com 확인", other)) == {}
    assert Job.all() == []


def test_first_time_layout_blocks_then_passes(work):
    src = customers(work)
    prompt = f'"{src}" 미납만 정리해줘'
    first = run(ev(prompt, work))
    assert first["decision"] == "block" and first["hookSpecificOutput"]["suppressOriginalPrompt"] is True
    assert "이름 → NAME" in first["reason"] and "상태 → 유지" in first["reason"] and "홍길동" not in first["reason"]
    second = run(ev(prompt, work))
    context = second["hookSpecificOutput"]["additionalContext"]
    masked = Job.find("s1").masked_for(src)
    assert masked.is_file() and str(masked) in context and "홍길동" not in dump(second)
    assert "NAME 1" in second["systemMessage"] and "NAME" not in context     # 판정·건수는 사용자 화면에만
    third = run(ev(f'"{src}" 다시 정리', work, sid="s2"))
    assert "decision" not in third and str(Job.find("s2").masked_for(src)) in dump(third)


def test_different_prompt_does_not_approve(work):
    src = customers(work)
    assert run(ev(f'"{src}" 정리', work))["decision"] == "block"
    assert run(ev(f'"{src}" 다른 요청', work))["decision"] == "block"


def test_context_is_short_and_intro_once(work):
    files = [make_workbook(work / f"f{i}.xlsx", {"S": [["이름", "상태"], ["홍길동", "x"]]}) for i in range(40)]
    prompt = " ".join(str(f) for f in files) + " 합쳐줘"
    run(ev(prompt, work))
    first = run(ev(prompt, work))["hookSpecificOutput"]["additionalContext"]
    assert len(first) <= 1500 and "외 " in first and "표식" in first
    again = run(ev(f"{files[0]} 다시", work))["hookSpecificOutput"]["additionalContext"]
    assert "표식" not in again and len(again) < len(first)


def test_text_file_needs_no_confirmation(work):
    log = work / "app.log"
    log.write_text("user=홍길동 from 10.20.3.14\n", encoding="utf-8")
    result = run(ev("app.log 에서 오류 찾아줘", work))
    assert "decision" not in result
    assert Job.find("s1").masked_for(log).read_text(encoding="utf-8") == "user=MASK_NAME_1 from MASK_IP_1\n"


def test_paste_block_puts_masked_text_on_clipboard(work, fake_clipboard):
    result = run(ev("이 로그 봐줘\nlogin user=홍길동 from 10.20.3.14", work))
    assert result["decision"] == "block" and result["hookSpecificOutput"]["suppressOriginalPrompt"] is True
    assert fake_clipboard["text"] == "이 로그 봐줘\nlogin user=MASK_NAME_1 from MASK_IP_1"
    assert "홍길동" not in dump(result) and "10.20.3.14" not in dump(result)


def test_masked_paste_passes(work, fake_clipboard):
    run(ev("user=홍길동", work))
    assert run(ev(fake_clipboard["text"], work)).get("decision") is None


def test_nomask_first_line_passes_text_but_still_masks_files(work, fake_clipboard):
    log = work / "app.log"
    log.write_text("x\n", encoding="utf-8")
    result = run(ev("#nomask\napp.log 와 hong@example.com 확인", work))
    assert "decision" not in result and fake_clipboard["text"] is None
    assert Job.find("s1").masked_for(log) is not None


def test_path_in_prompt_is_not_treated_as_paste(work, fake_clipboard):
    log = work / "api.corp.example.log"
    log.write_text("x\n", encoding="utf-8")
    assert "decision" not in run(ev(f"{log} 분석", work))


def test_clipboard_unavailable_writes_file(work, monkeypatch):
    from data_mask import clipboard

    def fail(text):
        raise clipboard.ClipboardUnavailable("pbcopy")
    monkeypatch.setattr(clipboard, "write", fail)
    result = run(ev("user=홍길동", work))
    saved = Job.find("s1").work_dir / "paste-1.txt"
    assert result["decision"] == "block" and str(saved) in result["reason"]
    assert saved.read_text(encoding="utf-8") == "user=MASK_NAME_1"


def test_unsupported_file_blocks_with_reason(work):
    bad = work / "bad.xlsx"
    bad.write_bytes(b"not a workbook")
    result = run(ev("bad.xlsx 정리", work))
    assert result["decision"] == "block" and "bad.xlsx" in result["reason"]


def test_refresh_when_original_changed(work):
    import os
    log = work / "app.log"
    log.write_text("user=홍길동\n", encoding="utf-8")
    run(ev("app.log 봐줘", work))
    log.write_text("user=김철수\nuser=홍길동\n", encoding="utf-8")
    os.utime(log, ns=(9, 9))
    run(ev("app.log 다시", work))
    assert Job.find("s1").masked_for(log).read_text(encoding="utf-8") == "user=MASK_NAME_2\nuser=MASK_NAME_1\n"


def test_internal_error_blocks(work, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("홍길동 in traceback")
    monkeypatch.setattr(hook, "mask_into_job", boom)
    (work / "app.log").write_text("x\n", encoding="utf-8")
    result = run(ev("app.log 봐줘", work))
    assert result["decision"] == "block" and "홍길동" not in dump(result)


def test_sets_active_job(work):
    run(ev("안녕", work, sid="abc"))
    assert active_job().id == "abc"
