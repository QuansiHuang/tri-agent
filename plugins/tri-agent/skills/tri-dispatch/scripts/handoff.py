"""One-shot file handoff between desktop conversations. No UI or agent processes."""
from pathlib import Path
import argparse
from contextlib import ExitStack
import datetime as dt
import json
import os
import re
import secrets
import sys
import time
import stat

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import desktop
import tri_sessions as sessions

STORE=desktop.HOME/"handoffs"


def now():
    return dt.datetime.now().astimezone()


def normal(path):
    if path.is_symlink() or path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("拒绝链接或重定向文件")
    return path


def submit(args,prepared=None,locked=None):
    tasks=desktop.read(args.plan) if prepared is None else prepared
    if not isinstance(tasks,dict) or not tasks or not set(tasks)<={"agy","dsh"}:
        raise ValueError("需要 agy 或 dsh")
    uid=secrets.token_hex(5)
    state={"id":uid,"created":now().isoformat(timespec="seconds"),
           "expires":(now()+dt.timedelta(seconds=args.ttl)).isoformat(timespec="seconds"),"workers":{}}
    targets={}
    for k,j in tasks.items():
        if not isinstance(j,dict) or set(j)-{"session","title","task","cwd"}:
            raise ValueError("无效的任务字段")
        row=locked[k] if locked is not None else desktop.resolve(k,j)
        if not isinstance(j.get("task"),str) or not j["task"].strip():
            raise ValueError("需要非空的任务")
        root=Path(row["cwd"]).resolve()
        if not root.is_dir() or root==root.parent:
            raise ValueError("工作目录不可用")
        targets[k]=root
        state["workers"][k]=dict(title=row["title"],session=row["session"],root=str(root),
            token=secrets.token_hex(6),status="waiting")
    for k,root in targets.items():
        folder=root/".tri-agent"
        folder.mkdir(exist_ok=True)
        normal(folder)
        dest=folder/(uid+"-"+k)
        dest.mkdir()
        item=state["workers"][k]
        item["folder"]=str(dest)
        instr=(f"仅本次测试有效。截止时间 {state['expires']}。过期后不要执行。"
               "只用桌面应用内置文件工具读本任务并在同目录新建 reply.txt，禁止调用终端、打开窗口、操作鼠标键盘、访问剪贴板或其他文件、联网、再次委派、设置提醒或常驻轮询。"
               "如果无法通过内置工具完成，只在当前对话报告原因。不要覆盖已有回复。\n"
               f"任务：{tasks[k]['task']}\n"
               f"reply.txt 首行原样写 {item['token']}，第二行只写任务答案。"
               "完成后在当前对话报告任务编号和答案并停止。\n")
        (dest/"task.txt").write_text(instr,encoding="utf-8")
        item["launch"]=f"仅用桌面内置文件工具读 {dest / 'task.txt'}，按要求完成一次测试，只新建同目录的 reply.txt。不要用终端或操作桌面，完成即停止。"
    desktop.write(STORE/(uid+".json"),state)
    return state


def check(report):
    for k,r in report["workers"].items():
        if r["status"]=="received":
            continue
        folder=Path(r["folder"])
        if folder!=Path(r["root"])/".tri-agent"/(report["id"]+"-"+k):
            raise ValueError("回传目录不匹配")
        normal(folder.parent)
        normal(folder)
        path=folder/"reply.txt"
        cutoff=dt.datetime.fromisoformat(report["expires"])
        if path.exists():
            normal(path)
            st=path.stat()
            if not path.is_file() or st.st_nlink!=1 or st.st_size>8192:
                raise ValueError("回复须为小于 8 KiB 的普通文本文件")
            if st.st_mtime>cutoff.timestamp():
                r["status"]="late"
                continue
            try:
                parts=path.read_text(encoding="utf-8-sig").strip().splitlines()
            except (UnicodeDecodeError,PermissionError):
                parts=[]
            if len(parts)>=2 and parts[0].strip()==r["token"] and parts[1].strip():
                r.update(status="received",answer="\n".join(parts[1:]).strip(),changed=dt.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds"))
                continue
            r["status"]="invalid"
        if now()>=cutoff:
            r["status"]="expired"
    return all(v["status"]=="received" for v in report["workers"].values())


def main():
    ap=argparse.ArgumentParser(allow_abbrev=False,description="限时桌面文件接单，不操控窗口")
    g=ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan",type=Path)
    g.add_argument("--status")
    ap.add_argument("--ttl",type=int,default=300)
    ap.add_argument("--wait",type=int,default=0)
    args=ap.parse_args()
    if not 30<=args.ttl<=900 or not 0<=args.wait<=900:
        ap.error("仅支持 30 至 900 秒的限时任务")
    if args.plan:
        result=submit(args)
    else:
        if not re.fullmatch("[0-9a-f]{10}",args.status):
            ap.error("任务编号无效")
        result=desktop.read(STORE/(args.status+".json"))
        if result["id"]!=args.status:
            ap.error("任务编号不匹配")
    with sessions.hold("handoff/"+result["id"]):
        end=time.monotonic()+args.wait
        while True:
            result["complete"]=check(result)
            desktop.write(STORE/(result["id"]+".json"),result)
            if result["complete"] or time.monotonic()>=end or now()>=dt.datetime.fromisoformat(result["expires"]):
                break
            time.sleep(1)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    try:
        main()
    except (ValueError,KeyError,OSError) as e:
        sys.exit(str(e))
