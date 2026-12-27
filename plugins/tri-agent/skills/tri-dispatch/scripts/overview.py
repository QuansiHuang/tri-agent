"""只读查询本机目标历史。仅输出白名单字段，不轮询、不落锁、不派发。"""
import argparse
from collections import defaultdict
import datetime as dt
import json
from pathlib import Path
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle


INTERRUPTED = ("blocked", "paused")
PHASES = ("implement", "waiting_dsh", "review", "waiting_agy", "judge", "blocked", "paused", "accepted")
INVALID = (
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    IndexError,
    OverflowError,
    RecursionError,
    OSError,
)


def instant(value):
    when = dt.datetime.fromisoformat(value)
    cycle.require(when.tzinfo is not None, "历史时间缺少时区")
    return when.astimezone(dt.timezone.utc)


def read_record(path):
    info = cycle.handoff.normal(path).lstat()
    cycle.require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "记录须为普通文件")
    return cycle.desktop.read(path)


def load(path):
    state = read_record(path)
    cycle.validate_history(state, path.stem)
    return state, instant(state["updated"])


def histories():
    try:
        cycle.handoff.normal(cycle.BASE)
    except FileNotFoundError:
        return
    for path in cycle.BASE.iterdir():
        if not re.fullmatch(r"[0-9a-f]{16}\.json", path.name):
            continue
        try:
            state, updated = load(path)
        except INVALID:
            yield path.stem, None, None
            continue
        yield path.stem, state, updated


def job_state(state, role, now):
    """仅看已保存的任务，不调用会写回回执和清理队列的 auto.check。"""
    turn = state["rounds"][-1]
    ident = turn[role + "_job"]
    try:
        cycle.handoff.normal(cycle.auto.OUT)
        job = read_record(cycle.auto.OUT / (ident + ".json"))
        owner = job["cycle"]
        worker = job["workers"][role]
        target = state["targets"][role]
        if not (
            job["id"] == ident
            and job["managed"] is True
            and not job.get("verified_closed")
            and type(owner["round"]) is int
            and owner == dict(id=state["id"], role=role, round=turn["round"])
            and set(job["workers"]) == {role}
            and all(worker[key] == target[key] for key in ("session", "title"))
            and Path(worker["root"]) == Path(state.get("physical_roots", {}).get(role, target["cwd"]))
        ):
            return "unknown"
        if job["published"] is False and job.get("publication_error") == "not_published":
            return "not_published"
        if job["published"] is not True or type(job["ok"]) is not bool:
            return "unknown"
        if job["ok"]:
            return "result_recorded"
        # deadline 只约束收件，不代表任务的执行期限。
        expires = instant(job["expires"])
        if expires - instant(job["created"]) != dt.timedelta(seconds=state["ttl"]):
            return "unknown"
        return "expired" if now >= expires else "waiting"
    except INVALID:
        return "unknown"


def summarize(state, updated, now):
    phase = state["phase"]
    turn = state["rounds"][-1]
    last = "agy" if "agy_job" in turn else "dsh" if "dsh_job" in turn else None
    limit = state.get("max_rounds")
    if phase in INTERRUPTED:
        action = (
            "verify_idle_and_extend_budget"
            if cycle.budget_spent(state)
            else "verify_idle_before_recovery"
        )
    elif phase in ("implement", "review"):
        action = "check_before_dispatch"
    elif phase.startswith("waiting_"):
        action = "check_original_job"
    else:
        action = "verify_and_decide" if phase == "judge" else "complete"
    row = dict(
        id=state["id"],
        phase=phase,
        round=len(state["rounds"]),
        updated=updated.isoformat(),
        next=action,
        last_role=last,
        remaining_rounds=limit - len(state["rounds"]) if limit else None,
    )
    if phase.startswith("waiting_"):
        row["job_state"] = job_state(state, last, now)
    return row


