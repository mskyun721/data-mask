"""hook 실행 파일. 작업 폴더 밖의 세션에서는 무거운 모듈을 불러오지 않고 바로 끝낸다."""
import json
import signal
import sys
from pathlib import Path

DEADLINE_SECONDS = 100  # 등록한 hook 제한 시간(120초)보다 먼저 스스로 멈추고 차단 응답을 낸다
ERROR_REASON = "data-mask: 처리하지 못해 원본 보호를 위해 막았습니다. `data-mask doctor` 로 점검하십시오."


def _blocked(event_name) -> dict:
    if event_name == "UserPromptSubmit":
        return {"decision": "block", "reason": ERROR_REASON,
                "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True}}
    if event_name == "PreToolUse":
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": ERROR_REASON}}
    return {}


def _on_deadline(signum, frame):
    raise TimeoutError


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except Exception:
        print("{}")  # 이벤트를 읽지 못하면 어느 세션인지 알 수 없어 관여하지 않는다
        return 0
    if not isinstance(event, dict):
        print("{}")
        return 0
    try:
        from .config import in_work_dirs, load_config
        inside = in_work_dirs(Path(event.get("cwd") or "."), load_config())
    except Exception:
        inside = True  # 설정을 읽지 못하면 보호가 필요한 세션으로 본다
    if not inside:
        print("{}")
        return 0
    timed = hasattr(signal, "SIGALRM")
    try:
        if timed:
            signal.signal(signal.SIGALRM, _on_deadline)
            signal.alarm(DEADLINE_SECONDS)
        from . import hook
        result = hook.run(event)
    except BaseException:  # 시간 초과와 불러오기 실패를 포함해 어떤 경우에도 통과시키지 않는다
        result = _blocked(event.get("hook_event_name"))
    finally:
        if timed:
            signal.alarm(0)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
