"""텍스트·로그·JSON 의 마스킹과 표식 복원."""
import re
from collections import Counter

from .config import Config
from .detect import Span, classify_header, find_spans
from .kinds import TOKEN_RE
from .vault import Vault

_JSON_PAIR = re.compile(r'"(?P<key>[^"\\\n]{1,64})"\s*:\s*"(?P<val>(?:[^"\\\n]|\\.)*)"')
_KV_PAIR = re.compile(
    r"(?<![\w.])(?P<key>[A-Za-z_\u3131-\uD7A3][\w\u3131-\uD7A3.-]{0,63})\s*=\s*"
    r"(?:\"(?P<dq>[^\"\n]*)\"|'(?P<sq>[^'\n]*)'|(?P<bare>[^\s,;&\"']+))")


def _keyed_spans(text: str, cfg: Config) -> list[Span]:
    """키 이름으로 종류가 정해지는 값(key=value, JSON 문자열)."""
    spans = []
    for m in _JSON_PAIR.finditer(text):
        kind = classify_header(m.group("key"), cfg)
        if kind and m.group("val"):
            spans.append(Span(m.start("val"), m.end("val"), kind))
    for m in _KV_PAIR.finditer(text):
        kind = classify_header(m.group("key"), cfg)
        group = next(g for g in ("dq", "sq", "bare") if m.group(g) is not None)
        if kind and m.group(group):
            spans.append(Span(m.start(group), m.end(group), kind))
    return spans


def mask_text(text: str, vault: Vault, cfg: Config, skip=()) -> tuple[str, Counter]:
    taken = list(skip)
    spans: list[Span] = []
    for span in _keyed_spans(text, cfg):
        if any(span.start < e and s < span.end for s, e in taken):
            continue
        taken.append((span.start, span.end))
        if not TOKEN_RE.fullmatch(text[span.start:span.end]):
            spans.append(span)
    spans.extend(find_spans(text, cfg, taken))
    counts: Counter = Counter()
    for span in sorted(spans, key=lambda s: s.start, reverse=True):
        token = vault.token_for(span.kind, text[span.start:span.end])
        if token:
            text = text[:span.start] + token + text[span.end:]
            counts[span.kind] += 1
    return text, counts


def unmask_text(text: str, vault: Vault) -> tuple[str, int, int]:
    restored = unknown = 0

    def replace(match: re.Match) -> str:
        nonlocal restored, unknown
        value = vault.restore_text(match.group(0))
        if value is None:
            unknown += 1
            return match.group(0)
        restored += 1
        return value

    return TOKEN_RE.sub(replace, text), restored, unknown


def count_tokens(text: str) -> int:
    return sum(1 for _ in TOKEN_RE.finditer(text))


class KnownIndex:
    """대응표에 이미 있는 값(컬럼에서 가린 이름·주소 등)을 다른 글 속에서 찾기 위한 색인.

    정규식으로 잡히지 않는 종류가 대상이다. 앞 두 글자로 후보를 좁혀 글 길이에 비례하는 시간에 찾는다.
    """

    def __init__(self, vault: Vault):
        self._by_prefix: dict[str, list[tuple[str, str, str]]] = {}
        for raw, token, kind in vault.known_values():
            raw = raw.strip()
            if len(raw) < 2 or (raw.isascii() and len(raw) < 4) or (raw.isdigit() and len(raw) < 6):
                continue
            self._by_prefix.setdefault(raw[:2], []).append((raw, token, kind))
        for candidates in self._by_prefix.values():
            candidates.sort(key=lambda c: -len(c[0]))

    def __bool__(self) -> bool:
        return bool(self._by_prefix)

    def match_at(self, text: str, pos: int):
        for raw, token, kind in self._by_prefix.get(text[pos:pos + 2], ()):
            if text.startswith(raw, pos):
                return raw, token, kind
        return None


def mask_known(text: str, index: KnownIndex) -> tuple[str, Counter]:
    counts: Counter = Counter()
    if not index or len(text) < 2:
        return text, counts
    protected = [m.span() for m in TOKEN_RE.finditer(text)]
    out, pos, guard = [], 0, 0
    while pos < len(text):
        while guard < len(protected) and protected[guard][1] <= pos:
            guard += 1
        if guard < len(protected) and protected[guard][0] <= pos:
            out.append(text[pos:protected[guard][1]])
            pos = protected[guard][1]
            continue
        hit = index.match_at(text, pos)
        if hit:
            raw, token, kind = hit
            ascii_word = raw.isascii() and raw[0].isalnum()
            before_ok = not (ascii_word and pos > 0 and text[pos - 1].isascii() and text[pos - 1].isalnum())
            end = pos + len(raw)
            after_ok = not (ascii_word and end < len(text) and text[end].isascii() and text[end].isalnum())
            if before_ok and after_ok:
                out.append(token)
                counts[kind] += 1
                pos = end
                continue
        out.append(text[pos])
        pos += 1
    return "".join(out), counts
