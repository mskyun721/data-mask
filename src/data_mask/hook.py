"""Claude Code hook 처리. 오류가 나면 통과시키지 않고 차단한다."""
import datetime
import glob
import hashlib
import os
import re
import shlex
from pathlib import Path

from . import clipboard
from .cli import do_unmask, format_report
from .config import Config, Layout, approve_layout, approved_layout, home, load_config
from .files import SUPPORTED, TABULAR, headers_of, layout_signature
from .jobs import Job, mask_into_job, set_active, sweep
from .paths import extract_paths, rewrite_command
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


READ_FIELDS = {"Read": "file_path", "Grep": "path", "Glob": "path"}
WRITE_FIELDS = {"Edit": "file_path", "Write": "file_path", "NotebookEdit": "notebook_path"}
CONTENT_FIELDS = {"Write": "content", "Edit": "new_string", "NotebookEdit": "new_source"}
LIST_COMMANDS = {"ls", "find", "tree", "du", "stat", "cd", "mkdir", "pwd", "file", "wc"}
_LISTING_CALL = re.compile(r"\b(glob|rglob|listdir|scandir|iterdir|walk)\s*\(")
_SEGMENTS = re.compile(r"&&|\|\||[;|\n]")


def _abs(path, cwd: Path) -> Path:
    path = Path(str(path)).expanduser()
    return Path(os.path.abspath(path if path.is_absolute() else Path(cwd) / path))


def _deny(reason: str) -> dict:
    return _blocked("PreToolUse", "data-mask: " + reason)


def _all_outputs() -> set[Path]:
    outputs: set[Path] = set()
    for job in Job.all():
        outputs.update(job.outputs())
        job.close()
    return outputs


def _in_job_dirs(path: Path, job: Job) -> bool:
    return path.is_relative_to(job.work_dir) or path.is_relative_to(job.masked_dir)


def _in_work_tree(path: Path, cfg: Config) -> bool:
    real = _real(path)
    return any(real.is_relative_to(_real(folder)) for folder in cfg.work_dirs)


def _classify(path: Path, job: Job, cfg: Config, write: bool):
    """경로 하나에 대한 판정: ("allow", None) | ("rewrite", 사본 경로) | ("deny", 사유)."""
    base = Path(os.path.abspath(home()))
    if path == base or path.is_relative_to(base):
        if path.is_relative_to(job.work_dir):
            return "allow", None
        if path.is_relative_to(job.masked_dir):
            if write:
                return "deny", f"사본은 읽기 전용입니다. 결과는 {job.work_dir} 에 새 파일로 저장하십시오."
            return "allow", None
        return "deny", "data-mask 내부 폴더는 이 작업의 사본·작업 공간 외에는 접근할 수 없습니다."
    if path in _all_outputs():
        return "deny", "복원된 결과 파일은 실제 값이 들어 있어 열 수 없습니다. 사용자가 직접 확인합니다."
    if job.masked_for(path):
        if write:
            return "deny", f"원본은 수정하지 않습니다. 결과는 {job.work_dir} 에 저장하십시오."
        if job.needs_refresh(path, cfg.version()):
            mask_into_job(job, path, cfg)
        return "rewrite", job.masked_for(path)
    if not path.is_file():
        return "allow", None
    suffix = path.suffix.lower()
    if suffix in SUPPORTED:
        if write:
            return "deny", f"기존 데이터 파일은 수정하지 않습니다. 결과는 {job.work_dir} 에 저장하십시오."
        if suffix in TABULAR and approved_layout(layout_signature(path)) is None:
            return "deny", (f"{path.name} 은 처음 보는 양식입니다. 사용자가 이 파일 경로를 프롬프트에 직접 적어 "
                            "가릴 컬럼을 확인해야 합니다.")
        mask_into_job(job, path, cfg)
        return "rewrite", job.masked_for(path)
    if _in_work_tree(path, cfg) and suffix not in cfg.passthrough_exts:
        return "deny", f"{path.name}: 마스킹을 지원하지 않는 형식이라 열 수 없습니다."
    return "allow", None


def _home_reference_denied(command: str, job: Job) -> bool:
    """명령이 data-mask 내부 폴더를 가리키는데 이 작업의 사본·작업 공간이 아니면 True."""
    base = str(Path(os.path.abspath(home())))
    forms = {base, "~/.data-mask", "$HOME/.data-mask", "${HOME}/.data-mask"}
    user_home = str(Path.home())
    if base.startswith(user_home + os.sep):
        forms.add("~" + base[len(user_home):])
    allowed = (str(job.work_dir), str(job.masked_dir))
    for form in forms:
        for match in re.finditer(re.escape(form), command):
            target = base + command[match.end():]
            if not target.startswith(allowed):
                return True
    return False


def _folder_level_denied(command: str, cwd: Path, job: Job, cfg: Config) -> bool:
    """작업 폴더를 통째로(폴더 경로, 와일드카드, 목록 함수) 읽는 명령이면 True. 이름 나열은 허용한다."""
    if _LISTING_CALL.search(command) and str(job.masked_dir) not in command and str(job.work_dir) not in command:
        return True
    for segment in _SEGMENTS.split(command):
        try:
            words = shlex.split(segment)
        except ValueError:
            words = segment.split()
        while words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0]):
            words.pop(0)
        if not words:
            continue
        risky = False
        for word in words[1:]:
            if any(ch in word for ch in "*?["):
                pattern = str(_abs(word, cwd))
                hits = [Path(h) for h in glob.glob(pattern)[:200]]
                if any(_in_work_tree(h, cfg) and not _in_job_dirs(h, job) for h in hits):
                    risky = True
            else:
                target = _abs(word, cwd)
                if target.is_dir() and not _in_job_dirs(target, job) and (
                        _in_work_tree(target, cfg)
                        or any(_real(folder).is_relative_to(_real(target)) for folder in cfg.work_dirs)):
                    risky = True
        if risky and (os.path.basename(words[0]) not in LIST_COMMANDS or "-exec" in words or "xargs" in command):
            return True
    return False


