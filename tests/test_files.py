import pytest

from conftest import make_workbook
from data_mask.files import SUPPORTED, headers_of, layout_signature, mask_file, unmask_file


def test_text_file_roundtrip_cp949(tmp_path, vault, cfg):
    src = tmp_path / "app.log"
    src.write_bytes("user=홍길동 from 10.20.3.14\n재시도 홍길동\n".encode("cp949"))
    report = mask_file(src, tmp_path / "m.log", vault, cfg)
    assert (tmp_path / "m.log").read_bytes() == "user=MASK_NAME_1 from MASK_IP_1\n재시도 MASK_NAME_1\n".encode("cp949")
    assert report.counts == {"NAME": 2, "IP": 1} and report.columns == {}
    out = unmask_file(tmp_path / "m.log", tmp_path / "r.log", vault)
    assert (tmp_path / "r.log").read_bytes() == src.read_bytes() and out.restored == 3


def test_dispatch_by_extension(tmp_path, vault, cfg):
    xlsx = make_workbook(tmp_path / "a.xlsx", {"S": [["이름"], ["홍길동"]]})
    csv = tmp_path / "a.csv"
    csv.write_text("이름\n홍길동\n", encoding="utf-8")
    assert mask_file(xlsx, tmp_path / "m.xlsx", vault, cfg).columns == {"S": [("이름", "NAME")]}
    assert mask_file(csv, tmp_path / "m.csv", vault, cfg).columns == {"a.csv": [("이름", "NAME")]}
    assert headers_of(xlsx) == {"S": ["이름"]} and headers_of(csv) == {"a.csv": ["이름"]}


def test_layout_signature_stable(tmp_path):
    a = make_workbook(tmp_path / "a.xlsx", {"1월": [["이름", "상태"], ["홍길동", "미납"]]})
    b = make_workbook(tmp_path / "b.xlsx", {"2월": [["이름 ", "상태"], ["김철수", "완납"], ["x", "y"]]})
    c = make_workbook(tmp_path / "c.xlsx", {"1월": [["이름", "연락처"], ["홍길동", "010"]]})
    log = tmp_path / "a.log"
    log.write_text("x")
    assert layout_signature(a) == layout_signature(b) != layout_signature(c)
    assert layout_signature(log) is None


def test_unsupported_extension_raises(tmp_path, vault, cfg):
    doc = tmp_path / "a.docx"
    doc.write_bytes(b"x")
    assert ".docx" not in SUPPORTED
    with pytest.raises(ValueError):
        mask_file(doc, tmp_path / "m.docx", vault, cfg)
