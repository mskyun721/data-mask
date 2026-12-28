"""표 형식(CSV, 엑셀) 공통: 보고 자료형, 컬럼 판정, 셀 치환."""
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config, Layout
from .detect import classify_header
from .kinds import TOKEN_RE
from .textmask import count_tokens, mask_text, unmask_text
from .vault import Vault

KEEP = "유지"


@dataclass
class MaskReport:
    src: Path
    dst: Path
    counts: Counter = field(default_factory=Counter)
    columns: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    removed: Counter = field(default_factory=Counter)
    empty_formulas: int = 0


@dataclass
class UnmaskReport:
    dst: Path
    restored: int = 0
    unknown: int = 0
    remaining: int = 0


def resolve_columns(headers: list, cfg: Config, layout: Layout | None) -> list[str | None]:
    """머리글마다 가릴 종류(없으면 None)를 정한다. 양식 규칙이 자동 판정보다 우선한다."""
    kinds = []
    for header in headers:
        name = "" if header is None else str(header).strip()
        if layout and name in layout.keep_cols:
            kinds.append(None)
        elif layout and name in layout.mask_cols:
            kinds.append(layout.mask_cols[name])
        else:
            kinds.append(classify_header(name, cfg) if name else None)
    return kinds


def describe(headers: list, kinds: list[str | None]) -> list[tuple[str, str]]:
    return [("" if h is None else str(h).strip(), k or KEEP) for h, k in zip(headers, kinds)]


def mask_cell(value, kind: str | None, vault: Vault, cfg: Config, counts: Counter):
    if value is None or isinstance(value, bool):
        return value
    if kind:
        if isinstance(value, str) and (not value.strip() or TOKEN_RE.fullmatch(value.strip())):
            return value
        if not isinstance(value, (str, int, float)):
            return value  # 날짜 등은 그대로 둔다
        token = vault.token_for(kind, value)
        if token:
            counts[kind] += 1
            return token
        return value
    if isinstance(value, str):
        text, found = mask_text(value, vault, cfg)
        counts.update(found)
        return text
    return value


def unmask_cell(value, vault: Vault, report: UnmaskReport):
    if not isinstance(value, str) or "MASK_" not in value:
        return value
    whole = TOKEN_RE.fullmatch(value.strip())
    if whole:
        restored = vault.restore_value(whole.group(0))
        if restored is None:
            report.unknown += 1
            report.remaining += 1
            return value
        report.restored += 1
        return restored
    text, restored, unknown = unmask_text(value, vault)
    report.restored += restored
    report.unknown += unknown
    report.remaining += count_tokens(text)
    return text
