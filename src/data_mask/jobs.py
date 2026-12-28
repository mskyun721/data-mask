"""작업(세션) 단위 폴더: 대응표, 마스킹 사본, 작업 공간, 경로 등록부."""
import datetime
import json
import os
import re
import shutil
from pathlib import Path

from .config import Config, Layout, approved_layout, home
from .files import RESULT_TEXT, SUPPORTED, layout_signature, mask_file
from .tabular import MaskReport
from .vault import Vault, open_db

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (original TEXT PRIMARY KEY, masked TEXT NOT NULL, mtime INTEGER, version TEXT);
CREATE TABLE IF NOT EXISTS outputs (path TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS unmasked (path TEXT PRIMARY KEY, mtime INTEGER);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def _jobs_root() -> Path:
    path = home() / "jobs"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def _safe_id(job_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", job_id)[:80] or "default"


def _abs(path: Path) -> Path:
    return Path(os.path.abspath(Path(path).expanduser()))


class Job:
    def __init__(self, job_id: str, root: Path):
        self.id = job_id
        self.root = root
        self.masked_dir = root / "masked"
        self.work_dir = root / "work"
        self.db = open_db(root / "vault.db")
        self.db.executescript(_SCHEMA)
        self.vault = Vault(root / "vault.db", self.db)
        self.vault.offset = int(self.get_meta("offset") or 0)

    @classmethod
    def open(cls, job_id: str, now: datetime.datetime | None = None) -> "Job":
        job_id = _safe_id(job_id)
        root = _jobs_root() / job_id
        for folder in (root, root / "masked", root / "work"):
            folder.mkdir(mode=0o700, exist_ok=True)
            os.chmod(folder, 0o700)
        job = cls(job_id, root)
        if job.get_meta("created") is None:
            job.set_meta("created", (now or datetime.datetime.now()).isoformat())
            offset = _generations().get(job_id, 0) * 100_000
            job.set_meta("offset", str(offset))
            job.vault.offset = offset
        return job

    @classmethod
    def find(cls, job_id: str) -> "Job | None":
        root = _jobs_root() / _safe_id(job_id)
        return cls(_safe_id(job_id), root) if (root / "vault.db").is_file() else None

    @classmethod
    def all(cls) -> list["Job"]:
        return [job for d in sorted(_jobs_root().iterdir()) if d.is_dir() and (job := cls.find(d.name))]

    @property
    def created(self) -> datetime.datetime:
        value = self.get_meta("created")
        return datetime.datetime.fromisoformat(value) if value else datetime.datetime.now()

    @property
    def last_used(self) -> datetime.datetime:
        value = self.get_meta("last_used")
        return datetime.datetime.fromisoformat(value) if value else self.created

    def touch(self, now: datetime.datetime | None = None) -> None:
        self.set_meta("last_used", (now or datetime.datetime.now()).isoformat())

    def close(self) -> None:
        self.db.commit()
        self.db.close()

    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str | None) -> None:
        if value is None:
            self.db.execute("DELETE FROM meta WHERE key=?", (key,))
        else:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))
        self.db.commit()

    def register(self, original: Path) -> Path:
        """원본에 사본 경로를 배정한다. 같은 원본은 항상 같은 사본 경로."""
        original = _abs(original)
        existing = self.masked_for(original)
        if existing:
            return existing
        used = {row[0] for row in self.db.execute("SELECT masked FROM files")}
        safe = re.sub(r"[^\w.\-]", "_", original.name)  # 셸에서 인용 없이 쓸 수 있는 이름
        candidate = self.masked_dir / safe
        number = 2
        while str(candidate) in used:
            candidate = self.masked_dir / f"{Path(safe).stem}-{number}{original.suffix}"
            number += 1
        self.db.execute("INSERT INTO files VALUES (?,?,NULL,NULL)", (str(original), str(candidate)))
        self.db.commit()
        return candidate

    def masked_for(self, original: Path) -> Path | None:
        row = self.db.execute("SELECT masked FROM files WHERE original=?", (str(_abs(original)),)).fetchone()
        return Path(row[0]) if row else None

    def originals(self) -> list[Path]:
        return [Path(r[0]) for r in self.db.execute("SELECT original FROM files ORDER BY rowid")]

    def mapping(self) -> dict[Path, Path]:
        return {Path(o): Path(m) for o, m in self.db.execute("SELECT original, masked FROM files ORDER BY rowid")}

    def needs_refresh(self, original: Path, version: str = "") -> bool:
        original = _abs(original)
        row = self.db.execute("SELECT masked, mtime, version FROM files WHERE original=?", (str(original),)).fetchone()
        if not row or row[1] is None or not Path(row[0]).is_file():
            return True
        return row[1] != original.stat().st_mtime_ns or (row[2] or "") != version

    def mark_masked(self, original: Path, version: str = "") -> None:
        original = _abs(original)
        self.db.execute("UPDATE files SET mtime=?, version=? WHERE original=?",
                        (original.stat().st_mtime_ns, version, str(original)))
        self.db.commit()

    def add_output(self, path: Path) -> None:
        self.db.execute("INSERT OR IGNORE INTO outputs VALUES (?)", (str(_abs(path)),))
        self.db.commit()

    def outputs(self) -> list[Path]:
        return [Path(r[0]) for r in self.db.execute("SELECT path FROM outputs ORDER BY rowid")]

    def pending_results(self) -> list[Path]:
        """작업 공간의 결과 파일 중 아직 복원하지 않았거나 복원 뒤 다시 바뀐 것."""
        done = dict(self.db.execute("SELECT path, mtime FROM unmasked"))
        return [p for p in sorted(self.work_dir.rglob("*"))
                if p.is_file() and not p.name.startswith("paste-") and _is_result(p)
                and done.get(str(p)) != p.stat().st_mtime_ns]

    def mark_unmasked(self, src: Path) -> None:
        src = _abs(src)
        self.db.execute("INSERT OR REPLACE INTO unmasked VALUES (?,?)", (str(src), src.stat().st_mtime_ns))
        self.db.commit()

    def delete(self) -> None:
        try:
            self.db.close()
        finally:
            shutil.rmtree(self.root, ignore_errors=True)
            generations = _generations()
            generations[self.id] = generations.get(self.id, 0) + 1
            path = home() / "generations.json"
            path.write_text(json.dumps(dict(list(generations.items())[-500:])))
            os.chmod(path, 0o600)
            marker = home() / "active"
            if marker.is_file() and marker.read_text().strip() == self.id:
                marker.unlink()


