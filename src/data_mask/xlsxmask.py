"""엑셀 마스킹과 복원.

사본에는 셀 값만 남긴다. 셀 밖에 실제 값이 남을 수 있는 부분(문서 속성, 데이터 유효성, 조건부 서식,
머리글·바닥글, 필터 조건, 피벗, 외부 연결, 그림, 차트, 매크로)은 제거한다.
"""
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, MergedCell
from openpyxl.formatting.formatting import ConditionalFormattingList
from openpyxl.packaging.core import DocumentProperties
from openpyxl.worksheet.datavalidation import DataValidationList
from openpyxl.worksheet.header_footer import HeaderFooter

from .config import Config, Layout
from .tabular import MaskReport, UnmaskReport, describe, mask_cell, resolve_columns, unmask_cell
from .textmask import KnownIndex, count_tokens, mask_known, mask_text, unmask_text
from .vault import Vault

_HEADER_SCAN_ROWS = 10


class UnsupportedFile(Exception):
    pass


def _open(src: Path, **options):
    try:
        return load_workbook(src, **options)
    except Exception:  # 원인 메시지에 셀 값이 섞일 수 있어 버린다
        raise UnsupportedFile(f"열 수 없는 엑셀 파일: {Path(src).name} (암호, 손상, 구형 형식)") from None


def _find_header_row(rows: list[list], forced: int | None) -> int | None:
    """머리글 행 번호(1부터). 지정이 없으면 문자열 셀이 2개 이상인 첫 행, 없으면 첫 비어 있지 않은 행."""
    if forced:
        return forced
    first_non_empty = None
    for number, row in enumerate(rows[:_HEADER_SCAN_ROWS], start=1):
        texts = [v for v in row if isinstance(v, str) and v.strip()]
        if len(texts) >= 2:
            return number
        if first_non_empty is None and any(v is not None for v in row):
            first_non_empty = number
    return first_non_empty


def _trim(values: list) -> list:
    while values and values[-1] is None:
        values.pop()
    return values


def read_headers_xlsx(src: Path, header_row: int | None = None) -> dict[str, list[str]]:
    wb = _open(src, read_only=True, data_only=True)
    try:
        result = {}
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(max_row=max(_HEADER_SCAN_ROWS, header_row or 0), values_only=True)]
            number = _find_header_row(rows, header_row)
            headers = _trim(list(rows[number - 1])) if number and number <= len(rows) else []
            result[ws.title] = ["" if h is None else str(h).strip() for h in headers]
        return result
    finally:
        wb.close()


def _strip_sheet(ws, removed) -> None:
    if ws.data_validations.dataValidation:
        removed["데이터 유효성"] += len(ws.data_validations.dataValidation)
    ws.data_validations = DataValidationList()
    rules = sum(len(r.rules) for r in ws.conditional_formatting)
    if rules:
        removed["조건부 서식"] += rules
    ws.conditional_formatting = ConditionalFormattingList()
    ws.HeaderFooter = HeaderFooter()
    ws.print_title_rows = None
    ws.print_title_cols = None
    if ws.auto_filter.filterColumn or ws.auto_filter.sortState:
        removed["필터 조건"] += 1
    ws.auto_filter.filterColumn = []
    ws.auto_filter.sortState = None
    for table in ws.tables.values():
        if table.autoFilter is not None:
            table.autoFilter.filterColumn = []
            table.autoFilter.sortState = None
    for attr, label in (("_images", "그림"), ("_charts", "차트"), ("_pivots", "피벗")):
        items = getattr(ws, attr, None)
        if items:
            removed[label] += len(items)
            setattr(ws, attr, [])
    ws.legacy_drawing = None


def _strip_workbook(wb, removed) -> None:
    wb.properties = DocumentProperties(creator="data-mask")
    if getattr(wb, "custom_doc_props", None) is not None and len(wb.custom_doc_props):
        removed["사용자 속성"] += len(wb.custom_doc_props)
        from openpyxl.packaging.custom import CustomPropertyList
        wb.custom_doc_props = CustomPropertyList()
    if getattr(wb, "_external_links", None):
        removed["외부 연결"] += len(wb._external_links)
        wb._external_links = []
    if getattr(wb, "vba_archive", None) is not None:
        removed["매크로"] += 1
        wb.vba_archive = None


