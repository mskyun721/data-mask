from data_mask.kinds import Kind
from data_mask.textmask import count_tokens, mask_text, unmask_text

LOG = ('login ok user=홍길동 email=hong@example.com from 10.20.3.14 '
       '{"name": "김철수", "addr": "서울시 강남구 1", "amount": 3}')


def test_mask_log_line(vault, cfg):
    out, counts = mask_text(LOG, vault, cfg)
    for real in ["홍길동", "hong@example.com", "10.20.3.14", "김철수", "서울시 강남구 1"]:
        assert real not in out
    assert '"amount": 3' in out and counts[Kind.NAME] == 2 and counts[Kind.ADDR] == 1
    assert count_tokens(out) == 5


def test_roundtrip(vault, cfg):
    out, _ = mask_text(LOG, vault, cfg)
    assert unmask_text(out, vault) == (LOG, 5, 0)


def test_quoted_key_value(vault, cfg):
    out, _ = mask_text("name='홍 길동' addr=\"서울시 강남구 1\" status=ok", vault, cfg)
    assert out == "name='MASK_NAME_1' addr=\"MASK_ADDR_1\" status=ok"


def test_token_followed_by_hangul(vault, cfg):
    t1 = vault.token_for(Kind.NAME, "홍길동")
    for i in range(11):
        vault.token_for(Kind.NAME, f"이름{i}")
    text, restored, unknown = unmask_text(f"{t1}님과 MASK_NAME_12, MASK_NAME_999", vault)
    assert text == "홍길동님과 이름10, MASK_NAME_999" and (restored, unknown) == (2, 1)


def test_idempotent_on_masked_text(vault, cfg):
    once, _ = mask_text(LOG, vault, cfg)
    twice, counts = mask_text(once, vault, cfg)
    assert twice == once and sum(counts.values()) == 0


def test_skip_ranges_left_alone(vault, cfg):
    text = "hong@example.com kim@example.com"
    out, _ = mask_text(text, vault, cfg, skip=[(0, 16)])
    assert out == "hong@example.com MASK_EMAIL_1"


def test_known_values_masked_in_free_text(vault, cfg):
    from data_mask.textmask import KnownIndex, mask_known
    name = vault.token_for(Kind.NAME, "김철수")
    addr = vault.token_for(Kind.ADDR, "서울시 강남구 1")
    vault.token_for(Kind.EMAIL, "kim@example.com")
    vault.token_for("EMPNO", 12)          # 짧은 숫자는 대상이 아님
    index = KnownIndex(vault)
    text, counts = mask_known(f"담당 김철수님, 서울시 강남구 1 방문. 12건, {name} 유지", index)
    assert text == f"담당 {name}님, {addr} 방문. 12건, {name} 유지"
    assert counts == {Kind.NAME: 1, Kind.ADDR: 1}


def test_known_index_prefers_longest(vault, cfg):
    from data_mask.textmask import KnownIndex, mask_known
    short = vault.token_for(Kind.NAME, "김철")
    long = vault.token_for(Kind.NAME, "김철수")
    assert mask_known("김철수 김철", KnownIndex(vault))[0] == f"{long} {short}"
