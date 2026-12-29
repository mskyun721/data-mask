import datetime
import zipfile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Font, PatternFill
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from conftest import make_workbook
from data_mask.config import Layout
from data_mask.xlsxmask import UnsupportedFile, mask_xlsx, read_headers_xlsx, unmask_xlsx

SECRETS = ["홍길동", "김철수", "hong@example.com", "010-1234-5678", "1012345678", "10.20.3.14",
           "db-01.corp.example", "서울시 강남구 1"]


def all_xml(path):
    with zipfile.ZipFile(path) as z:
        return "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


def build_leaky_workbook(path):
    wb = Workbook()
    ws = wb.active
    ws.title = "고객"
    ws.append(["이름", "연락처", "주소", "비고", "서버"])
    ws.append(["홍길동", 1012345678, "서울시 강남구 1", "문의 hong@example.com", "db-01.corp.example"])
    ws.append(["김철수", "010-1234-5678", "서울시 강남구 1", "접속 10.20.3.14", '=IF(A2="홍길동","Y","N")'])
    ws["D2"].comment = Comment("담당 김철수 hong@example.com", "홍길동")
    ws["D3"].hyperlink = "mailto:hong@example.com"
    ws["E2"].hyperlink = "https://db-01.corp.example/admin"
    validation = DataValidation(type="list", formula1='"홍길동,김철수"')
    ws.add_data_validation(validation)
    validation.add("A2:A10")
    ws.conditional_formatting.add("A2:A10", FormulaRule(formula=['$A2="홍길동"'], fill=PatternFill("solid", fgColor="FFFF00")))
    ws.oddHeader.center.text = "작성 홍길동"
    ws.oddFooter.left.text = "hong@example.com"
    ws.auto_filter.ref = "A1:E3"
    ws.auto_filter.add_filter_column(0, ["홍길동"])
    wb.properties.creator = "홍길동"
    wb.properties.lastModifiedBy = "김철수"
    wb.properties.title = "db-01.corp.example 고객"
    wb.defined_names["담당"] = DefinedName("담당", attr_text='"hong@example.com"')
    wb.save(path)
    return path


def test_no_secret_anywhere_in_copy(tmp_path, vault, cfg):
    src = build_leaky_workbook(tmp_path / "src.xlsx")
    assert all(s in all_xml(src) for s in SECRETS)  # 심은 값이 실제로 원본에 있는지 먼저 확인
    report = mask_xlsx(src, tmp_path / "m.xlsx", vault, cfg)
    xml = all_xml(tmp_path / "m.xlsx")
    assert [s for s in SECRETS if s in xml] == []
    assert report.removed["데이터 유효성"] == 1 and report.removed["조건부 서식"] == 1


def test_roundtrip_values_and_types(tmp_path, vault, cfg):
    rows = [["이름", "연락처", "금액", "가입일", "비고"],
            ["홍길동", 1012345678, 15000, datetime.datetime(2026, 1, 2), "문의 hong@example.com"],
            ["김철수", "010-9999-0000", 3.5, datetime.datetime(2026, 3, 4), None]]
    src = make_workbook(tmp_path / "src.xlsx", {"S": rows})
    report = mask_xlsx(src, tmp_path / "m.xlsx", vault, cfg)
    assert report.columns["S"] == [("이름", "NAME"), ("연락처", "PHONE"), ("금액", "유지"), ("가입일", "유지"), ("비고", "유지")]
    masked = [[c.value for c in r] for r in load_workbook(tmp_path / "m.xlsx")["S"].iter_rows()]
    assert masked[1] == ["MASK_NAME_1", "MASK_PHONE_1", 15000, datetime.datetime(2026, 1, 2), "문의 MASK_EMAIL_1"]
    out = unmask_xlsx(tmp_path / "m.xlsx", tmp_path / "r.xlsx", vault)
    restored = [[c.value for c in r] for r in load_workbook(tmp_path / "r.xlsx")["S"].iter_rows()]
    assert restored == rows and isinstance(restored[1][1], int)
    assert (out.restored, out.unknown, out.remaining) == (5, 0, 0)


def test_numeric_and_text_phone_share_token(tmp_path, vault, cfg):
    a = make_workbook(tmp_path / "a.xlsx", {"S": [["연락처"], [1012345678]]})
    b = make_workbook(tmp_path / "b.xlsx", {"S": [["휴대폰"], ["010-1234-5678"]]})
    mask_xlsx(a, tmp_path / "ma.xlsx", vault, cfg)
    mask_xlsx(b, tmp_path / "mb.xlsx", vault, cfg)
    assert load_workbook(tmp_path / "ma.xlsx")["S"]["A2"].value == load_workbook(tmp_path / "mb.xlsx")["S"]["A2"].value == "MASK_PHONE_1"