def _mask_extras(cell, vault, cfg, counts) -> None:
    if cell.comment is not None:
        text, found = mask_text(cell.comment.text or "", vault, cfg)
        counts.update(found)
        cell.comment.text = text
        cell.comment.author = "data-mask"
    link = cell.hyperlink
    if link is not None:
        for attr in ("target", "location", "tooltip", "display"):
            value = getattr(link, attr, None)
            if isinstance(value, str) and value:
                text, found = mask_text(value, vault, cfg)
                counts.update(found)
                setattr(link, attr, text)


def _mask_known_values(wb, header_rows, index: KnownIndex, counts) -> None:
    """컬럼에서 가린 값(이름, 주소 등)이 비고·메모 같은 다른 글에 다시 나오면 같은 표식으로 가린다."""
    if not index:
        return

    def apply(value):
        if not isinstance(value, str):
            return value
        text, found = mask_known(value, index)
        counts.update(found)
        return text

    for names in [wb.defined_names] + [ws.defined_names for ws in wb.worksheets]:
        for defined in names.values():
            defined.attr_text = apply(defined.attr_text)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell, MergedCell):
                    continue
                if isinstance(cell.value, str) and cell.row != header_rows.get(ws.title):
                    masked = apply(cell.value)
                    if masked != cell.value:
                        cell.value = masked
                if cell.comment is not None:
                    cell.comment.text = apply(cell.comment.text)
                if cell.hyperlink is not None:
                    for attr in ("target", "location", "tooltip", "display"):
                        setattr(cell.hyperlink, attr, apply(getattr(cell.hyperlink, attr, None)))


def mask_xlsx(src: Path, dst: Path, vault: Vault, cfg: Config, layout: Layout | None = None) -> MaskReport:
    wb = _open(src)
    values = _open(src, data_only=True)
    report = MaskReport(Path(src), Path(dst))
    _strip_workbook(wb, report.removed)
    for names in [wb.defined_names] + [ws.defined_names for ws in wb.worksheets]:
        for defined in names.values():
            if isinstance(defined.attr_text, str):
                defined.attr_text, found = mask_text(defined.attr_text, vault, cfg)
                report.counts.update(found)
    header_rows: dict[str, int | None] = {}
    for ws in wb.worksheets:
        cached = values[ws.title]
        _strip_sheet(ws, report.removed)
        scan = [[c.value for c in row] for row in cached.iter_rows(max_row=_HEADER_SCAN_ROWS)]
        forced = layout.header_row if layout else None
        if forced and forced > len(scan):
            scan = [[c.value for c in row] for row in cached.iter_rows(max_row=forced)]
        header_row = _find_header_row(scan, forced)
        headers = _trim(list(scan[header_row - 1])) if header_row and header_row <= len(scan) else []
        kinds = resolve_columns(headers, cfg, layout)
        report.columns[ws.title] = describe(headers, kinds)
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell, MergedCell):
                    continue
                value = cell.value
                if cell.data_type == "f":
                    value = cached[cell.coordinate].value
                    if value is None:
                        report.empty_formulas += 1
                if header_row and cell.row > header_row:
                    kind = kinds[cell.column - 1] if cell.column <= len(kinds) else None
                    value = mask_cell(value, kind, vault, cfg, report.counts)
                elif not header_row or cell.row < header_row:
                    value = mask_cell(value, None, vault, cfg, report.counts)
                if value is not cell.value:
                    cell.value = value
                if cell.comment is not None or cell.hyperlink is not None:
                    _mask_extras(cell, vault, cfg, report.counts)
        header_rows[ws.title] = header_row
    _mask_known_values(wb, header_rows, KnownIndex(vault), report.counts)
    wb.save(dst)
    vault.commit()
    return report


def unmask_xlsx(src: Path, dst: Path, vault: Vault) -> UnmaskReport:
    wb = _open(src)
    report = UnmaskReport(Path(dst))

    def restore_text(value):
        if not isinstance(value, str) or "MASK_" not in value:
            return value
        text, restored, unknown = unmask_text(value, vault)
        report.restored += restored
        report.unknown += unknown
        report.remaining += count_tokens(text)
        return text

    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell, MergedCell):
                    continue
                if isinstance(cell.value, str) and "MASK_" in cell.value:
                    value = unmask_cell(cell.value, vault, report)
                    cell.value = ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value
                if cell.comment is not None:
                    cell.comment.text = restore_text(cell.comment.text)
                if cell.hyperlink is not None:
                    for attr in ("target", "location", "tooltip", "display"):
                        setattr(cell.hyperlink, attr, restore_text(getattr(cell.hyperlink, attr, None)))
    wb.save(dst)
    return report
