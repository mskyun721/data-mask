from data_mask.kinds import TOKEN_RE, Kind, is_valid_kind, make_token


def test_make_token():
    assert make_token(Kind.EMAIL, 7) == "MASK_EMAIL_7"


def test_token_regex_boundaries():
    found = [m.group(0) for m in TOKEN_RE.finditer("MASK_NAME_1님 MASK_NAME_12,XMASK_IP_3 MASK_EMPNO_4")]
    assert found == ["MASK_NAME_1", "MASK_NAME_12", "MASK_EMPNO_4"]


def test_custom_kind_names():
    assert is_valid_kind("EMPNO") and is_valid_kind("ACCT2")
    assert not is_valid_kind("empno") and not is_valid_kind("A") and not is_valid_kind("EMP_NO")
