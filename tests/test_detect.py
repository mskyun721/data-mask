import pytest

from data_mask.config import Config, Rule
from data_mask.detect import classify_header, find_spans
from data_mask.kinds import Kind


def kinds(text, cfg=None, skip=()):
    cfg = cfg or Config.default()
    return [(text[s.start:s.end], s.kind) for s in find_spans(text, cfg, skip)]


def test_patterns():
    t = ("user hong@example.com 010-1234-5678 from 10.20.3.14 host db-01.corp.example "
         "mac aa:bb:cc:dd:ee:ff rrn 900101-1234567")
    assert kinds(t) == [("hong@example.com", Kind.EMAIL), ("010-1234-5678", Kind.PHONE), ("10.20.3.14", Kind.IP),
                        ("db-01.corp.example", Kind.HOST), ("aa:bb:cc:dd:ee:ff", Kind.MAC),
                        ("900101-1234567", Kind.RRN)]


def test_url_masks_host_only():
    assert kinds("https://api.corp.example/v1/users?id=3") == [("api.corp.example", Kind.HOST)]
    assert kinds("http://10.20.3.14:8080/x") == [("10.20.3.14", Kind.IP)]


def test_not_masked():
    assert kinds("127.0.0.1 0.0.0.0 localhost report.xlsx main.py v1.2.3 2026-12-28 10:02:11 3.14 1,234,567") == []


def test_phone_forms():
    for text in ["01012345678", "010 1234 5678", "+82 10-1234-5678", "02-123-4567", "031-1234-5678"]:
        assert kinds(text) == [(text, Kind.PHONE)], text


def test_internal_suffix_and_exclude():
    cfg = Config.default()
    cfg.exclude_domains = {"github.com"}
    assert kinds("db-prod-01.internal github.com api.github.com", cfg) == [("db-prod-01.internal", Kind.HOST)]


def test_terms():
    cfg = Config.default()
    cfg.terms = ["service-a", "가나상사"]
    assert kinds("deploy service-a now, 가나상사에 통보, myservice-ab", cfg) == [
        ("service-a", Kind.TERM), ("가나상사", Kind.TERM)]


def test_ipv6():
    assert kinds("from 2001:db8::1 at 10:02:11") == [("2001:db8::1", Kind.IP)]


def test_skip_ranges():
    text = "hong@example.com kim@example.com"
    assert kinds(text, skip=[(0, 16)]) == [("kim@example.com", Kind.EMAIL)]


def test_custom_rule_pattern_wins():
    cfg = Config.default()
    cfg.rules = [Rule("EMPNO", r"E\d{6}", ["사번"])]
    assert kinds("emp E001234 / 010-1234-5678", cfg) == [("E001234", "EMPNO"), ("010-1234-5678", Kind.PHONE)]
    assert classify_header("사번", cfg) == "EMPNO"


@pytest.mark.parametrize("name,kind", [
    ("이름", Kind.NAME), ("성명", Kind.NAME), ("담당자명", Kind.NAME), ("Name", Kind.NAME),
    ("주소", Kind.ADDR), ("휴대폰번호", Kind.PHONE), ("연락처", Kind.PHONE), ("E-mail", Kind.EMAIL),
    ("이메일 주소", Kind.EMAIL), ("서버 IP", Kind.IP), ("IP주소", Kind.IP), ("hostname", Kind.HOST),
    ("서버명", Kind.HOST), ("MAC 주소", Kind.MAC), ("주민등록번호", Kind.RRN),
    ("client_ip", Kind.IP), ("srcIp", Kind.IP), ("user", Kind.NAME), ("user_id", None),
    ("금액", None), ("상태", None), ("사번", None), ("zip", None), ("description", None), ("hotel", None),
])
def test_classify_header(name, kind):
    assert classify_header(name, Config.default()) == kind