def compare_materials(state, root):
    if state["phase"] != "accepted":
        return dict(status="not_accepted")
    # 仅使用操作者指定的本地目录，不解析历史记录中可能失效的外部路径。
    expected = state["rounds"][-1]["snapshot"]
    target = state["targets"]["dsh"]
    physical = Path(state.get("physical_roots", {}).get("dsh", target["cwd"]))
    if "physical_roots" not in state and (root != physical or root.resolve() != physical):
        # Legacy flows persisted the physical root only in the linked job.
        try:
            ident = state["rounds"][-1]["dsh_job"]
            cycle.require(re.fullmatch("[0-9a-f]{10}", ident), "无效任务编号")
            job = read_record(cycle.handoff.normal(cycle.auto.OUT) / (ident + ".json"))
            worker = job["workers"]["dsh"]
            cycle.require(
                job["id"] == ident
                and job["ok"] is True
                and job.get("published") is True
                and set(job["workers"]) == {"dsh"}
                and all(worker[k] == target[k] for k in ("title", "session")),
                "历史归属不符",
            )
            if "job_binding" in state:
                cycle.require(
                    job["cycle"]["id"] == state["id"] and job["cycle"]["role"] == "dsh", "流程归属不符"
                )
            physical = Path(worker["root"])
        except INVALID:
            return dict(status="unavailable")
    if root not in (physical, Path(state["targets"]["dsh"]["cwd"])) or not isinstance(expected, dict):
        return dict(status="unavailable")
    if root.resolve() != physical or len(physical.drive) != 2:
        return dict(status="unavailable")
    root = physical
    if not expected:
        return dict(status="text_only")
    missing = modified = unknown = 0
    for name, digest in expected.items():
        try:
            cycle.require(re.fullmatch("[0-9a-f]{64}", digest) and ".." not in Path(name).parts, "快照无效")
            current = cycle.auto.scoped_file(root, name)[1]
        except INVALID:
            unknown += 1
            continue
        if current is None:
            missing += 1
        elif current != digest:
            modified += 1
    status = "changed" if missing or modified else "unavailable" if unknown else "current"
    return dict(status=status, total=len(expected), missing=missing, modified=modified, unknown=unknown)


def detail(uid, root):
    path = cycle.handoff.normal(cycle.BASE) / (uid + ".json")
    state, updated = load(path)
    row = summarize(state, updated, cycle.handoff.now())
    if root is not None:
        row["materials"] = compare_materials(state, root)
    row["binding"] = "linked" if "job_binding" in state else "legacy"
    row["criteria"] = len(state["criteria"])
    row["history"] = []
    reused = False
    for turn in state["rounds"]:
        decision = turn.get("codex", {})
        checks = decision.get("checks")
        issues = decision.get("unresolved")
        recovery = turn.get("recovery", {}).get("action")
        cycle.require(recovery in (None, "review", "revise"), "恢复动作异常")
        row["history"].append(
            dict(
                round=turn["round"],
                decision=decision.get("action"),
                recovery=recovery,
                reused_implementation=reused,
                open_issues=len(issues) if isinstance(issues, list) else None,
                passed=[x["criterion"] for x in checks if x["passed"]] if checks else None,
                failed=[x["criterion"] for x in checks if not x["passed"]] if checks else None,
            )
        )
        reused = recovery == "review"
    return row


def index_owners(state, jobs, sessions):
    uid = state["id"]
    for turn in state["rounds"]:
        for role in cycle.ROLES:
            ident = turn.get(role + "_job")
            if ident:
                jobs[ident].add(uid)  # 同一流程恢复复核可沿用原实现任务。
    if state["phase"].startswith("waiting_"):
        role = state["phase"].split("_")[1]
        session = state["targets"][role].get("session")
        if isinstance(session, str) and session:
            sessions[role, session].add(uid)