def test_formula_without_cached_value_becomes_empty(tmp_path, vault, cfg):
    src = make_workbook(tmp_path / "src.xlsx", {"S": [["이름", "합계"], ["홍길동", "=1+2"]]})
    report = mask_xlsx(src, tmp_path / "m.xlsx", vault, cfg)
    assert load_workbook(tmp_path / "m.xlsx")["S"]["B2"].value is None and report.empty_formulas == 1


def test_structure_kept(tmp_path, vault, cfg):
    wb = Workbook()
    ws = wb.active
    ws.title = "첫째"
    ws.append(["이름", "상태"])
    ws.append(["홍길동", "미납"])
    ws.merge_cells("A4:B4")
    ws.column_dimensions["A"].width = 30
    ws["A1"].font = Font(bold=True)
    ws["B2"].fill = PatternFill("solid", fgColor="FF0000")
    wb.create_sheet("둘째")
    wb.save(tmp_path / "src.xlsx")
    mask_xlsx(tmp_path / "src.xlsx", tmp_path / "m.xlsx", vault, cfg)
    out = load_workbook(tmp_path / "m.xlsx")
    assert out.sheetnames == ["첫째", "둘째"]
    sheet = out["첫째"]
    assert sheet.column_dimensions["A"].width == 30 and sheet["A1"].font.bold
    assert sheet["B2"].fill.fgColor.rgb == "00FF0000" and "A4:B4" in [str(r) for r in sheet.merged_cells.ranges]


def test_no_removed_parts_in_output(tmp_path, vault, cfg):
    src = build_leaky_workbook(tmp_path / "src.xlsx")
    mask_xlsx(src, tmp_path / "m.xlsx", vault, cfg)
    with zipfile.ZipFile(tmp_path / "m.xlsx") as z:
        names = z.namelist()
    assert not [n for n in names if any(k in n for k in ("pivot", "externalLink", "media", "vbaProject"))]


def test_header_row_detection_and_override(tmp_path, vault, cfg):
    rows = [["2026년 고객 현황"], [], ["이름", "상태"], ["홍길동", "미납"]]
    src = make_workbook(tmp_path / "src.xlsx", {"S": rows})
    assert read_headers_xlsx(src) == {"S": ["이름", "상태"]}
    mask_xlsx(src, tmp_path / "m.xlsx", vault, cfg)
    assert load_workbook(tmp_path / "m.xlsx")["S"]["A4"].value == "MASK_NAME_1"
    forced = mask_xlsx(src, tmp_path / "m2.xlsx", vault, cfg, Layout(header_row=1))
    assert forced.columns["S"] == [("2026년 고객 현황", "유지")]


def test_layout_mask_and_keep(tmp_path, vault, cfg):
    src = make_workbook(tmp_path / "src.xlsx", {"S": [["사번", "이름"], ["E001", "홍길동"]]})
    mask_xlsx(src, tmp_path / "m.xlsx", vault, cfg, Layout(mask_cols={"사번": "EMPNO"}, keep_cols={"이름"}))
    assert [c.value for c in load_workbook(tmp_path / "m.xlsx")["S"][2]] == ["MASK_EMPNO_1", "홍길동"]


def test_unmask_comment_and_partial_cells(tmp_path, vault, cfg):
    src = build_leaky_workbook(tmp_path / "src.xlsx")
    mask_xlsx(src, tmp_path / "m.xlsx", vault, cfg)
    unmask_xlsx(tmp_path / "m.xlsx", tmp_path / "r.xlsx", vault)
    ws = load_workbook(tmp_path / "r.xlsx")["고객"]
    assert ws["D2"].value == "문의 hong@example.com" and ws["D2"].comment.text == "담당 김철수 hong@example.com"
    assert ws["E2"].hyperlink.target == "https://db-01.corp.example/admin"


def test_broken_file_raises_unsupported(tmp_path, vault, cfg):
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"\xd0\xcf\x11\xe0 encrypted container " + "홍길동".encode())
    with pytest.raises(UnsupportedFile) as error:
        mask_xlsx(bad, tmp_path / "m.xlsx", vault, cfg)
    assert "홍길동" not in str(error.value)
