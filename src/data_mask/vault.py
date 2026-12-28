"""원본 값과 표식의 대응표(SQLite)."""
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .kinds import make_token
from .normalize import normalize, to_text

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    kind TEXT NOT NULL, norm TEXT NOT NULL, token TEXT NOT NULL UNIQUE,
    first_raw TEXT NOT NULL, raw_type TEXT NOT NULL, PRIMARY KEY (kind, norm));
CREATE TABLE IF NOT EXISTS variants (token TEXT NOT NULL, raw TEXT NOT NULL, UNIQUE (token, raw));
"""


@dataclass
class Entry:
    kind: str
    norm: str
    token: str
    first_raw: str
    raw_type: str
    variants: int


def open_db(path: Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    os.chmod(path, 0o600)
    return sqlite3.connect(path, timeout=30)


class Vault:
    def __init__(self, path: Path, db: sqlite3.Connection | None = None):
        self.path = Path(path)
        self.db = db or open_db(self.path)
        self.db.executescript(_SCHEMA)
        self._cache: dict[tuple[str, str], str] = {}
        self.offset = 0  # 같은 이름의 작업을 다시 만들 때 예전 표식 번호와 겹치지 않게 하는 시작 번호

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        self.db.commit()
        self.db.close()

    def commit(self) -> None:
        self.db.commit()

    def token_for(self, kind: str, raw: object) -> str | None:
        """같은 정규화 값에는 같은 표식을 돌려준다. 빈 값은 None."""
        norm = normalize(kind, raw)
        if not norm:
            return None
        text = to_text(raw)
        key = (kind, norm)
        token = self._cache.get(key)
        if token is None:
            row = self.db.execute("SELECT token FROM entries WHERE kind=? AND norm=?", key).fetchone()
            if row:
                token = row[0]
            else:
                count = self.db.execute("SELECT COUNT(*) FROM entries WHERE kind=?", (kind,)).fetchone()[0]
                token = make_token(kind, self.offset + count + 1)
                raw_type = "int" if isinstance(raw, int) and not isinstance(raw, bool) else \
                    "float" if isinstance(raw, float) else "str"
                self.db.execute("INSERT INTO entries VALUES (?,?,?,?,?)", (kind, norm, token, text, raw_type))
            self._cache[key] = token
        self.db.execute("INSERT OR IGNORE INTO variants VALUES (?,?)", (token, text))
        return token

    def lookup(self, token: str) -> Entry | None:
        row = self.db.execute(
            "SELECT kind, norm, token, first_raw, raw_type FROM entries WHERE token=?", (token,)).fetchone()
        if not row:
            return None
        count = self.db.execute("SELECT COUNT(*) FROM variants WHERE token=?", (token,)).fetchone()[0]
        return Entry(*row, variants=count)

    def restore_value(self, token: str) -> object | None:
        row = self.db.execute("SELECT first_raw, raw_type FROM entries WHERE token=?", (token,)).fetchone()
        if not row:
            return None
        raw, raw_type = row
        if raw_type == "int":
            return int(raw)
        if raw_type == "float":
            return float(raw)
        return raw

    def restore_text(self, token: str) -> str | None:
        row = self.db.execute("SELECT first_raw FROM entries WHERE token=?", (token,)).fetchone()
        return row[0] if row else None

    def variant_groups(self) -> list[tuple[str, list[str]]]:
        rows = self.db.execute(
            "SELECT token, raw FROM variants WHERE token IN "
            "(SELECT token FROM variants GROUP BY token HAVING COUNT(*) > 1) ORDER BY token, rowid").fetchall()
        groups: dict[str, list[str]] = {}
        for token, raw in rows:
            groups.setdefault(token, []).append(raw)
        return list(groups.items())

    def known_values(self) -> list[tuple[str, str, str]]:
        """(원본 표기, 표식, 종류) 전체. 자유 서술 속 같은 값을 찾는 데 쓴다."""
        return self.db.execute(
            "SELECT v.raw, v.token, e.kind FROM variants v JOIN entries e ON e.token = v.token").fetchall()
