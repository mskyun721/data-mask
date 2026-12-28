"""명령줄 진입점. 출력에는 경로와 건수만 담고 실제 값은 담지 않는다."""
import argparse
import re
import sys
from pathlib import Path

from . import clipboard
from .config import Layout, Rule, approve_layout, load_config, load_terms, save_config, save_terms
from .files import SUPPORTED, TABULAR, layout_signature, unmask_file
from .jobs import Job, _abs, active_job, job_for_file, mask_into_job, set_active
from .kinds import BUILTIN, is_valid_kind
from .tabular import MaskReport, UnmaskReport
from .textmask import KnownIndex, mask_known, mask_text, unmask_text
from .xlsxmask import UnsupportedFile

OK, FAIL, WARN = 0, 1, 2


def format_report(report: MaskReport) -> list[str]:
    lines = [f"{report.src.name} → {report.dst}"]
    if report.counts:
        lines.append("  가린 값: " + ", ".join(f"{k} {n}" for k, n in sorted(report.counts.items())))
    for sheet, columns in report.columns.items():
        if columns:
            lines.append(f"  [{sheet}] " + ", ".join(f"{name} → {kind}" for name, kind in columns))
    if report.removed:
        lines.append("  제거: " + ", ".join(f"{k} {n}" for k, n in sorted(report.removed.items())))
    if report.empty_formulas:
        lines.append(f"  계산값 없는 수식 {report.empty_formulas}개는 빈 칸으로 둠")
    return lines


def output_path_for(src: Path, job: Job, cwd: Path) -> Path:
    """복원 파일 위치: 첫 원본의 폴더(없으면 현재 폴더). 기존 파일은 덮어쓰지 않는다.
    같은 결과 파일을 다시 복원할 때만 이 작업이 전에 만든 출력을 갱신한다."""
    previous = job.get_meta(f"out:{_abs(src)}")
    if previous and Path(previous) in job.outputs():
        return Path(previous)
    originals = job.originals()
    folder = originals[0].parent if originals else Path(cwd)
    candidate = folder / src.name
    number = 2
    while candidate.exists():
        candidate = folder / f"{src.stem} ({number}){src.suffix}"
        number += 1
    return candidate


def do_unmask(src: Path, job: Job, report: bool = False, cwd: Path | None = None) -> UnmaskReport:
    src = _abs(src)
    dst = output_path_for(src, job, cwd or Path.cwd())
    result = unmask_file(src, dst, job.vault)
    job.add_output(dst)
    job.set_meta(f"out:{src}", str(dst))
    if src.is_relative_to(job.work_dir):
        job.mark_unmasked(src)
    if report:
        notes = Path(str(dst) + ".variants.txt")
        lines = [f"{token}: " + " | ".join(raws) for token, raws in job.vault.variant_groups()]
        notes.write_text("\n".join(lines) + "\n", encoding="utf-8")
        job.add_output(notes)
    return result


def _job_or_default(name: str | None) -> Job:
    job = Job.open(name) if name else (active_job() or Job.open("default"))
    set_active(job.id)
    return job


def _cmd_mask(args) -> int:
    cfg = load_config()
    job = _job_or_default(args.job)
    layout = None
    if args.mask_col or args.keep_col or args.header_row:
        mask_cols = {}
        for item in args.mask_col or []:
            name, _, kind = item.rpartition("=")
            if not name or not is_valid_kind(kind):
                print("--mask-col 형식 오류: 머리글=종류(영문 대문자) 로 지정", file=sys.stderr)
                return FAIL
            mask_cols[name] = kind
        layout = Layout(args.header_row, mask_cols, set(args.keep_col or []))
    status = OK
    for name in args.files:
        src = _abs(Path(name))
        if not src.is_file() or src.suffix.lower() not in SUPPORTED:
            print(f"건너뜀(없는 파일이거나 지원하지 않는 형식): {src.name}", file=sys.stderr)
            status = FAIL
            continue
        try:
            if layout is not None and src.suffix.lower() in TABULAR:
                approve_layout(layout_signature(src), layout)  # 다음 마스킹과 자동 흐름에서도 같은 규칙을 쓴다
            print("\n".join(format_report(mask_into_job(job, src, cfg, layout))))
        except (UnsupportedFile, ValueError) as error:
            print(f"실패: {error}", file=sys.stderr)
            status = FAIL
    print(f"작업: {job.id} · 결과는 {job.work_dir} 에 저장한 뒤 data-mask unmask <파일>")
    return status