def _generations() -> dict[str, int]:
    """작업 이름별 삭제 횟수. 다시 만든 작업의 표식 번호가 예전 것과 겹치지 않게 하는 데 쓴다."""
    path = home() / "generations.json"
    try:
        return dict(json.loads(path.read_text())) if path.is_file() else {}
    except (ValueError, OSError):
        return {}


def _is_result(path: Path) -> bool:
    suffix = path.suffix.lower()
    if suffix in SUPPORTED:
        return True
    if suffix in RESULT_TEXT:
        try:
            return b"MASK_" in path.read_bytes()
        except OSError:
            return False
    return False


def set_active(job_id: str) -> None:
    marker = home() / "active"
    marker.write_text(_safe_id(job_id))
    os.chmod(marker, 0o600)


def active_job() -> Job | None:
    marker = home() / "active"
    return Job.find(marker.read_text().strip()) if marker.is_file() else None


def job_for_file(path: Path) -> Job | None:
    """파일이 어느 작업 폴더 안에 있으면 그 작업, 아니면 활성 작업."""
    path = _abs(path)
    root = _jobs_root()
    if path.is_relative_to(root):
        parts = path.relative_to(root).parts
        if parts:
            return Job.find(parts[0])
    return active_job()


def sweep(now: datetime.datetime, max_age_hours: int = 24, keep: str | None = None) -> list[str]:
    """마지막으로 쓴 지 오래된 작업은 복원 대기 파일이 있어도 지운다."""
    removed = []
    for job in Job.all():
        if job.id != keep and now - job.last_used > datetime.timedelta(hours=max_age_hours):
            job.delete()
            removed.append(job.id)
        else:
            job.close()
    return removed


def mask_into_job(job: Job, src: Path, cfg: Config, layout: Layout | None = None) -> MaskReport:
    """원본을 작업의 사본으로 마스킹한다. 양식 규칙을 주지 않으면 승인된 양식의 규칙을 쓴다."""
    src = _abs(src)
    if layout is None:
        signature = layout_signature(src)
        layout = approved_layout(signature) if signature else None
    dst = job.register(src)
    report = mask_file(src, dst, job.vault, cfg, layout)
    os.chmod(dst, 0o600)
    job.mark_masked(src, cfg.version())
    return report
