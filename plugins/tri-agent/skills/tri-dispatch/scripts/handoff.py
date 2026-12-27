"""One-shot file handoff between desktop conversations. No UI or agent processes."""
from pathlib import Path
import argparse
import ctypes
from ctypes import wintypes
from contextlib import ExitStack
import datetime as dt
import json
import msvcrt
import os
import re
import secrets
import sys
import time
import stat

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import desktop
import tri_sessions as sessions

STORE = desktop.HOME / "handoffs"


def now():
    return dt.datetime.now().astimezone()


def normal(path):
    if path.is_symlink() or path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("拒绝链接或重定向文件")
    return path


def rollback_created(path, created):
    # 只移除本次新建且未被替换的文件和空目录。
    try:
        if not os.path.samestat(normal(path).lstat(), created):
            return
        if stat.S_ISDIR(created.st_mode):
            path.rmdir()
        else:
            path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        if getattr(exc, "winerror", None) != 145:  # 目录已有其他内容
            raise


def submit(args, prepared=None, locked=None):
    tasks = desktop.read(args.plan) if prepared is None else prepared
    if not isinstance(tasks, dict) or not tasks or not set(tasks) <= {"agy", "dsh"}:
        raise ValueError("需要 agy 或 dsh")
    if locked is not None and (not isinstance(locked, dict) or set(locked) != set(tasks)):
        raise ValueError("锁定目标与任务不匹配")
    if type(args.ttl) is not int or not 30 <= args.ttl <= 900:
        raise ValueError("仅支持 30 至 900 秒的限时任务")
    uid = secrets.token_hex(5)
    created = now()
    state = {
        "id": uid,
        "created": created.isoformat(timespec="seconds"),
        "expires": (created + dt.timedelta(seconds=args.ttl)).isoformat(timespec="seconds"),
        "workers": {},
    }
    targets = {}
    for k, j in tasks.items():
        if not isinstance(j, dict) or set(j) - {"session", "title", "task", "cwd"}:
            raise ValueError("无效的任务字段")
        row = locked[k] if locked is not None else desktop.resolve(k, j)
        if (
            not isinstance(row, dict)
            or row.get("key", k) != k
            or any(
                not isinstance(row.get(n), str) or not row[n].strip()
                for n in ("title", "session", "cwd")
            )
            or any(n in j and j[n] != row[n] for n in ("title", "session"))
            or not Path(row["cwd"]).is_absolute()
            or "cwd" in j
            and (not isinstance(j["cwd"], str) or Path(j["cwd"]) != Path(row["cwd"]))
        ):
            raise ValueError("任务与锁定的桌面会话不匹配")
        if not isinstance(j.get("task"), str) or not j["task"].strip():
            raise ValueError("需要非空的任务")
        root = Path(row["cwd"]).resolve()
        if not root.is_dir() or root == root.parent:
            raise ValueError("工作目录不可用")
        targets[k] = root
        state["workers"][k] = dict(
            title=row["title"],
            session=row["session"],
            root=str(root),
            token=secrets.token_hex(6),
            status="waiting",
        )
    with ExitStack() as cleanup:
        for k, root in targets.items():
            folder = root / ".tri-agent"
            try:
                folder.mkdir()
            except FileExistsError:
                normal(folder)
            else:
                cleanup.callback(rollback_created, folder, normal(folder).lstat())
            dest = folder / (uid + "-" + k)
            dest.mkdir()
            cleanup.callback(rollback_created, dest, normal(dest).lstat())
            item = state["workers"][k]
            item["folder"] = str(dest)
            instr = (
                f"仅本次测试有效。截止时间 {state['expires']}。过期后不要执行。"
                "只用桌面应用内置文件工具读本任务并在同目录新建 reply.txt，禁止调用终端、打开窗口、操作鼠标键盘、访问剪贴板或其他文件、联网、再次委派、设置提醒或常驻轮询。"
                "如果无法通过内置工具完成，只在当前对话报告原因。不要覆盖已有回复。\n"
                f"任务：{tasks[k]['task']}\n"
                f"reply.txt 首行原样写 {item['token']}，第二行只写任务答案。"
                "完成后在当前对话报告任务编号和答案并停止。\n"
            )
            taskfile = dest / "task.txt"
            with taskfile.open("x", encoding="utf-8") as stream:
                cleanup.callback(rollback_created, taskfile, os.fstat(stream.fileno()))
                stream.write(instr)
            item[
                "launch"
            ] = f"仅用桌面内置文件工具读 {dest / 'task.txt'}，按要求完成一次测试，只新建同目录的 reply.txt。不要用终端或操作桌面，完成即停止。"
        # 自动派发只由调用方在 v3 队列发布，不能再生成可手工派发的记录。
        if prepared is None or locked is None:
            with sessions.hold("handoff/" + uid):
                record = STORE / (uid + ".json")
                if os.path.lexists(record):
                    raise FileExistsError("交接编号已存在")
                desktop.write(record, state)
        cleanup.pop_all()
    return state