def _cmd_unmask(args) -> int:
    if args.clipboard:
        job = Job.find(args.job) if args.job else active_job()
        if job is None:
            print("대응표가 없습니다. 작업이 삭제됐다면 다시 마스킹해야 합니다.", file=sys.stderr)
            return FAIL
        try:
            text, restored, unknown = unmask_text(clipboard.read(), job.vault)
            clipboard.write(text)
        except clipboard.ClipboardUnavailable:
            print("클립보드를 쓸 수 없는 환경입니다.", file=sys.stderr)
            return FAIL
        print(f"클립보드 복원 {restored}건, 모르는 표식 {unknown}건 (작업 {job.id})")
        return WARN if unknown else OK
    if not args.file:
        print("복원할 파일을 지정하거나 --clipboard 를 쓰십시오.", file=sys.stderr)
        return FAIL
    src = _abs(Path(args.file))
    job = Job.find(args.job) if args.job else job_for_file(src)
    if job is None:
        print("대응표가 없습니다. 작업이 삭제됐다면 다시 마스킹해야 합니다.", file=sys.stderr)
        return FAIL
    if not src.is_file():
        print(f"없는 파일: {src.name}", file=sys.stderr)
        return FAIL
    try:
        result = do_unmask(src, job, args.report)
    except (UnsupportedFile, ValueError) as error:
        print(f"실패: {error}", file=sys.stderr)
        return FAIL
    print(f"복원 {result.restored}건 → {result.dst} (작업 {job.id})")
    if result.unknown or result.remaining:
        print(f"경고: 대응표에 없는 표식 {result.unknown}건, 남은 표식 {result.remaining}건")
        return WARN
    return OK


def _cmd_paste(args) -> int:
    cfg = load_config()
    job = _job_or_default(args.job)
    try:
        text, counts = mask_text(clipboard.read(), job.vault, cfg)
        text, found = mask_known(text, KnownIndex(job.vault))
        counts.update(found)
        job.vault.commit()
        clipboard.write(text)
    except clipboard.ClipboardUnavailable:
        print("클립보드를 쓸 수 없는 환경입니다.", file=sys.stderr)
        return FAIL
    print("클립보드 마스킹: " + (", ".join(f"{k} {n}" for k, n in sorted(counts.items())) or "가릴 값 없음"))
    return OK


def _cmd_finish(args) -> int:
    jobs = Job.all() if args.all else [j for j in [Job.find(args.job) if args.job else active_job()] if j]
    for job in jobs:
        job.delete()
    print(f"삭제한 작업 {len(jobs)}개")
    return OK


def _cmd_status(args) -> int:
    current = active_job()
    for job in Job.all():
        mark = "*" if current and current.id == job.id else " "
        print(f"{mark} {job.id}  생성 {job.created:%Y-%m-%d %H:%M}  원본 {len(job.originals())}개  "
              f"복원 대기 {len(job.pending_results())}개  {job.root}")
        for path in job.pending_results():
            print(f"    복원 대기: {path}")
    return OK


def _cmd_dict(args) -> int:
    terms = load_terms()
    if args.action == "add":
        save_terms(terms + args.terms)
    elif args.action == "remove":
        save_terms([t for t in terms if t not in args.terms])
    elif args.action == "clear":
        save_terms([])
    else:
        if not sys.stdout.isatty():  # 모델이 Bash 로 실행해도 값이 나가지 않게 한다
            print("등록 낱말은 터미널에서 직접 실행할 때만 보여 줍니다.", file=sys.stderr)
            return FAIL
        print("\n".join(terms))
        return OK
    print(f"등록 낱말 {len(load_terms())}개")
    return OK


def _cmd_rule(args) -> int:
    cfg = load_config()
    if args.action == "list":
        for rule in cfg.rules:
            print(f"{rule.name}  정규식: {rule.pattern or '-'}  머리글: {', '.join(rule.headers) or '-'}")
        return OK
    if args.action == "remove":
        cfg.rules = [r for r in cfg.rules if r.name != args.name]
        save_config(cfg)
        return OK
    if not is_valid_kind(args.name or "") or args.name in BUILTIN:
        print("종류 이름은 영문 대문자로 시작하는 2~16자(대문자·숫자)이고 기본 종류와 달라야 합니다.", file=sys.stderr)
        return FAIL
    headers = [h.strip() for h in (args.header or "").split(",") if h.strip()]
    if not args.pattern and not headers:
        print("--pattern 이나 --header 중 하나는 필요합니다.", file=sys.stderr)
        return FAIL
    if args.pattern:
        try:
            re.compile(args.pattern)
        except re.error:
            print("정규식이 올바르지 않습니다.", file=sys.stderr)
            return FAIL
    cfg.rules = [r for r in cfg.rules if r.name != args.name] + [Rule(args.name, args.pattern, headers)]
    save_config(cfg)
    print(f"규칙 {args.name} 등록. 이미 만든 사본은 다음 접근 때 다시 마스킹됩니다.")
    return OK


