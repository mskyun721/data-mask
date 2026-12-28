"""확장자별 마스킹·복원 분기와 표 양식 서명."""
import hashlib
import json
import re
from pathlib import Path

from .config import Config, Layout
from .csvmask import _decode, mask_csv, read_headers_csv, unmask_csv
from .tabular import MaskReport, UnmaskReport
from .textmask import KnownIndex, count_tokens, mask_known, mask_text, unmask_text
from .vault import Vault
from .xlsxmask import mask_xlsx, read_headers_xlsx, unmask_xlsx

EXCEL = {".xlsx", ".xlsm"}
DELIMITED = {".csv", ".tsv"}
TEXT = {".log", ".txt", ".json"}
TABULAR = EXCEL | DELIMITED
SUPPORTED = TABULAR | TEXT
# 마스킹 대상은 아니지만 모델이 표식을 넣어 만든 결과물일 수 있는 글 형식
RESULT_TEXT = {".md", ".html", ".htm", ".xml", ".yaml", ".yml"}


def _suffix(path: Path) -> str:
    return Path(path).suffix.lower()


def headers_of(src: Path, header_row: int | None = None) -> dict[str, list[str]]:
    suffix = _suffix(src)
    if suffix in EXCEL:
        return read_headers_xlsx(src, header_row)
    if suffix in DELIMITED:
        return {Path(src).name: read_headers_csv(src, header_row)}
    return {}


def layout_signature(src: Path) -> str | None:
    """머리글 구성이 같으면 같은 값. 시트 이름과 파일 이름은 넣지 않는다(월별 파일 재사용)."""
    if _suffix(src) not in TABULAR:
        return None
    headers = [[re.sub(r"\s+", "", h).lower() for h in row] for row in headers_of(src).values()]
    return hashlib.sha256(json.dumps(headers, ensure_ascii=False).encode()).hexdigest()[:16]


def mask_file(src: Path, dst: Path, vault: Vault, cfg: Config, layout: Layout | None = None) -> MaskReport:
    suffix = _suffix(src)
    if suffix in EXCEL:
        return mask_xlsx(src, dst, vault, cfg, layout)
    if suffix in DELIMITED:
        return mask_csv(src, dst, vault, cfg, layout)
    if suffix in TEXT:
        text, encoding = _decode(Path(src).read_bytes())
        report = MaskReport(Path(src), Path(dst))
        text, report.counts = mask_text(text, vault, cfg)
        text, found = mask_known(text, KnownIndex(vault))
        report.counts.update(found)
        Path(dst).write_bytes(text.encode(encoding))
        vault.commit()
        return report
    raise ValueError(f"지원하지 않는 형식: {suffix or '확장자 없음'}")


def unmask_file(src: Path, dst: Path, vault: Vault) -> UnmaskReport:
    suffix = _suffix(src)
    if suffix in EXCEL:
        return unmask_xlsx(src, dst, vault)
    if suffix in DELIMITED:
        return unmask_csv(src, dst, vault)
    if suffix in TEXT | RESULT_TEXT:
        text, encoding = _decode(Path(src).read_bytes())
        text, restored, unknown = unmask_text(text, vault)
        Path(dst).write_bytes(text.encode(encoding))
        return UnmaskReport(Path(dst), restored, unknown, count_tokens(text))
    raise ValueError(f"지원하지 않는 형식: {suffix or '확장자 없음'}")
