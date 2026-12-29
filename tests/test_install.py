import json
import stat

from data_mask.install import apply_install, apply_uninstall, doctor, plan_install

EVENTS = ["UserPromptSubmit", "PreToolUse", "Stop", "SessionStart", "SessionEnd"]


def ours(settings, event):
    return [h for entry in settings["hooks"].get(event, []) for h in entry["hooks"]
            if h["command"].endswith("data-mask-hook")]


def test_install_adds_hooks_and_keeps_existing(tmp_path, home):
    settings = tmp_path / "settings.json"
    existing = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other-guard"}]}
    settings.write_text(json.dumps({"model": "x", "hooks": {"PreToolUse": [existing]}}))
    plan = plan_install(settings, tmp_path / "skills")
    assert any("PreToolUse" in line for line in plan)
    apply_install(settings, tmp_path / "skills")
    data = json.loads(settings.read_text())
    assert data["model"] == "x" and data["hooks"]["PreToolUse"][0] == existing
    for event in EVENTS:
        assert len(ours(data, event)) == 1, event
    assert data["hooks"]["PreToolUse"][1]["matcher"] == "Read|Edit|Write|NotebookEdit|Grep|Glob|Bash"
    assert ours(data, "SessionEnd")[0]["timeout"] == 30 and ours(data, "UserPromptSubmit")[0]["timeout"] == 120
    assert json.loads((tmp_path / "settings.json.data-mask.bak").read_text())["hooks"]["PreToolUse"] == [existing]


def test_install_is_idempotent_and_creates_settings(tmp_path, home):
    settings = tmp_path / "new" / "settings.json"
    apply_install(settings, tmp_path / "skills")
    apply_install(settings, tmp_path / "skills")
    data = json.loads(settings.read_text())
    assert all(len(ours(data, event)) == 1 for event in EVENTS)
    assert plan_install(settings, tmp_path / "skills") == []


def test_uninstall_removes_only_ours(tmp_path, home):
    settings = tmp_path / "settings.json"
    existing = {"matcher": "Bash", "hooks": [{"type": "command", "command": "other-guard"}]}
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [existing]}}))
    apply_install(settings, tmp_path / "skills")
    apply_uninstall(settings, tmp_path / "skills")
    assert json.loads(settings.read_text()) == {"hooks": {"PreToolUse": [existing]}}
    assert not (tmp_path / "skills" / "data-mask").exists()


def test_broken_settings_is_not_touched(tmp_path, home):
    settings = tmp_path / "settings.json"
    settings.write_text("{ broken")
    try:
        apply_install(settings, tmp_path / "skills")
    except ValueError:
        pass
    assert settings.read_text() == "{ broken"


def test_skill_installed_and_short(tmp_path, home):
    apply_install(tmp_path / "settings.json", tmp_path / "skills")
    text = (tmp_path / "skills" / "data-mask" / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\nname: data-mask\n") and len(text.splitlines()) <= 30


def test_doctor_reports(tmp_path, home):
    settings = tmp_path / "settings.json"
    before = {name: ok for name, ok, _ in doctor(settings, tmp_path / "skills")}
    assert before["hook 등록"] is False and before["작업 폴더 설정"] is False
    apply_install(settings, tmp_path / "skills")
    after = {name: ok for name, ok, _ in doctor(settings, tmp_path / "skills")}
    assert after["hook 등록"] and after["스킬"] and after["데이터 폴더 권한"]


def test_hook_entry_fast_path_outside_work_dirs(tmp_path, home, monkeypatch, capsys):
    import io
    import sys

    from data_mask import hookmain
    event = {"hook_event_name": "PreToolUse", "cwd": str(tmp_path), "session_id": "s", "tool_name": "Bash",
             "tool_input": {"command": "ls"}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event)))
    monkeypatch.delitem(sys.modules, "data_mask.hook", raising=False)
    assert hookmain.main() == 0 and capsys.readouterr().out.strip() == "{}"
    assert "data_mask.hook" not in sys.modules          # 작업 폴더 밖에서는 무거운 모듈을 불러오지 않음


def test_hook_entry_ignores_unreadable_input(tmp_path, home, monkeypatch, capsys):
    import io
    import sys

    from data_mask import hookmain
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    assert hookmain.main() == 0 and capsys.readouterr().out.strip() == "{}"