def _cmd_config(args) -> int:
    cfg = load_config()
    if args.section == "show":
        print("작업 폴더: " + (", ".join(map(str, cfg.work_dirs)) or "없음"))
        print("마스킹 제외 도메인: " + (", ".join(sorted(cfg.exclude_domains)) or "없음"))
        print("내부 도메인 접미사: " + ", ".join(sorted(cfg.internal_suffixes)))
        print(f"사용자 규칙 {len(cfg.rules)}개, 등록 낱말 {len(cfg.terms)}개")
        return OK
    if args.section == "work-dir":
        path = _abs(Path(args.value))
        cfg.work_dirs = [p for p in cfg.work_dirs if p != path] + ([path] if args.action == "add" else [])
    else:
        domain = args.value.lower().strip(".")
        cfg.exclude_domains.discard(domain)
        if args.action == "add":
            cfg.exclude_domains.add(domain)
    save_config(cfg)
    return OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="data-mask", description="AI 에 넘기는 데이터를 가리고 결과를 복원")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("mask", help="파일의 마스킹 사본 생성")
    p.add_argument("files", nargs="+")
    p.add_argument("--job")
    p.add_argument("--mask-col", action="append", metavar="머리글=종류")
    p.add_argument("--keep-col", action="append", metavar="머리글")
    p.add_argument("--header-row", type=int)
    p.set_defaults(func=_cmd_mask)

    p = sub.add_parser("unmask", help="결과 파일이나 클립보드의 표식을 실제 값으로 복원")
    p.add_argument("file", nargs="?")
    p.add_argument("--clipboard", action="store_true")
    p.add_argument("--job")
    p.add_argument("--report", action="store_true", help="하나로 묶인 표기 목록을 출력 옆에 저장")
    p.set_defaults(func=_cmd_unmask)

    p = sub.add_parser("paste", help="클립보드 본문 마스킹")
    p.add_argument("--job")
    p.set_defaults(func=_cmd_paste)

    p = sub.add_parser("finish", help="작업 데이터 삭제")
    p.add_argument("--job")
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=_cmd_finish)

    sub.add_parser("status", help="작업 목록").set_defaults(func=_cmd_status)

    p = sub.add_parser("dict", help="항상 가릴 낱말 관리")
    p.add_argument("action", choices=["add", "remove", "list", "clear"])
    p.add_argument("terms", nargs="*")
    p.set_defaults(func=_cmd_dict)

    p = sub.add_parser("rule", help="가릴 종류 추가(정규식, 컬럼 머리글)")
    p.add_argument("action", choices=["add", "remove", "list"])
    p.add_argument("name", nargs="?")
    p.add_argument("--pattern")
    p.add_argument("--header", help="쉼표로 구분한 머리글 낱말")
    p.set_defaults(func=_cmd_rule)

    p = sub.add_parser("config", help="설정")
    cs = p.add_subparsers(dest="section", required=True)
    cs.add_parser("show")
    for section in ("work-dir", "exclude-domain"):
        sp = cs.add_parser(section)
        sp.add_argument("action", choices=["add", "remove"])
        sp.add_argument("value")
    p.set_defaults(func=_cmd_config)

    for name, text in (("install", "hook 과 스킬 설치"), ("uninstall", "hook 과 스킬 제거"), ("doctor", "설치 상태 점검")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--settings", default=str(Path.home() / ".claude" / "settings.json"))
        p.add_argument("--skills", default=str(Path.home() / ".claude" / "skills"))
        p.add_argument("--yes", action="store_true")
        p.set_defaults(func=_cmd_install)

    sub.add_parser("hook", help="hook 이벤트 처리(표준 입력 JSON)").set_defaults(func=_cmd_hook)
    return parser


def _cmd_hook(args) -> int:
    from .hookmain import main as hook_main
    return hook_main()


def _cmd_install(args) -> int:
    from .install import apply_install, apply_uninstall, doctor, plan_install
    settings, skills = Path(args.settings), Path(args.skills)
    if args.command == "doctor":
        results = doctor(settings, skills)
        for name, ok, detail in results:
            print(f"{'OK  ' if ok else '확인'} {name}: {detail}")
        return OK if all(ok for _, ok, _ in results) else WARN
    try:
        if args.command == "uninstall":
            apply_uninstall(settings, skills)
            print("hook 과 스킬을 제거했습니다. 데이터 폴더는 `data-mask finish --all` 로 비웁니다.")
            return OK
        plan = plan_install(settings, skills)
        if not plan:
            print("이미 설치돼 있습니다.")
            return OK
        print("\n".join(plan))
        if not args.yes and input("적용할까요? [y/N] ").strip().lower() != "y":
            print("취소했습니다.")
            return FAIL
        apply_install(settings, skills)
    except ValueError as error:
        print(f"실패: {error}", file=sys.stderr)
        return FAIL
    print("설치했습니다. `data-mask config work-dir add <폴더>` 로 작업 폴더를 등록하십시오.")
    return OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except Exception as error:  # 예외 내용에 실제 값이 섞일 수 있어 종류만 알린다
        print(f"실패: 내부 오류({type(error).__name__})", file=sys.stderr)
        return FAIL


if __name__ == "__main__":
    sys.exit(main())
