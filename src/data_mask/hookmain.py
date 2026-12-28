"""hook 실행 파일. 작업 폴더 밖의 세션에서는 무거운 모듈을 불러오지 않고 바로 끝낸다."""
import json
import sys
from pathlib import Path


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
        inside = True  # 설정을 읽지 못하면 보호가 필요한 세션으로 보고 hook.run 이 차단하게 한다
    if not inside:
        print("{}")
        return 0
    from .hook import run
    print(json.dumps(run(event), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
