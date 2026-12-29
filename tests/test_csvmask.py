from data_mask.config import Layout
from data_mask.csvmask import mask_csv, read_headers_csv, unmask_csv


def test_columns_and_roundtrip(tmp_path, vault, cfg):
    src = tmp_path / "a.csv"
    src.write_text("이름,연락처,상태,비고\n홍길동,010-1234-5678,미납,문의 hong@example.com\n", encoding="utf-8")
    rep = mask_csv(src, tmp_path / "m.csv", vault, cfg)
    assert rep.columns["a.csv"] == [("이름", "NAME"), ("연락처", "PHONE"), ("상태", "유지"), ("비고", "유지")]
    assert rep.counts == {"NAME": 1, "PHONE": 1, "EMAIL": 1}
    lines = (tmp_path / "m.csv").read_text(encoding="utf-8").splitlines()
    assert lines == ["이름,연락처,상태,비고", "MASK_NAME_1,MASK_PHONE_1,미납,문의 MASK_EMAIL_1"]
    out = unmask_csv(tmp_path / "m.csv", tmp_path / "r.csv", vault)
    assert (tmp_path / "r.csv").read_bytes() == src.read_bytes()
    assert (out.restored, out.unknown, out.remaining) == (3, 0, 0)


def test_cp949_and_tab_preserved(tmp_path, vault, cfg):
    src = tmp_path / "a.tsv"
    src.write_bytes("성명\t주소\r\n김철수\t서울시 강남구 1\r\n".encode("cp949"))
    mask_csv(src, tmp_path / "m.tsv", vault, cfg)
    masked = (tmp_path / "m.tsv").read_bytes()
    assert masked == "성명\t주소\r\nMASK_NAME_1\tMASK_ADDR_1\r\n".encode("cp949")
    unmask_csv(tmp_path / "m.tsv", tmp_path / "r.tsv", vault)
    assert (tmp_path / "r.tsv").read_bytes() == src.read_bytes()


def test_utf8_bom_preserved(tmp_path, vault, cfg):
    src = tmp_path / "a.csv"
    src.write_bytes(b"\xef\xbb\xbf" + "이름\n홍길동\n".encode())
    mask_csv(src, tmp_path / "m.csv", vault, cfg)
    assert (tmp_path / "m.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    assert read_headers_csv(src) == ["이름"]


def test_layout_overrides(tmp_path, vault, cfg):
    src = tmp_path / "a.csv"
    src.write_text("사번,이름\nE001,홍길동\n", encoding="utf-8")
    rep = mask_csv(src, tmp_path / "m.csv", vault, cfg, Layout(mask_cols={"사번": "EMPNO"}, keep_cols={"이름"}))
    assert rep.columns["a.csv"] == [("사번", "EMPNO"), ("이름", "유지")]
    assert (tmp_path / "m.csv").read_text(encoding="utf-8").splitlines()[1] == "MASK_EMPNO_1,홍길동"


def test_restored_value_with_comma_is_quoted(tmp_path, vault, cfg):
    src = tmp_path / "a.csv"
    src.write_text('주소,상태\n"서울시 강남구, 1",ok\n', encoding="utf-8")
    mask_csv(src, tmp_path / "m.csv", vault, cfg)
    unmask_csv(tmp_path / "m.csv", tmp_path / "r.csv", vault)
    assert (tmp_path / "r.csv").read_text(encoding="utf-8") == src.read_text(encoding="utf-8")


def test_header_only_and_empty(tmp_path, vault, cfg):
    only = tmp_path / "h.csv"
    only.write_text("이름,상태\n", encoding="utf-8")
    assert mask_csv(only, tmp_path / "mh.csv", vault, cfg).counts == {}
    empty = tmp_path / "e.csv"
    empty.write_bytes(b"")
    assert mask_csv(empty, tmp_path / "me.csv", vault, cfg).columns == {"e.csv": []}
    assert (tmp_path / "me.csv").read_bytes() == b""


def test_known_name_in_free_text_column(tmp_path, vault, cfg):
    src = tmp_path / "a.csv"
    src.write_text("이름,비고\n홍길동,김철수 대리 접수\n김철수,홍길동 건 이관\n", encoding="utf-8")
    mask_csv(src, tmp_path / "m.csv", vault, cfg)
    assert (tmp_path / "m.csv").read_text(encoding="utf-8").splitlines()[1:] == [
        "MASK_NAME_1,MASK_NAME_2 대리 접수", "MASK_NAME_2,MASK_NAME_1 건 이관"]
    unmask_csv(tmp_path / "m.csv", tmp_path / "r.csv", vault)
    assert (tmp_path / "r.csv").read_bytes() == src.read_bytes()
