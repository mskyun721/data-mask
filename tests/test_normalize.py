import pytest

from data_mask.kinds import Kind
from data_mask.normalize import normalize


@pytest.mark.parametrize("kind,a,b", [
    (Kind.PHONE, "010-1234-5678", "01012345678"),
    (Kind.PHONE, "+82 10 1234 5678", "010-1234-5678"),
    (Kind.PHONE, 1012345678, "010-1234-5678"),
    (Kind.EMAIL, " Hong@Example.COM ", "hong@example.com"),
    (Kind.NAME, "홍 길동", "홍길동"),
    (Kind.NAME, "홍길동\u200b", "홍길동"),
    (Kind.NAME, "ＡＢＣ", "ABC"),
    (Kind.ADDR, "서울시  강남구 ", "서울시 강남구"),
    (Kind.RRN, "900101-1234567", "9001011234567"),
    (Kind.MAC, "AA-BB-CC-DD-EE-FF", "aa:bb:cc:dd:ee:ff"),
    (Kind.HOST, "DB-01.Corp.Example.", "db-01.corp.example"),
    (Kind.IP, "2001:0DB8::0001", "2001:db8::1"),
    ("EMPNO", " E001234 ", "E001234"),
])
def test_same_value(kind, a, b):
    assert normalize(kind, a) == normalize(kind, b)


def test_different_values_stay_different():
    assert normalize(Kind.PHONE, "010-1234-5678") != normalize(Kind.PHONE, "010-1234-5679")
    assert normalize(Kind.NAME, "홍길동") != normalize(Kind.NAME, "홍길둥")


def test_float_cell_phone():
    assert normalize(Kind.PHONE, 1012345678.0) == "01012345678"
