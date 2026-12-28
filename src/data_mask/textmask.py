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