REPLY_LIMIT = 8192
# Use the wide Windows entry point even with a non-UTF-8 system code page.
_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_open_reader = _kernel.CreateFileW
_open_reader.restype = wintypes.HANDLE
_open_reader.argtypes = (
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
)
_close = _kernel.CloseHandle
_close.argtypes = (wintypes.HANDLE,)
_close.restype = wintypes.BOOL
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
GENERIC_READ = 0x80000000
OPEN_EXISTING = 3
FILE_SHARE_READ = 1
SETTLE_NS = 50_000_000
REFUSAL_PREFIX_NS = 500_000_000


def _check_reply_folder(folder):
    # 提交时保存的是规范路径。工作区本身或上层被换成联接后，末两级仍可能正常。
    normal(folder.parent)
    normal(folder)
    if folder.resolve(strict=True) != folder:
        raise ValueError("回传工作区的实际路径发生变化")


def _reply_version(st):
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > REPLY_LIMIT:
        raise ValueError("回复须为不超过 8 KiB 的普通文本文件")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _read_snapshot(path, version):
    # 只有打开的句柄和最终路径仍指向同一版本，才接收这份一次性答复。
    with path.open("rb") as stream:
        if _reply_version(os.fstat(stream.fileno())) != version:
            return None
        raw = stream.read(REPLY_LIMIT + 1)
        if len(raw) != version[2] or _reply_version(os.fstat(stream.fileno())) != version:
            return None
    if _reply_version(normal(path).stat()) != version:
        return None
    return raw


def _settled(path, version, answer, cutoff, raw):
    # 分段写入可能在两次打开之间留下合法短答。拒绝语的前缀留到下次轮询，
    # 其余新答复只等很短的时间，通常仍可在首次检查中接收。
    age = max(0, time.time_ns() - version[3])
    prefix = re.sub(r"^[\s*#]+", "", answer).casefold()
    settle = SETTLE_NS
    if age < REFUSAL_PREFIX_NS and any(
        word.startswith(prefix) and word != prefix for word in ("blocked", "无法完成", "任务失败", "权限不足")
    ):
        if now() + dt.timedelta(seconds=1) < cutoff:
            return False
        # 即将结束轮询时在本次检查内等满窗口，保留按时写入的单字母答复。
        settle = REFUSAL_PREFIX_NS
    if age < settle:
        time.sleep((settle - age) / 1_000_000_000)
    # 复验期间只允许其他读者。已有写句柄时 Windows 抛出共享冲突，稍后重试。
    handle = _open_reader(str(path), GENERIC_READ, FILE_SHARE_READ, None, OPEN_EXISTING, 0, None)
    if handle == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        _close(handle)
        raise
    try:
        # 文件号、长度和修改时间可能完全相同。用排除写入的句柄逐字节复验。
        _check_reply_folder(path.parent)
        return (
            _reply_version(os.fstat(fd)) == version
            and os.read(fd, REPLY_LIMIT + 1) == raw
            and _reply_version(normal(path).stat()) == version
        )
    finally:
        os.close(fd)  # open_osfhandle 成功后描述符接管句柄。