def _bash(command: str, tool_input: dict, cwd: Path, job: Job, cfg: Config) -> dict:
    if re.search(r"\bdata-mask\s+dict\s+list\b", command):
        return _deny("등록 낱말 목록은 사용자가 터미널에서 직접 확인합니다.")
    if _home_reference_denied(command, job):
        return _deny("data-mask 내부 폴더는 이 작업의 사본·작업 공간 외에는 접근할 수 없습니다.")
    base = Path(os.path.abspath(home()))
    mapping: dict[Path, Path] = {}
    for path, _, _ in extract_paths(command, cwd, bare=True):
        if path.is_relative_to(base):
            continue
        verdict, value = _classify(path, job, cfg, write=False)
        if verdict == "deny":
            return _deny(value)
        if verdict == "rewrite":
            mapping[path] = value
    if _folder_level_denied(command, cwd, job, cfg):
        return _deny("작업 폴더를 통째로 읽는 명령은 쓸 수 없습니다. `ls` 로 이름을 확인한 뒤 파일을 하나씩 지정하거나 "
                     f"사본 폴더 {job.masked_dir} 를 대상으로 하십시오.")
    if not mapping:
        return {}
    updated = dict(tool_input)
    updated["command"] = rewrite_command(command, mapping, cwd)
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated}}


def on_pre_tool(event: dict, cfg: Config) -> dict:
    tool = event.get("tool_name")
    tool_input = event.get("tool_input") or {}
    cwd = Path(event.get("cwd") or ".")
    if tool != "Bash" and tool not in READ_FIELDS and tool not in WRITE_FIELDS:
        return {}
    job = Job.open(event.get("session_id") or "default")
    if tool == "Bash":
        command = tool_input.get("command")
        return _bash(command, tool_input, cwd, job, cfg) if isinstance(command, str) else {}

    write = tool in WRITE_FIELDS
    field = (WRITE_FIELDS if write else READ_FIELDS)[tool]
    value = tool_input.get(field)
    updated = dict(tool_input)
    if tool == "Grep":
        root = _abs(value, cwd) if isinstance(value, str) and value else _abs(cwd, cwd)
        if root.is_dir() and not _in_job_dirs(root, job) and (
                _in_work_tree(root, cfg) or any(_real(f).is_relative_to(_real(root)) for f in cfg.work_dirs)):
            return _deny(f"작업 폴더 전체 검색은 쓸 수 없습니다. 사본 폴더 {job.masked_dir} 를 대상으로 하십시오.")
    if isinstance(value, str) and value:
        verdict, result = _classify(_abs(value, cwd), job, cfg, write)
        if verdict == "deny":
            return _deny(result)
        if verdict == "rewrite":
            updated[field] = str(result)
    content_field = CONTENT_FIELDS.get(tool)
    if content_field and isinstance(tool_input.get(content_field), str) and job.originals():
        updated[content_field] = rewrite_command(tool_input[content_field], job.mapping(), cwd)
    if updated == tool_input:
        return {}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated}}


def _restore_pending(job: Job, cwd: Path) -> tuple[list[str], bool]:
    """작업 공간의 결과 파일을 복원한다. (사용자에게 보일 줄, 전부 성공했는지)"""
    lines, ok = [], True
    for path in job.pending_results():
        try:
            result = do_unmask(path, job, cwd=cwd)
        except Exception:
            lines.append(f"복원 실패: {path}")
            ok = False
            continue
        lines.append(f"복원 {result.restored}건 → {result.dst}")
        if result.unknown or result.remaining:
            lines.append(f"  경고: 대응표에 없는 표식 {result.unknown}건, 남은 표식 {result.remaining}건")
    return lines, ok


def on_stop(event: dict, cfg: Config) -> dict:
    job = Job.find(event.get("session_id") or "default")
    if job is None:
        return {}
    lines, _ = _restore_pending(job, Path(event.get("cwd") or "."))
    return {"systemMessage": "data-mask\n" + "\n".join(lines)} if lines else {}


def on_session_end(event: dict, cfg: Config) -> dict:
    job = Job.find(event.get("session_id") or "default")
    if job is None:
        return {}
    _, ok = _restore_pending(job, Path(event.get("cwd") or "."))
    if ok:
        job.delete()
    return {}


def on_session_start(event: dict, cfg: Config) -> dict:
    current = event.get("session_id")
    sweep(datetime.datetime.now(), keep=current)
    lines = []
    for job in Job.all():
        if job.id != current and job.pending_results():
            lines.append(f"복원 대기 작업 {job.id}: {job.root} (`data-mask unmask <파일>` 또는 "
                         f"`data-mask finish --job {job.id}`)")
        job.close()
    return {"systemMessage": "data-mask\n" + "\n".join(lines)} if lines else {}


HANDLERS = {"UserPromptSubmit": on_prompt, "PreToolUse": on_pre_tool, "Stop": on_stop,
            "SessionStart": on_session_start, "SessionEnd": on_session_end}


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
