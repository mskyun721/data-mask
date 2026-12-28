"""설정, 등록 낱말, 승인된 양식."""
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .kinds import Kind

DEFAULT_HEADER_RULES = {
    # 판정 순서가 곧 우선순위다. "hostname" 이 NAME 으로 잡히지 않게 HOST 가 NAME 보다 앞선다.
    Kind.EMAIL: ["이메일", "메일", "email", "mail"],
    Kind.PHONE: ["전화", "연락처", "휴대폰", "핸드폰", "phone", "mobile", "=tel", "telno", "팩스", "=fax"],
    Kind.RRN: ["주민등록", "주민번호", "=rrn", "=ssn"],
    Kind.IP: ["$ip", "ipaddr", "ip주소", "아이피"],
    Kind.MAC: ["=mac", "macaddr", "mac주소"],
    Kind.HOST: ["host", "호스트", "서버명", "도메인", "domain", "=url", "fqdn"],
    Kind.ADDR: ["주소", "address", "=addr", "거주지"],
    Kind.NAME: ["이름", "성명", "성함", "담당자", "고객명", "사용자명", "직원명", "대표자", "사용자", "name", "=user"],
}
DEFAULT_PASSTHROUGH = {".py", ".sql", ".sh", ".md", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".js", ".ts",
                       ".html", ".css", ".ipynb", ".r", ".java", ".kt", ".go"}


def home() -> Path:
    path = Path(os.environ.get("DATA_MASK_HOME") or Path.home() / ".data-mask")
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _write_private(path: Path, data: object) -> None:
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    os.chmod(path, 0o600)


def _read_json(path: Path, default):
    if not path.is_file():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass
class Rule:
    name: str
    pattern: str | None = None
    headers: list[str] = field(default_factory=list)


@dataclass
class Config:
    work_dirs: list[Path] = field(default_factory=list)
    exclude_domains: set[str] = field(default_factory=set)
    internal_suffixes: set[str] = field(default_factory=lambda: {"internal", "local", "corp", "lan"})
    header_rules: dict[str, list[str]] = field(default_factory=lambda: {k: list(v) for k, v in DEFAULT_HEADER_RULES.items()})
    passthrough_exts: set[str] = field(default_factory=lambda: set(DEFAULT_PASSTHROUGH))
    rules: list[Rule] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)
    term_case_sensitive: bool = False

    @classmethod
    def default(cls) -> "Config":
        return cls()

    def version(self) -> str:
        """마스킹 결과에 영향을 주는 설정의 해시. 바뀌면 사본을 다시 만든다."""
        payload = json.dumps([
            sorted(self.exclude_domains), sorted(self.internal_suffixes), self.header_rules,
            [[r.name, r.pattern, r.headers] for r in self.rules], self.terms, self.term_case_sensitive,
        ], ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]


def load_terms() -> list[str]:
    return list(_read_json(home() / "terms.json", []))


def save_terms(terms: list[str]) -> None:
    _write_private(home() / "terms.json", list(dict.fromkeys(terms)))


def load_config() -> Config:
    raw = _read_json(home() / "config.json", {})
    cfg = Config.default()
    cfg.work_dirs = [Path(p) for p in raw.get("work_dirs", [])]
    cfg.exclude_domains = set(raw.get("exclude_domains", []))
    if "internal_suffixes" in raw:
        cfg.internal_suffixes = set(raw["internal_suffixes"])
    for kind, words in raw.get("extra_headers", {}).items():
        cfg.header_rules.setdefault(kind, []).extend(words)
    if "passthrough_exts" in raw:
        cfg.passthrough_exts = set(raw["passthrough_exts"])
    cfg.rules = [Rule(r["name"], r.get("pattern"), list(r.get("headers", []))) for r in raw.get("rules", [])]
    cfg.term_case_sensitive = bool(raw.get("term_case_sensitive", False))
    cfg.terms = load_terms()
    return cfg


def save_config(cfg: Config) -> None:
    extra = {k: [w for w in v if w not in DEFAULT_HEADER_RULES.get(k, [])] for k, v in cfg.header_rules.items()}
    _write_private(home() / "config.json", {
        "work_dirs": [str(p) for p in cfg.work_dirs],
        "exclude_domains": sorted(cfg.exclude_domains),
        "internal_suffixes": sorted(cfg.internal_suffixes),
        "extra_headers": {k: v for k, v in extra.items() if v},
        "passthrough_exts": sorted(cfg.passthrough_exts),
        "rules": [{"name": r.name, "pattern": r.pattern, "headers": r.headers} for r in cfg.rules],
        "term_case_sensitive": cfg.term_case_sensitive,
    })


@dataclass
class Layout:
    """표 형식 파일의 양식별 컬럼 규칙."""
    header_row: int | None = None
    mask_cols: dict[str, str] = field(default_factory=dict)
    keep_cols: set[str] = field(default_factory=set)


def approved_layout(sig: str) -> Layout | None:
    raw = _read_json(home() / "layouts.json", {}).get(sig)
    if raw is None:
        return None
    return Layout(raw.get("header_row"), dict(raw.get("mask_cols", {})), set(raw.get("keep_cols", [])))


def approve_layout(sig: str, layout: Layout) -> None:
    path = home() / "layouts.json"
    data = _read_json(path, {})
    data[sig] = {"header_row": layout.header_row, "mask_cols": layout.mask_cols, "keep_cols": sorted(layout.keep_cols)}
    _write_private(path, data)


def in_work_dirs(cwd: Path, cfg: Config) -> bool:
    """세션의 현재 폴더가 등록한 작업 폴더 안인지. hook 은 그 안에서만 동작한다."""
    cwd = Path(os.path.realpath(Path(cwd).expanduser()))
    return any(cwd.is_relative_to(Path(os.path.realpath(Path(folder).expanduser()))) for folder in cfg.work_dirs)
