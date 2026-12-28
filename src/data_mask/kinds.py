"""종류 이름과 표식 형식."""
import re


class Kind:
    NAME = "NAME"
    ADDR = "ADDR"
    PHONE = "PHONE"
    EMAIL = "EMAIL"
    RRN = "RRN"
    IP = "IP"
    MAC = "MAC"
    HOST = "HOST"
    TERM = "TERM"


BUILTIN = (Kind.NAME, Kind.ADDR, Kind.PHONE, Kind.EMAIL, Kind.RRN, Kind.IP, Kind.MAC, Kind.HOST, Kind.TERM)

_KIND = r"[A-Z][A-Z0-9]{1,15}"
_KIND_RE = re.compile(_KIND)
# \b 는 한글이 붙은 표식(MASK_NAME_1님)에서 경계가 잡히지 않아 쓰지 않는다.
TOKEN_RE = re.compile(rf"(?<![A-Za-z0-9_])MASK_({_KIND})_(\d+)(?!\d)")


def is_valid_kind(name: str) -> bool:
    return bool(_KIND_RE.fullmatch(name))


def make_token(kind: str, n: int) -> str:
    return f"MASK_{kind}_{n}"
