import stat

from data_mask.kinds import Kind
from data_mask.vault import Vault


def test_same_token_across_variants(tmp_path):
    with Vault(tmp_path / "v.db") as v:
        t = v.token_for(Kind.PHONE, "010-1234-5678")
        assert t == "MASK_PHONE_1"
        assert v.token_for(Kind.PHONE, "01012345678") == t
        assert v.token_for(Kind.PHONE, "010-9999-0000") == "MASK_PHONE_2"
        assert v.token_for(Kind.EMAIL, "a@example.com") == "MASK_EMAIL_1"
        entry = v.lookup(t)
        assert entry.first_raw == "010-1234-5678" and entry.variants == 2


def test_numeric_raw_restores_as_number(tmp_path):
    with Vault(tmp_path / "v.db") as v:
        token = v.token_for(Kind.PHONE, 1012345678)
        assert v.restore_value(token) == 1012345678
        assert isinstance(v.restore_value(token), int)
        assert v.restore_value(v.token_for("AMT", 1.5)) == 1.5


def test_persists_and_mode(tmp_path):
    path = tmp_path / "v.db"
    with Vault(path) as v:
        t = v.token_for(Kind.NAME, "홍길동")
    with Vault(path) as v:
        assert v.token_for(Kind.NAME, "홍 길동") == t
        assert v.restore_value(t) == "홍길동"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_unknown_token_returns_none(tmp_path):
    with Vault(tmp_path / "v.db") as v:
        assert v.lookup("MASK_NAME_9") is None and v.restore_value("MASK_NAME_9") is None


def test_variant_groups(tmp_path):
    with Vault(tmp_path / "v.db") as v:
        t = v.token_for(Kind.EMAIL, "Hong@Example.com")
        v.token_for(Kind.EMAIL, "hong@example.com")
        v.token_for(Kind.EMAIL, "kim@example.com")
        assert v.variant_groups() == [(t, ["Hong@Example.com", "hong@example.com"])]


def test_empty_value_is_not_tokenized(tmp_path):
    with Vault(tmp_path / "v.db") as v:
        assert v.token_for(Kind.NAME, "  ") is None