def overview(args):
    now = cycle.handoff.now()
    rows = []
    skipped = 0
    jobs, sessions, issues = defaultdict(set), defaultdict(set), defaultdict(set)
    for uid, state, updated in histories():
        if state is None:
            skipped += 1
            if args.diagnose and args.project is None:
                issues[uid].add("invalid_history")
                rows.append(dict(id=uid, updated=None, phase=None))
            continue
        if args.diagnose:
            # 跨项目识别冲突，返回时仅列出当前筛选范围内的流程编号。
            index_owners(state, jobs, sessions)
        if args.project is not None and state.get("project") != args.project:
            continue
        if args.phase and state["phase"] != args.phase:
            continue
        if args.unfinished and state["phase"] == "accepted":
            continue
        if args.interrupted and state["phase"] not in INTERRUPTED:
            continue
        row = summarize(state, updated, now)
        if args.expired and row.get("job_state") != "expired":
            continue
        if args.diagnose:
            status = row.get("job_state")
            if status == "unknown":
                issues[uid].add("job_unverified")
            elif status == "not_published":
                issues[uid].add(status)
        rows.append(row)
    if args.diagnose:
        for index, code in ((jobs, "duplicate_job"), (sessions, "shared_wait_session")):
            for owners in index.values():
                if len(owners) > 1:
                    for uid in owners:
                        issues[uid].add(code)
        rows = [dict(row, issues=sorted(issues[row["id"]])) for row in rows if row["id"] in issues]
    rows.sort(key=lambda row: (row["updated"] or "", row["id"]), reverse=True)
    return dict(cycles=rows[args.offset : args.offset + args.limit], matched=len(rows), skipped=skipped)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse 默认会回显传入的私有项目名等参数。
        super().error("无效的查询参数，请参阅 --help")


def main(argv=None):
    parser = Parser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--limit", type=int, default=10, help="最多列出多少条记录（默认 10，最多 100）")
    parser.add_argument("--offset", type=int, default=0, help="跳过前几条匹配记录")
    parser.add_argument("--project", help="精确匹配原项目名，区分大小写")
    parser.add_argument("--phase", choices=PHASES, help="只看指定阶段")
    parser.add_argument("--unfinished", action="store_true", help="排除已验收的流程")
    parser.add_argument("--interrupted", action="store_true", help="只看阻塞或暂停的流程，恢复前须核实任务结束和轮次授权")
    parser.add_argument("--expired", action="store_true", help="只看已过执行期限、尚未记为成功的等待任务，不表示任务已结束")
    parser.add_argument("--detail", metavar="ID", help="按完整流程编号查询历轮验收、返工和恢复摘要")
    parser.add_argument(
        "--materials", type=Path, metavar="DIR", help="配合 --detail 指定原实现工作区绝对路径，核对已验收文件"
    )
    parser.add_argument("--diagnose", action="store_true", help="排查历史损坏、任务归属和并发等待异常，可按项目筛选")
    args = parser.parse_args(argv)
    if args.diagnose and (
        args.detail or args.phase or args.interrupted or args.unfinished or args.expired
    ):
        parser.error("diagnose")
    if args.materials is not None and (
        not args.detail
        or not args.materials.is_absolute()
        or args.materials.drive.startswith("\\")
        or args.materials == args.materials.parent
        or ".." in args.materials.parts
    ):
        parser.error("materials")
    if args.detail is not None and (
        not re.fullmatch("[0-9a-f]{16}", args.detail)
        or args.phase
        or args.project is not None
        or args.interrupted
        or args.unfinished
        or args.expired
        or args.limit != 10
        or args.offset
    ):
        parser.error("detail")
    if args.expired and (args.interrupted or (args.phase and not args.phase.startswith("waiting_"))):
        parser.error("expired")
    if args.interrupted and args.phase and args.phase not in INTERRUPTED:
        parser.error("interrupted")
    if args.offset < 0 or (args.project is not None and not args.project.strip()):
        parser.error("filters")
    if args.phase == "accepted" and args.unfinished:
        parser.error("unfinished")
    if not 1 <= args.limit <= 100:
        parser.error("limit")
    try:
        result = detail(args.detail, args.materials) if args.detail else overview(args)
    except INVALID:
        print(json.dumps({"error": "history_unavailable"}))
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