def _epoch_ns(stamp):
    # 浮点秒会将 Windows 文件时间的下一个 100 ns 刻度舍入到截止时刻。
    if stamp.tzinfo is None:
        raise ValueError("交接时间须包含时区")
    elapsed = stamp - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
    return (elapsed // dt.timedelta(microseconds=1)) * 1000


_FROZEN = ("received", "blocked", "missing_output", "changed_after_receipt")


def _report_time(value):
    if not isinstance(value, str):
        raise ValueError("交接记录缺少时间")
    return dt.datetime.fromisoformat(value)


def check(report):
    if (
        not isinstance(report, dict)
        or not isinstance(report.get("id"), str)
        or not re.fullmatch("[0-9a-f]{10}", report["id"])
        or not isinstance(report.get("workers"), dict)
        or not report["workers"]
        or not set(report["workers"]) <= {"agy", "dsh"}
    ):
        raise ValueError("交接记录的编号或接收方无效")
    created_ns = _epoch_ns(_report_time(report.get("created")))
    cutoff = _report_time(report.get("expires"))
    cutoff_ns = _epoch_ns(cutoff)
    if not 30_000_000_000 <= cutoff_ns - created_ns <= 900_000_000_000:
        raise ValueError("交接时间范围无效")
    # 先校验整份记录。第二方的记录损坏时，第一方也不应提前冻结。
    for k, r in report["workers"].items():
        if (
            not isinstance(r, dict)
            or r.get("status") not in _FROZEN + ("waiting", "invalid", "late", "expired")
            or any(
                not isinstance(r.get(n), str) or not r[n].strip()
                for n in ("session", "title", "token", "root", "folder")
            )
            or not re.fullmatch("[0-9a-f]{12}", r["token"])
        ):
            raise ValueError("交接记录的接收方信息无效")
        root = Path(r["root"])
        if (
            not root.is_absolute()
            or root == root.parent
            or ".." in root.parts
            or Path(r["folder"]) != root / ".tri-agent" / (report["id"] + "-" + k)
        ):
            raise ValueError("回传目录不匹配")
        if r["status"] in _FROZEN:
            if not isinstance(r.get("answer"), str) or not r["answer"].strip():
                raise ValueError("交接记录缺少已接收的答复")
            if not created_ns <= _epoch_ns(_report_time(r.get("changed"))) <= cutoff_ns:
                raise ValueError("记录中的回复时间超出交接期限")
    for r in report["workers"].values():
        # 自动调度会给已接收的答复追加验收结论，不能再用磁盘内容覆盖。
        if r["status"] in _FROZEN:
            continue
        folder = Path(r["folder"])
        _check_reply_folder(folder)
        path = folder / "reply.txt"
        r["status"] = "waiting"
        try:
            normal(path)
            st = path.stat()
            version = _reply_version(st)
            if st.st_mtime_ns < created_ns:
                r["status"] = "expired" if now() >= cutoff else "invalid"
                continue
            if st.st_mtime_ns > cutoff_ns:
                r["status"] = "late"
                continue
            raw = _read_snapshot(path, version)
            text = raw.decode("utf-8-sig") if raw is not None else ""
            # splitlines 还把垂直制表符等视为换行，不能让它们充当标记和答案的分隔符。
            parts = text.splitlines()
            if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]", text) or (
                len(parts) >= 2 and re.match(r"^[\s*#]*[\u200b\ufeff]", parts[1])
            ):
                r["status"] = "invalid"
            elif len(parts) >= 2 and parts[0] == r["token"] and parts[1].strip():
                answer = "\n".join(parts[1:]).strip()
                if _settled(path, version, answer, cutoff, raw):
                    changed = (
                        dt.datetime.fromtimestamp(st.st_mtime)
                        .astimezone()
                        .isoformat(timespec="seconds")
                    )
                    r.update(status="received", answer=answer, changed=changed)
                    continue
            elif parts and (len(parts) > 1 or not r["token"].startswith(parts[0])):
                r["status"] = "invalid"
        except (FileNotFoundError, PermissionError):
            # 写入方可能仍占用文件或正在替换临时文件。
            pass
        except UnicodeDecodeError as exc:
            if exc.reason != "unexpected end of data":
                r["status"] = "invalid"
        if now() >= cutoff:
            r["status"] = "expired"
    return all(v["status"] == "received" for v in report["workers"].values())


def main():
    ap = argparse.ArgumentParser(allow_abbrev=False, description="限时桌面文件接单，不操控窗口")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", type=Path)
    g.add_argument("--status")
    ap.add_argument("--ttl", type=int, default=300)
    ap.add_argument("--wait", type=int, default=0)
    args = ap.parse_args()
    if not 30 <= args.ttl <= 900 or not 0 <= args.wait <= 900:
        ap.error("仅支持 30 至 900 秒的限时任务")
    if args.plan:
        ident = submit(args)["id"]
    else:
        ident = args.status
        if not re.fullmatch("[0-9a-f]{10}", ident):
            ap.error("任务编号无效")
    with sessions.hold("handoff/" + ident):
        result = desktop.read(STORE / (ident + ".json"))
        if result["id"] != ident:
            ap.error("任务编号不匹配")
        end = time.monotonic() + args.wait
        while True:
            result["complete"] = check(result)
            desktop.write(STORE / (result["id"] + ".json"), result)
            if (
                result["complete"]
                or time.monotonic() >= end
                or now() >= dt.datetime.fromisoformat(result["expires"])
            ):
                break
            time.sleep(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError) as e:
        sys.exit(str(e))
