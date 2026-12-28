"""Claude Code hook 처리. 오류가 나면 통과시키지 않고 차단한다."""
import datetime
import hashlib
import os
from pathlib import Path

from . import clipboard
from .cli import format_report
from .config import Config, Layout, approve_layout, approved_layout, home, load_config
from .files import SUPPORTED, TABULAR, headers_of, layout_signature
from .jobs import Job, mask_into_job, set_active, sweep
from .paths import extract_paths
from .tabular import describe, resolve_columns
from .textmask import KnownIndex, mask_known, mask_text
from .xlsxmask import UnsupportedFile

CONTEXT_LIMIT = 1500
ERROR_REASON = "data-mask: 처리 중 오류가 나서 원본 보호를 위해 막았습니다. `data-mask doctor` 로 점검하십시오."


def _real(path) -> Path:
    return Path(os.path.realpath(Path(path).expanduser()))


def in_work_dirs(cwd: Path, cfg: Config) -> bool:
    cwd = _real(cwd)
    return any(cwd.is_relative_to(_real(folder)) for folder in cfg.work_dirs)


def _block_prompt(reason: str) -> dict:
    return {"decision": "block", "reason": reason,
            "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "suppressOriginalPrompt": True}}


def _blocked(event_name: str | None, reason: str) -> dict:
    if event_name == "UserPromptSubmit":
        return _block_prompt(reason)
    if event_name == "PreToolUse":
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": reason}}
    return {}


def _is_target(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED and not path.is_relative_to(_real(home()))


def _judgments(path: Path, cfg: Config) -> list[str]:
    lines = [path.name]
    for sheet, headers in headers_of(path).items():
        columns = describe(headers, resolve_columns(headers, cfg, None))
        lines.append(f"  [{sheet}] " + ", ".join(f"{name} → {kind}" for name, kind in columns))
    return lines


def _mask_free_text(prompt: str, skip: list[tuple[int, int]], job: Job, cfg: Config):
    """경로 구간은 그대로 두고 나머지 글만 가린다."""
    known = KnownIndex(job.vault)
    parts, total, pos = [], {}, 0
    for start, end in sorted(skip) + [(len(prompt), len(prompt))]:
        text, counts = mask_text(prompt[pos:start], job.vault, cfg)
        text, found = mask_known(text, known)
        counts.update(found)
        for kind, n in counts.items():
            total[kind] = total.get(kind, 0) + n
        parts += [text, prompt[start:end]]
        pos = end
    job.vault.commit()
    return "".join(parts), total


def _context(job: Job, pairs: list[tuple[Path, Path]]) -> str:
    lines = []
    if job.get_meta("intro") is None:
        lines.append(
            "[data-mask] 아래 파일은 개인정보를 MASK_종류_번호 표식으로 가린 사본이다. 원본 대신 사본만 읽는다. "
            "표식은 그대로 유지하고 바꾸거나 추측하지 않는다(같은 표식 = 같은 값, 합칠 때는 완전 일치로 비교). "
            f"결과 파일은 {job.work_dir} 에 저장한다. 복원은 응답이 끝나면 자동으로 되므로 복원 명령을 실행하거나 "
            "복원된 파일을 열지 않는다. 값 내용에 기대는 요청(특정 지역만, 이름순)은 할 수 없다고 알린다. "
            "가릴 컬럼을 추가하라는 요청은 `data-mask rule add <종류> --header <머리글>` 로 처리한다.")
        job.set_meta("intro", "1")
    else:
        lines.append("[data-mask] 사본 경로")
    used = sum(len(line) + 1 for line in lines)
    for number, (original, masked) in enumerate(pairs):
        line = f"- {original} → {masked}"
        rest = len(pairs) - number
        if used + len(line) + 1 > CONTEXT_LIMIT - 40 and rest > 1:
            lines.append(f"- 외 {rest}개는 {job.masked_dir} 에 같은 이름으로 있음")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def on_prompt(event: dict, cfg: Config) -> dict:
    prompt = event.get("prompt") or ""
    cwd = Path(event.get("cwd") or ".")
    job = Job.open(event.get("session_id") or "default")
    set_active(job.id)
    sweep(datetime.datetime.now(), keep=job.id)

    found = extract_paths(prompt, cwd)
    targets = list(dict.fromkeys(path for path, _, _ in found if _is_target(path)))

    pending: dict[str, Path] = {}
    try:
        for path in targets:
            if path.suffix.lower() in TABULAR:
                signature = layout_signature(path)
                if approved_layout(signature) is None:
                    pending.setdefault(signature, path)
    except (UnsupportedFile, ValueError) as error:
        return _block_prompt(f"data-mask: {error}")
    if pending:
        key = hashlib.sha256((prompt + "|" + ",".join(sorted(pending))).encode()).hexdigest()
        if job.get_meta("pending_approval") == key:
            for signature in pending:
                approve_layout(signature, Layout())
            job.set_meta("pending_approval", None)
        else:
            job.set_meta("pending_approval", key)
            lines = ["data-mask: 처음 보는 양식이라 가릴 컬럼을 확인합니다."]
            for path in pending.values():
                lines += _judgments(path, cfg)
            lines += ["맞으면 같은 요청을 그대로 다시 제출하십시오.",
                      "'유지' 컬럼도 가리려면: data-mask rule add <종류> --header <머리글>"]
            return _block_prompt("\n".join(lines))

    notes: list[str] = []
    try:
        for path in targets:
            if job.needs_refresh(path, cfg.version()):
                notes += format_report(mask_into_job(job, path, cfg))
    except (UnsupportedFile, ValueError) as error:
        return _block_prompt(f"data-mask: {error}")

    first_line = prompt.strip().splitlines()[0].strip() if prompt.strip() else ""
    if first_line != "#nomask":
        masked, counts = _mask_free_text(prompt, [(s, e) for _, s, e in found], job, cfg)
        if counts:
            summary = ", ".join(f"{k} {n}" for k, n in sorted(counts.items()))
            try:
                clipboard.write(masked)
                where = "가린 본문을 클립보드에 넣었습니다. 붙여넣어 다시 제출하십시오."
            except clipboard.ClipboardUnavailable:
                number = len(list(job.work_dir.glob("paste-*.txt"))) + 1
                saved = job.work_dir / f"paste-{number}.txt"
                saved.write_text(masked, encoding="utf-8")
                os.chmod(saved, 0o600)
                where = f"가린 본문을 {saved} 에 저장했습니다. 이 경로를 넣어 다시 요청하십시오."
            return _block_prompt(f"data-mask: 가릴 값이 있어 전송을 막았습니다({summary}). {where}\n"
                                 "그대로 보내려면 첫 줄에 #nomask 를 적으십시오.")

    if not targets:
        return {}
    result = {"hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit",
        "additionalContext": _context(job, [(path, job.masked_for(path)) for path in targets])}}
    if notes:
        result["systemMessage"] = "data-mask\n" + "\n".join(notes)
    return result


HANDLERS = {"UserPromptSubmit": on_prompt}


def run(event: dict) -> dict:
    name = event.get("hook_event_name")
    try:
        cfg = load_config()
        if not in_work_dirs(Path(event.get("cwd") or "."), cfg):
            return {}
        handler = HANDLERS.get(name)
        return handler(event, cfg) if handler else {}
    except Exception:  # 예외 내용에 실제 값이 섞일 수 있어 사유에 넣지 않는다
        return _blocked(name, ERROR_REASON)
