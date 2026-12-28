"""같은 값의 표기 차이를 없애는 정규화."""
import ipaddress
import re
import unicodedata

from .kinds import Kind

_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u00a0"), None)


def to_text(raw: object) -> str:
    if isinstance(raw, float) and raw.is_integer():
        raw = int(raw)
    return str(raw)


def common(raw: object) -> str:
    text = unicodedata.normalize("NFKC", to_text(raw)).translate(_INVISIBLE)
    return text.strip()


def _phone(text: str) -> str:
    digits = re.sub(r"\D", "", text)
    if digits.startswith("82") and len(digits) >= 11:
        digits = "0" + digits[2:].lstrip("0")
    elif len(digits) in (9, 10) and not digits.startswith("0"):
        digits = "0" + digits  # 숫자 셀에서 앞자리 0 이 사라진 경우
    return digits


def _ip(text: str) -> str:
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return text.lower()


def normalize(kind: str, raw: object) -> str:
    text = common(raw)
    if kind == Kind.PHONE:
        return _phone(text)
    if kind == Kind.EMAIL:
        return text.lower()
    if kind == Kind.NAME:
        return re.sub(r"\s+", "", text)
    if kind == Kind.ADDR:
        return re.sub(r"\s+", " ", text)
    if kind == Kind.RRN:
        return re.sub(r"\D", "", text)
    if kind == Kind.MAC:
        hexes = re.sub(r"[^0-9a-fA-F]", "", text).lower()
        return ":".join(hexes[i:i + 2] for i in range(0, len(hexes), 2))
    if kind == Kind.HOST:
        return text.lower().rstrip(".")
    if kind == Kind.IP:
        return _ip(text)
    return text
