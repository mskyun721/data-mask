import datetime
import os
import stat

from data_mask.files import mask_file
from data_mask.jobs import Job, active_job, job_for_file, set_active, sweep


def make_csv(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_two_files_share_tokens(home, tmp_path, cfg):
    job = Job.open("s1")
    a = make_csv(tmp_path / "a.csv", "이메일\nhong@example.com\n")
    b = make_csv(tmp_path / "b.csv", "E-mail\nHong@Example.com \n")
    for f in (a, b):
        mask_file(f, job.register(f), job.vault, cfg)
    assert job.masked_for(a).read_text().splitlines()[1] == job.masked_for(b).read_text().splitlines()[1] == "MASK_EMAIL_1"
    assert job.originals() == [a, b]


def test_register_same_name_from_other_folder(home, tmp_path):
    job = Job.open("s1")
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    a, b = make_csv(tmp_path / "x" / "a.csv", "1"), make_csv(tmp_path / "y" / "a.csv", "2")
    assert job.register(a) == job.register(a) != job.register(b)
    assert job.register(a).parent == job.masked_dir


def test_refresh_keeps_tokens(home, tmp_path, cfg):
    job = Job.open("s1")
    src = make_csv(tmp_path / "a.csv", "이름\n홍길동\n")
    assert job.needs_refresh(src, cfg.version())
    mask_file(src, job.register(src), job.vault, cfg)
    job.mark_masked(src, cfg.version())
    assert not job.needs_refresh(src, cfg.version())
    make_csv(src, "이름\n김철수\n홍길동\n")
    os.utime(src, ns=(1, 1))
    assert job.needs_refresh(src, cfg.version())
    mask_file(src, job.register(src), job.vault, cfg)
    assert job.masked_for(src).read_text().splitlines()[1:] == ["MASK_NAME_2", "MASK_NAME_1"]
    job.mark_masked(src, cfg.version())
    assert job.needs_refresh(src, "other-version")


def test_pending_results(home):
    job = Job.open("s1")
    assert job.pending_results() == []
    result = job.work_dir / "merged.csv"
    result.write_text("이름\nMASK_NAME_1\n")
    (job.work_dir / "script.py").write_text("print(1)")
    assert job.pending_results() == [result]
    job.mark_unmasked(result)
    assert job.pending_results() == []
    result.write_text("이름\nMASK_NAME_2\n")
    os.utime(result, ns=(5, 5))
    assert job.pending_results() == [result]


def test_outputs_recorded(home, tmp_path):
    job = Job.open("s1")
    job.add_output(tmp_path / "out.xlsx")
    assert job.outputs() == [tmp_path / "out.xlsx"]


def test_delete_removes_everything(home):
    job = Job.open("s1")
    set_active("s1")
    root = job.root
    job.delete()
    assert not root.exists() and active_job() is None and Job.find("s1") is None


def test_sweep_24h(home):
    now = datetime.datetime(2026, 12, 28, 12, 0)
    old = Job.open("old", now=now - datetime.timedelta(hours=25))
    (old.work_dir / "pending.csv").write_text("MASK_NAME_1")
    old.close()
    Job.open("fresh", now=now - datetime.timedelta(hours=23)).close()
    assert sweep(now) == ["old"]
    assert Job.find("old") is None and Job.find("fresh") is not None


def test_modes(home):
    job = Job.open("s1")
    assert stat.S_IMODE(job.root.stat().st_mode) == 0o700
    assert stat.S_IMODE((job.root / "vault.db").stat().st_mode) == 0o600


def test_job_for_file(home, tmp_path):
    assert job_for_file(tmp_path / "x.csv") is None
    a, b = Job.open("a"), Job.open("b")
    set_active("b")
    assert job_for_file(a.work_dir / "x.csv").id == "a"
    assert job_for_file(tmp_path / "x.csv").id == "b"


def test_job_id_sanitized(home):
    assert Job.open("../../etc").root.parent == home / "jobs"
