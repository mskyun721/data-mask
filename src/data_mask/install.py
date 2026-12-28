"""Claude Code 사용자 설정에 hook 을 등록하고 스킬을 설치한다. 다른 hook 은 건드리지 않는다."""
import json
import os
import shutil
import stat
from pathlib import Path

from .config import home, load_config

HOOK_NAME = "data-mask-hook"
MATCHER = "Read|Edit|Write|NotebookEdit|Grep|Glob|Bash"
TIMEOUTS = {"UserPromptSubmit": 120, "PreToolUse": 120, "Stop": 120, "SessionStart": 30, "SessionEnd": 30}
SKILL_SOURCE = Path(__file__).parent / "skill" / "SKILL.md"


def _command() -> str:
    return shutil.which(HOOK_NAME) or HOOK_NAME


def _is_ours(entry: object) -> bool:
    return isinstance(entry, dict) and any(
        isinstance(h, dict) and str(h.get("command", "")).endswith(HOOK_NAME) for h in entry.get("hooks", []))


def _without_ours(entries: list) -> list:
    """우리 hook 만 뺀다. 같은 항목에 다른 hook 이 함께 있으면 그 hook 은 남긴다."""
    kept = []
    for entry in entries:
        if not _is_ours(entry):
            kept.append(entry)
            continue
        others = [h for h in entry.get("hooks", [])
                  if not (isinstance(h, dict) and str(h.get("command", "")).endswith(HOOK_NAME))]
        if others:
            rest = {k: v for k, v in entry.items() if k != "hooks"}
            if rest.get("matcher") == MATCHER:
                del rest["matcher"]
            kept.append({**rest, "hooks": others})
    return kept


def _entry(event: str) -> dict:
    entry = {"hooks": [{"type": "command", "command": _command(), "timeout": TIMEOUTS[event]}]}
    return {"matcher": MATCHER, **entry} if event == "PreToolUse" else entry


def _load(settings_path: Path) -> dict:
    if not settings_path.is_file():
        return {}
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise ValueError(f"{settings_path} 이 올바른 JSON 이 아니어서 건드리지 않았습니다.") from None
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise ValueError(f"{settings_path} 의 형식을 알 수 없어 건드리지 않았습니다.")
    return data


def _desired(data: dict) -> dict:
    result = json.loads(json.dumps(data))
    hooks = result.setdefault("hooks", {})
    for event in TIMEOUTS:
        hooks[event] = _without_ours(hooks.get(event, [])) + [_entry(event)]
    return result


def _skill_target(skills_dir: Path) -> Path:
    return skills_dir / "data-mask" / "SKILL.md"


def plan_install(settings_path: Path, skills_dir: Path) -> list[str]:
    data = _load(settings_path)
    desired = _desired(data)
    lines = [f"{settings_path}: {event} hook 추가" for event in TIMEOUTS
             if data.get("hooks", {}).get(event) != desired["hooks"][event]]
    target = _skill_target(skills_dir)
    if not target.is_file() or target.read_bytes() != SKILL_SOURCE.read_bytes():
        lines.append(f"{target}: 스킬 문서 설치")
    return lines


def apply_install(settings_path: Path, skills_dir: Path) -> None:
    data = _load(settings_path)
    desired = _desired(data)
    if desired != data:
        backup = Path(str(settings_path) + ".data-mask.bak")
        if settings_path.is_file() and not backup.exists():
            shutil.copy2(settings_path, backup)
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(json.dumps(desired, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    target = _skill_target(skills_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SKILL_SOURCE, target)


def apply_uninstall(settings_path: Path, skills_dir: Path) -> None:
    data = _load(settings_path)
    hooks = data.get("hooks", {})
    for event in list(hooks):
        hooks[event] = _without_ours(hooks[event])
        if not hooks[event]:
            del hooks[event]
    if "hooks" in data and not hooks:
        del data["hooks"]
    if settings_path.is_file():
        settings_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    shutil.rmtree(skills_dir / "data-mask", ignore_errors=True)


def doctor(settings_path: Path, skills_dir: Path) -> list[tuple[str, bool, str]]:
    from . import clipboard
    results = []
    exe = shutil.which(HOOK_NAME)
    results.append(("실행 파일", bool(exe), exe or f"{HOOK_NAME} 를 PATH 에서 찾지 못함"))
    try:
        hooks = _load(settings_path).get("hooks", {})
        registered = [e for e in TIMEOUTS if any(_is_ours(x) for x in hooks.get(e, []))]
        results.append(("hook 등록", len(registered) == len(TIMEOUTS), f"{len(registered)}/{len(TIMEOUTS)} ({settings_path})"))
    except ValueError as error:
        results.append(("hook 등록", False, str(error)))
    target = _skill_target(skills_dir)
    results.append(("스킬", target.is_file(), str(target)))
    base = home()
    mode = stat.S_IMODE(os.stat(base).st_mode)
    results.append(("데이터 폴더 권한", mode == 0o700, f"{base} ({oct(mode)})"))
    work_dirs = load_config().work_dirs
    results.append(("작업 폴더 설정", bool(work_dirs), ", ".join(map(str, work_dirs)) or
                    "없음: `data-mask config work-dir add <폴더>` 필요"))
    reader = clipboard._commands()[0][0]
    results.append(("클립보드", bool(shutil.which(reader)), reader))
    return results
