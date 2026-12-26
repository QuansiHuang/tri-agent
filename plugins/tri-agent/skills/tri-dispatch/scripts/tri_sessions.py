"""Local session metadata and project bindings. Never read transcript files."""
import datetime as dt
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import sqlite3
import sys
from contextlib import contextmanager, closing
from urllib.parse import urlsplit
from urllib.request import url2pathname

HOME = Path.home()
STATE = Path(os.environ["LOCALAPPDATA"]) / "tri-agent/v2"
UID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"


def valid_id(key, value):
    return isinstance(value, str) and bool(re.fullmatch(("session-" if key == "dsh" else "") + UID, value))


def local_date(text):
    if isinstance(text, (float, int)):
        value = dt.datetime.fromtimestamp(text / 1000, dt.timezone.utc)
    else:
        value = dt.datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", text.replace("Z", "+00:00")))
    return value.astimezone().isoformat(timespec="seconds")


def agy_index(sid=None, desktop=True):
    origin = "antigravity"
    db = HOME / ".gemini" / origin / "conversation_summaries.db"
    if not db.is_file():
        return
    sql = """SELECT conversation_id, title, last_modified_time, workspace_uris, status, not_fully_idle
             FROM conversation_summaries WHERE COALESCE(parent_conversation_id,'')=''"""
    args = ()
    if sid:
        sql += " AND conversation_id=?"
        args = (sid,)
    try:
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True, timeout=3)) as conn:
            for uid, title, date, uris, status, busy in conn.execute(sql, args):
                if not valid_id("agy", uid):
                    continue
                try:
                    links = [urlsplit(u) for u in json.loads(uris or "[]")]
                    roots = [str(Path(url2pathname(re.sub(r"^/([a-zA-Z])%3[aA]",r"/\1:",u.path)))) for u in links if u.scheme=="file" and not u.netloc]
                    stamp = local_date(date)
                except (ValueError, TypeError, AttributeError):
                    continue
                why = ""
                if busy or status not in ("CASCADE_RUN_STATUS_IDLE", "IDLE"):
                    why = "会话尚未空闲"
                elif len(roots) != 1 or len(links) != 1:
                    why = "需要唯一的本地工作目录"
                yield dict(session=uid, title=title or "", cwd=roots[0] if len(roots)==1 else "",
                           updated=stamp, source="app", blocked=why,
                           desktop_busy=bool(desktop and (busy or status not in ("CASCADE_RUN_STATUS_IDLE", "IDLE"))))
    except sqlite3.Error as exc:
        raise ValueError(f"Antigravity 本地索引不可用 {exc}") from None


def dsh_index(sid=None):
    home = Path(os.environ.get("DSH_HOME") or HOME / ".dsh")
    if not home.is_absolute():
        raise ValueError("DSH_HOME 必须使用绝对路径")
    index = home / "storages/session_projcache/sessions"
    # Ignore stale cache entries and never decompress the session logs.
    paths = (home / "sessions").glob("*/" + (sid or "session-*"))
    for path in paths:
        uid = path.name
        if not valid_id("dsh", uid) or not path.is_dir():
            continue
        try:
            data = json.loads((index / (uid+".json")).read_bytes())["record"]
            rows, ident = data["rows"], data["identity"]
            if any(ident.get(k,uid)!=uid for k in ("sessionId","session_id")):
                continue
            def value(k):
                return rows.get(k, {}).get("val")
            if value("subagent"):
                continue
            info = value("sessionListMetadata") or {}
            if info.get("blank"):
                continue
            cwd = ident.get("cwd") or ""
            date = local_date(info.get("lastPromptAt") or ident["createdAt"])
            title = value("title")
            why = ""
            if not isinstance(cwd, str) or not Path(cwd).is_absolute():
                cwd, why = "", "没有已记录的本地目录"
            elif value("workingDirectory") and value("workingDirectory") != cwd:
                why = "当前目录与会话原始目录不一致"
            elif (value("turnBoundary") or {}).get("openTurnStartSeq") is not None:
                why = "会话尚未空闲"
            yield dict(session=uid, title=title if isinstance(title, str) else "",
                       cwd=cwd, updated=date, source="dsh", blocked=why)
        except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
            print(f"索引不完整，跳过 {uid}", file=sys.stderr)


def history(args):
    if args.history == "agy":
        rows = list(agy_index(desktop=True))
    else:
        rows = list(dsh_index())
    def match(row):
        return ((not args.title or args.title.casefold() in row["title"].casefold()) and
                (not args.cwd or (row["cwd"] and Path(row["cwd"]) == args.cwd)) and
                (not args.id or row["session"].startswith(args.id)))
    rows = sorted((r for r in rows if match(r)),key=lambda r:r["updated"],reverse=True)
    return {"total":len(rows), "matches":rows[:args.limit]}


def project_file(name):
    if not isinstance(name, str) or not name.strip() or len(name)>160 or name.strip()!=name:
        raise ValueError("请提供非空且不含首尾空白的项目名")
    return STATE / "projects" / (hashlib.sha256(name.encode()).hexdigest()+".json")


@contextmanager
def hold(tag):
    folder = STATE / "locks"
    folder.mkdir(parents=True,exist_ok=True)
    with (folder / hashlib.sha256(tag.encode()).hexdigest()).open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            raise ValueError("另一个 Tri-Agent 任务正在使用该项目或会话") from None
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
