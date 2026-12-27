"""Tri-Agent desktop metadata only. No foreground or UI automation fallback."""
from contextlib import ExitStack
from pathlib import Path
import argparse
import json
import os
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import tri_sessions as sessions

HOME = sessions.STATE.parent / "desktop"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
    )
    tmp = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def resolve(key, spec, collecting=False):
    if (
        key == "dsh"
        and os.environ.get("DSH_HOME")
        and Path(os.environ["DSH_HOME"]).resolve() != (Path.home() / ".dsh").resolve()
    ):
        raise ValueError("桌面模式只支持与本机桌面应用相同的 DSH_HOME")
    uid = spec.get("session")
    title = spec.get("title")
    if not sessions.valid_id(key, uid) or not isinstance(title, str) or not title.strip():
        raise ValueError(f"{key} 必须指定完整会话 ID 与准确标题")
    rows = sessions.agy_index(desktop=True) if key == "agy" else sessions.dsh_index()
    matches = []
    id_count = 0
    for candidate in rows:
        if candidate["session"] == uid:
            id_count += 1
        if candidate["title"].strip().casefold() == title.strip().casefold():
            matches.append(candidate)
    cwd = spec.get("cwd")
    if (
        len(matches) > 1
        and isinstance(cwd, str)
        and Path(cwd).is_absolute()
        and all(Path(r["cwd"]).is_absolute() for r in matches)
    ):
        matches = [r for r in matches if Path(r["cwd"]) == Path(cwd)]
    if (
        id_count != 1
        or len(matches) != 1
        or matches[0]["session"] != uid
        or matches[0]["title"] != title
    ):
        raise ValueError(f"{key} 桌面标题、ID 不唯一或已变化，请重新匹配截图")
    row = matches[0]
    if (
        key == "dsh"
        and row["blocked"] not in ("", "会话使用了不兼容的预设")
        and not (collecting and row["blocked"] == "会话尚未空闲")
    ):
        raise ValueError(row["blocked"])
    if key == "agy":
        if row["blocked"] and row["blocked"] != "会话尚未空闲":
            raise ValueError(row["blocked"])
        if row.get("desktop_busy") and not collecting:
            raise ValueError("Antigravity 会话忙碌")
    root = Path(row["cwd"])
    if not root.is_absolute() or not root.is_dir() or root == root.parent:
        raise ValueError(f"{key} 工作目录不可用")
    if "cwd" in spec and (not isinstance(spec["cwd"], str) or Path(spec["cwd"]) != root):
        raise ValueError(f"{key} 工作目录不匹配")
    return dict(key=key, session=uid, title=title, cwd=str(root))


def _binding_workers(value, project):
    if not isinstance(value, dict) or value.get("project") != project:
        raise ValueError("桌面绑定名称不匹配")
    workers = value.get("workers")
    if not isinstance(workers, dict) or not workers or not set(workers) <= {"agy", "dsh"}:
        raise ValueError("桌面绑定缺少有效会话")
    for key, ref in workers.items():
        if (
            not isinstance(ref, dict)
            or set(ref) != {"session", "title", "cwd"}
            or not sessions.valid_id(key, ref["session"])
            or not isinstance(ref["title"], str)
            or not ref["title"].strip()
            or not isinstance(ref["cwd"], str)
            or not Path(ref["cwd"]).is_absolute()
        ):
            raise ValueError(f"{key} 桌面绑定须且仅可包含有效的会话 ID、标题与绝对目录")
    return workers


def bindings_for_queue(project):
    path = HOME / "projects" / sessions.project_file(project).name
    return _binding_workers(read(path), project)


def main(stack):
    ap = argparse.ArgumentParser(allow_abbrev=False, description="桌面会话元数据与绑定管理，不操作窗口")
    modes = ap.add_mutually_exclusive_group(required=True)
    modes.add_argument("--history", choices=["agy", "dsh"])
    modes.add_argument("--select", type=Path, help="只保存绑定，不投递消息")
    modes.add_argument("--projects", action="store_true")
    modes.add_argument("--plan", type=Path, help="仅支持与 --check 一起进行元数据预检")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--project")
    ap.add_argument("--title")
    ap.add_argument("--cwd", type=Path)
    ap.add_argument("--id")
    ap.add_argument("--limit", type=int, default=12)
    args = ap.parse_args()
    if bool(args.plan) != args.check or (args.select and not args.project):
        ap.error("此命令不发送消息；--plan 只允许配合 --check，--select 需要 --project")
    if args.history:
        if args.limit < 1 or args.project:
            ap.error("请检查查询参数")
        print(json.dumps(sessions.history(args), ensure_ascii=False, indent=2))
        return
    if args.title or args.cwd or args.id:
        ap.error("过滤条件需与 --history 同用")
    catalog = HOME / "projects"
    binding = catalog / sessions.project_file(args.project).name if args.project is not None else None
    if args.projects:
        projects = []
        paths = sorted(catalog.glob("*.json")) if binding is None else [binding]
        for path in paths:
            if not path.exists():
                continue
            try:
                value = read(path)
                project = value.get("project") if isinstance(value, dict) else None
                if path.name != sessions.project_file(project).name:
                    raise ValueError("文件名与项目名不符")
                workers = _binding_workers(value, project)
                projects.append({"project": project, "workers": workers})
            except (OSError, ValueError, RecursionError) as exc:
                if binding is not None:
                    raise ValueError(f"无法读取项目绑定 {path.name}") from exc
                print(f"已跳过无效的项目绑定 {path.name}", file=sys.stderr)
        print(json.dumps(projects, ensure_ascii=False, indent=2))
        return
    if binding:
        stack.enter_context(sessions.hold("desktop-project/" + args.project))
    saved = bindings_for_queue(args.project) if binding and binding.exists() else {}
    plan = read(args.select or args.plan)
    if not isinstance(plan, dict) or not plan or not set(plan) <= {"agy", "dsh"}:
        raise ValueError("请选择 agy 或 dsh")
    selected = {}
    for key, spec in plan.items():
        allowed = {"session", "title", "cwd"}
        if args.check:
            allowed.update(("task", "inputs", "outputs"))
        if not isinstance(spec, dict) or set(spec) - allowed:
            raise ValueError("计划包含无效字段")
        ref = spec if ("session" in spec or "title" in spec) else saved.get(key, {})
        if "cwd" in spec and (
            not isinstance(spec["cwd"], str)
            or not isinstance(ref.get("cwd"), str)
            or Path(ref["cwd"]) != Path(spec["cwd"])
        ):
            raise ValueError("与绑定目录不符")
        row = resolve(key, ref)
        stack.enter_context(sessions.hold(key + "/" + row["session"]))
        selected[key] = {a: row[a] for a in ("title", "session", "cwd")}
    if args.select:
        output = {"project": args.project, "workers": {**saved, **selected}}
        write(binding, output)
    else:
        output = {"mode": "metadata_only", "published": False, "targets": selected}
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        with ExitStack() as leases:
            main(leases)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(str(exc))
