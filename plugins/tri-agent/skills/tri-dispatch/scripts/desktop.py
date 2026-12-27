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
    normalized = title.strip().casefold()

    def reject_conflict(other_id, other_title):
        # Dropping an unreadable row from history cannot prove a target is unique.
        if other_id == uid or (
            isinstance(other_title, str) and other_title.strip().casefold() == normalized
        ):
            raise ValueError(f"{key} 索引不完整，无法确认标题或 ID 唯一")

    index = sessions.agy_index if key == "agy" else sessions.dsh_index
    rows = index(on_invalid=reject_conflict)
    matches = []
    id_count = 0
    for candidate in rows:
        if candidate["session"] == uid:
            id_count += 1
        if candidate["title"].strip().casefold() == normalized:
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
    if not sessions.local_workspace(row["cwd"]) or not root.is_dir():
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
            or not sessions.local_workspace(ref["cwd"])
        ):
            raise ValueError(f"{key} 桌面绑定须且仅可包含有效的会话 ID、标题与绝对目录")
        ref["title"].encode("utf-8")
    return workers


def _read_binding(path):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("项目绑定包含重复字段")
        return obj

    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    except RecursionError:
        raise ValueError("项目绑定嵌套过深") from None


def bindings_for_queue(project):
    path = HOME / "projects" / sessions.project_file(project).name
    return _binding_workers(_read_binding(path), project)


def unbind(project, key, uid):
    if key not in ("agy", "dsh") or not sessions.valid_id(key, uid):
        raise ValueError("解绑需指定应用与原完整会话 ID")
    path = HOME / "projects" / sessions.project_file(project).name
    with ExitStack() as stack:
        for tag in ("desktop-queue", "desktop-project/" + project, key + "/" + uid):
            stack.enter_context(sessions.hold(tag))
        if not path.is_file() or path.is_symlink():
            raise ValueError("缺少有效的项目绑定文件")
        value = _read_binding(path)
        saved = _binding_workers(value, project)
        if set(value) != {"project", "workers"}:
            raise ValueError("项目绑定含未知字段，不能安全解绑")
        if key not in saved or saved[key]["session"] != uid:
            raise ValueError("项目绑定不存在或会话 ID 已变化")
        del saved[key]
        if saved:
            write(path, value)
        else:
            path.unlink()
    return {"project": project, "unbound": key, "remaining": sorted(saved), "published": False}


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"不能重复指定 {option_string}")
        setattr(namespace, self.dest, values)


def check_project(project):
    """Validate one snapshot of the saved targets without queue or receiver access."""
    try:
        saved = bindings_for_queue(project)
    except (OSError, ValueError, RecursionError) as exc:
        raise ValueError("项目绑定不存在或损坏") from exc
    workers = {}
    for key, ref in saved.items():
        try:
            resolve(key, ref)
        except ValueError as exc:
            workers[key] = {"ok": False, "error": str(exc)}
        except (OSError, RuntimeError):
            workers[key] = {"ok": False, "error": "无法访问本地索引或工作目录"}
        else:
            workers[key] = {"ok": True}
    return {
        "mode": "metadata_only",
        "published": False,
        "project": project,
        "ok": all(w["ok"] for w in workers.values()),
        "workers": workers,
    }


def main(stack):
    ap = argparse.ArgumentParser(allow_abbrev=False, description="桌面会话元数据与绑定管理，不操作窗口")
    modes = ap.add_mutually_exclusive_group(required=True)
    modes.add_argument("--history", choices=["agy", "dsh"])
    modes.add_argument("--select", type=Path, help="只保存绑定，不投递消息")
    modes.add_argument("--projects", action="store_true", help="列举绑定，加 --check --project 名称 核验已存目标")
    modes.add_argument(
        "--unbind",
        choices=["agy", "dsh"],
        action=_Once,
        help="需 --project 名称 和 --id 原完整会话ID，仅移除指定绑定，不删除会话",
    )
    modes.add_argument("--plan", type=Path, help="仅支持与 --check 一起进行元数据预检")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--project", action=_Once)
    ap.add_argument("--title")
    ap.add_argument("--cwd", type=Path)
    ap.add_argument("--id", action=_Once)
    ap.add_argument("--limit", type=int, help="最多显示的历史会话数，默认 12")
    args = ap.parse_args()
    if args.unbind:
        if (
            not args.project
            or not sessions.valid_id(args.unbind, args.id)
            or args.check
            or any(v is not None for v in (args.title, args.cwd, args.limit))
        ):
            ap.error("--unbind 仅配合 --project 与 --id 原完整会话 ID 使用")
        print(json.dumps(unbind(args.project, args.unbind, args.id), ensure_ascii=False, indent=2))
        return
    if args.projects and args.check:
        if not args.project:
            ap.error("核验绑定需要 --project 指定一个项目")
    elif bool(args.plan) != args.check or (args.select and not args.project):
        ap.error("此命令不发送消息；--plan 只允许配合 --check，--select 需要 --project")
    if args.history:
        if args.limit is None:
            args.limit = 12
        if args.limit < 1 or args.project is not None:
            ap.error("--history 需要正数 --limit 且不能指定 --project")
        if args.cwd is not None and not sessions.local_workspace(str(args.cwd)):
            ap.error("--cwd 需要本地工作目录的绝对路径")
        if any(v is not None and not v.strip() for v in (args.title, args.id)):
            ap.error("--title 和 --id 不能留空")
        print(json.dumps(sessions.history(args), ensure_ascii=False, indent=2))
        return
    if any(v is not None for v in (args.title, args.cwd, args.id, args.limit)):
        ap.error("过滤条件需与 --history 同用")
    catalog = HOME / "projects"
    binding = catalog / sessions.project_file(args.project).name if args.project is not None else None
    if args.projects and args.check:
        print(json.dumps(check_project(args.project), ensure_ascii=False, indent=2))
        return
    if args.projects:
        projects = []
        paths = sorted(catalog.glob("*.json")) if binding is None else [binding]
        for path in paths:
            if not path.exists():
                continue
            try:
                value = _read_binding(path)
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
    if args.select:
        stack.enter_context(sessions.hold("desktop-queue"))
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
        if args.check and binding:
            if key not in saved:
                raise ValueError(f"{key} 缺少有效的项目绑定")
            ref = saved[key]
            if any(k in spec and spec[k] != ref[k] for k in ("session", "title")):
                raise ValueError(f"{key} 目标与项目绑定不一致")
        else:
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
