"""글(프롬프트, 셸 명령) 속의 파일 경로 찾기와 교체."""
import os
import re
from pathlib import Path

_QUOTED = [re.compile(r'"([^"\n]+)"'), re.compile(r"'([^'\n]+)'")]
_TOKEN = re.compile(r"(?:\\.|[^\s'\"`()<>|;,=])+")
_EXT_END = re.compile(r"\.[A-Za-z0-9]{1,6}")
_JOIN_LIMIT = 6


def _resolve(raw: str, cwd: Path) -> Path | None:
    raw = raw.replace("\\ ", " ")
    if not raw or len(raw) > 1024 or "\x00" in raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path(cwd) / path
    path = Path(os.path.abspath(path))
    try:
        return path if path.is_file() else None
    except OSError:
        return None


def _try(text: str, start: int, end: int, cwd: Path, bare: bool = False):
    """구간 전체, 안 되면 확장자로 끝나는 앞부분("a.xlsx를" → "a.xlsx")을 파일로 본다."""
    raw = text[start:end]
    if "." not in raw and "/" not in raw and not bare:
        return None
    path = _resolve(raw, cwd)
    if path:
        return path, start, end
    for match in reversed(list(_EXT_END.finditer(raw))):
        if match.end() < len(raw):
            path = _resolve(raw[:match.end()], cwd)
            if path:
                return path, start, start + match.end()
    return None


def extract_paths(text: str, cwd: Path, bare: bool = False) -> list[tuple[Path, int, int]]:
    """실제로 있는 파일을 가리키는 경로와 글 안의 위치. bare 면 점·슬래시가 없는 낱말도 파일 이름으로 본다."""
    found: list[tuple[Path, int, int]] = []
    for pattern in _QUOTED:
        for match in pattern.finditer(text):
            hit = _try(text, match.start(1), match.end(1), cwd)
            if hit:
                found.append(hit)
    tokens = list(_TOKEN.finditer(text))
    for i, token in enumerate(tokens):
        hit = None
        if token.group().startswith(("/", "~", "./", "../")):  # 따옴표 없이 공백이 든 경로
            for j in range(min(len(tokens), i + _JOIN_LIMIT) - 1, i, -1):
                if "\n" in text[token.start():tokens[j].end()]:
                    continue
                hit = _try(text, token.start(), tokens[j].end(), cwd)
                if hit:
                    break
        hit = hit or _try(text, token.start(), token.end(), cwd, bare)
        if hit:
            found.append(hit)
    result: list[tuple[Path, int, int]] = []
    for hit in sorted(found, key=lambda h: (-(h[2] - h[1]), h[1])):
        if not any(hit[1] < e and s < hit[2] for _, s, e in result):
            result.append(hit)
    return sorted(result, key=lambda h: h[1])


def _variants(original: Path, cwd: Path) -> list[str]:
    forms = [str(original)]
    home = Path.home()
    if original.is_relative_to(home):
        forms.append("~/" + str(original.relative_to(home)))
    cwd = Path(os.path.abspath(cwd))
    if original.is_relative_to(cwd):
        relative = str(original.relative_to(cwd))
        forms += ["./" + relative, relative]
    return forms


def rewrite_command(command: str, mapping: dict[Path, Path], cwd: Path) -> str:
    """명령 문자열 속 원본 경로(절대, ~, 상대, 역슬래시 공백)를 사본 경로로 바꾼다."""
    for original, masked in sorted(mapping.items(), key=lambda kv: -len(str(kv[0]))):
        for form in _variants(Path(original), cwd):
            for text in dict.fromkeys([form.replace(" ", "\\ "), form]):
                pattern = r"(?<![\w/.~\\-])" + re.escape(text) + r"(?![\w-])"
                command = re.sub(pattern, lambda _m: str(masked), command)
    return command
