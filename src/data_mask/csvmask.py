"""CSV·TSV 마스킹과 복원. 인코딩, 구분자, 줄바꿈을 유지한다."""
import csv
import io
from pathlib import Path

from .config import Config, Layout
from .tabular import MaskReport, UnmaskReport, describe, mask_cell, resolve_columns, unmask_cell
from .textmask import KnownIndex, mask_known, mask_text
from .vault import Vault


def _decode(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    for encoding in ("utf-8", "cp949"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise ValueError("지원하지 않는 인코딩")


def _load(src: Path):
    text, encoding = _decode(Path(src).read_bytes())
    if Path(src).suffix.lower() == ".tsv":
        delimiter = "\t"
    else:
        try:
            delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    newline = "\r\n" if "\r\n" in text else "\n"
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    return rows, encoding, delimiter, newline, text.endswith(("\n", "\r"))


def _dump(dst: Path, rows, encoding, delimiter, newline, trailing) -> None:
    buffer = io.StringIO(newline="")
    csv.writer(buffer, delimiter=delimiter, lineterminator=newline).writerows(rows)
    text = buffer.getvalue()
    if not trailing and text.endswith(newline):
        text = text[:-len(newline)]
    Path(dst).write_bytes(text.encode(encoding))


def read_headers_csv(src: Path, header_row: int | None = None) -> list[str]:
    rows = _load(src)[0]
    index = (header_row or 1) - 1
    return [c.strip() for c in rows[index]] if len(rows) > index else []


def mask_csv(src: Path, dst: Path, vault: Vault, cfg: Config, layout: Layout | None = None) -> MaskReport:
    rows, encoding, delimiter, newline, trailing = _load(src)
    report = MaskReport(Path(src), Path(dst))
    index = ((layout.header_row if layout else None) or 1) - 1
    headers = rows[index] if len(rows) > index else []
    kinds = resolve_columns(headers, cfg, layout)
    report.columns[Path(src).name] = describe(headers, kinds)
    out = []
    for number, row in enumerate(rows):
        if number < index:  # 머리글 위의 제목 줄
            masked = []
            for cell in row:
                text, found = mask_text(cell, vault, cfg)
                report.counts.update(found)
                masked.append(text)
            out.append(masked)
        elif number == index:
            out.append(row)
        else:
            out.append([mask_cell(cell, kinds[i] if i < len(kinds) else None, vault, cfg, report.counts)
                        for i, cell in enumerate(row)])
    known = KnownIndex(vault)
    if known:
        for number, row in enumerate(out):
            if number != index:
                for i, cell in enumerate(row):
                    row[i], found = mask_known(cell, known)
                    report.counts.update(found)
    _dump(dst, out, encoding, delimiter, newline, trailing)
    vault.commit()
    return report


def unmask_csv(src: Path, dst: Path, vault: Vault) -> UnmaskReport:
    rows, encoding, delimiter, newline, trailing = _load(src)
    report = UnmaskReport(Path(dst))
    out = [[str(unmask_cell(cell, vault, report)) for cell in row] for row in rows]
    _dump(dst, out, encoding, delimiter, newline, trailing)
    return report
