"""문자열 안에서 가릴 값을 찾고, 컬럼 머리글의 종류를 판정한다."""
import ipaddress
import re
from dataclasses import dataclass

from .config import Config
from .kinds import Kind


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str


_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://(?:[^\s/@\"'<>]*@)?(\[[0-9A-Fa-f:]+\]|[^\s/:?#\"'<>\]]+)")
_IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w]|\.\d)")
_IPV6 = re.compile(r"(?<![\w:.])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![\w:])")
_MAC = re.compile(r"(?<![\w:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![\w:-])")
_RRN = re.compile(r"(?<!\d)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])-[1-8]\d{6}(?!\d)")
_PHONE = re.compile(
    r"(?<![\w.-])(?:\+82[\s.-]?\d{1,2}|0\d{1,2})[\s.-]?\d{3,4}[\s.-]?\d{4}(?![\w]|[.-]\d)")
_HOST = re.compile(rf"(?<![\w.@-]){_LABEL}(?:\.{_LABEL})+(?![\w-])")

_TLDS = {
    "com", "net", "org", "io", "kr", "dev", "app", "cloud", "co", "ai", "biz", "info", "me", "us", "jp", "cn",
    "uk", "de", "fr", "eu", "tv", "xyz", "site", "online", "tech", "store", "edu", "gov", "mil", "int",
    "example", "test", "invalid",
}
_FILE_EXTS = {
    "xlsx", "xlsm", "xls", "csv", "tsv", "py", "md", "txt", "json", "log", "sh", "sql", "yaml", "yml", "toml",
    "js", "ts", "html", "css", "xml", "pdf", "docx", "pptx", "zip", "gz", "tar", "png", "jpg", "jpeg", "db",
    "java", "kt", "go", "rs", "c", "h", "cpp", "ini", "cfg", "conf", "bak", "tmp", "lock",
}
_SKIP_IPS = {"127.0.0.1", "0.0.0.0", "::1", "::"}


def _is_host(text: str, cfg: Config) -> bool:
    host = text.lower().rstrip(".")
    labels = host.split(".")
    last = labels[-1]
    if last in _FILE_EXTS or host.replace(".", "").isdigit():
        return False
    if last not in _TLDS and last not in cfg.internal_suffixes:
        return False
    return not any(host == d or host.endswith("." + d) for d in cfg.exclude_domains)


def _ipv4_ok(text: str) -> bool:
    return all(int(part) <= 255 for part in text.split(".")) and text not in _SKIP_IPS


def _ipv6_ok(text: str) -> bool:
    if text in _SKIP_IPS:
        return False
    try:
        ipaddress.IPv6Address(text)
    except ValueError:
        return False
    return True


def _candidates(text: str, cfg: Config):
    """(우선순위, 시작, 끝, 종류) 후보. 우선순위가 낮은 숫자일수록 먼저 채택된다."""
    for rule in cfg.rules:
        if rule.pattern:
            for m in re.finditer(rule.pattern, text):
                if m.end() > m.start():
                    yield 0, m.start(), m.end(), rule.name
    for m in _EMAIL.finditer(text):
        yield 1, m.start(), m.end(), Kind.EMAIL
    for m in _URL.finditer(text):
        host = m.group(1).strip("[]")
        start = m.start(1) + (1 if m.group(1).startswith("[") else 0)
        end = start + len(host)
        if _IPV4.fullmatch(host):
            if _ipv4_ok(host):
                yield 2, start, end, Kind.IP
        elif ":" in host:
            if _ipv6_ok(host):
                yield 2, start, end, Kind.IP
        elif host.lower() != "localhost" and not any(
                host.lower() == d or host.lower().endswith("." + d) for d in cfg.exclude_domains):
            yield 2, start, end, Kind.HOST
        else:
            yield 2, start, end, None  # 가리지 않지만 다른 규칙이 건드리지 못하게 자리를 잡는다
    for m in _IPV4.finditer(text):
        if _ipv4_ok(m.group()):
            yield 3, m.start(), m.end(), Kind.IP
        else:
            yield 3, m.start(), m.end(), None
    for m in _MAC.finditer(text):
        yield 4, m.start(), m.end(), Kind.MAC
    for m in _IPV6.finditer(text):
        if _ipv6_ok(m.group()):
            yield 4, m.start(), m.end(), Kind.IP
    for m in _RRN.finditer(text):
        yield 5, m.start(), m.end(), Kind.RRN
    for m in _PHONE.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 9 <= len(digits) <= 13:
            yield 6, m.start(), m.end(), Kind.PHONE
    for m in _HOST.finditer(text):
        if _is_host(m.group(), cfg):
            yield 7, m.start(), m.end(), Kind.HOST
    flags = 0 if cfg.term_case_sensitive else re.IGNORECASE
    for term in cfg.terms:
        if not term:
            continue
        pattern = rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])"
        for m in re.finditer(pattern, text, flags):
            yield 8, m.start(), m.end(), Kind.TERM


def find_spans(text: str, cfg: Config, skip=()) -> list[Span]:
    taken: list[tuple[int, int]] = list(skip)
    spans: list[Span] = []
    for _, start, end, kind in sorted(_candidates(text, cfg), key=lambda c: (c[0], c[1], -c[2])):
        if any(start < e and s < end for s, e in taken):
            continue
        taken.append((start, end))
        if kind is not None:
            spans.append(Span(start, end, kind))
    return sorted(spans, key=lambda s: s.start)


def _header_key(name: object) -> str:
    return re.sub(r"[\s\-_.()\[\]/]", "", str(name)).lower()


def _header_tokens(name: object) -> set[str]:
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(name))
    return {t.lower() for t in re.findall(r"[A-Za-z]+|[^\x00-\x7f]+|\d+", spaced)}


def _word_matches(word: str, key: str, tokens: set[str]) -> bool:
    if word.startswith("="):  # 머리글 전체 일치
        return key == word[1:]
    if word.startswith("$"):  # 낱말 단위 일치 ("서버 IP", "client_ip" 는 맞고 "zip" 은 아님)
        return word[1:] in tokens
    return _header_key(word) in key


def classify_header(name: object, cfg: Config) -> str | None:
    key = _header_key(name)
    if not key:
        return None
    tokens = _header_tokens(name)
    for rule in cfg.rules:
        if any(_header_key(h) and _header_key(h) in key for h in rule.headers):
            return rule.name
    for kind, words in cfg.header_rules.items():
        if any(_word_matches(w, key, tokens) for w in words):
            return kind
    return None
