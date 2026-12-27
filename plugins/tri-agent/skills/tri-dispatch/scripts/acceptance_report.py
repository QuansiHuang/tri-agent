"""Export a verified, privacy-minimized Markdown report, without any model calls."""
import argparse
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cycle
import autodispatch as auto


class ReportError(ValueError):
    pass


def quote(text):
    # Treat even the operator's evidence as literal text, never inline Markdown.
    text = " ".join(text.split())
    return "".join(
        ch if ch.isalnum() or ch == " " else f"&#{ord(ch)};"
        for ch in text
        if unicodedata.category(ch) not in ("Cf", "Cc")
    )


def render(state, details):
    turns = state["rounds"]
    verdict = turns[-1]["codex"]
    checks = verdict["checks"]
    lines = [
        "# Tri-Agent 验收报告",
        "",
        f"已完成 {len(turns)} 轮，最终通过 {len(checks)}/{len(checks)} 项验收条件。",
        "",
        f"声明交付文件 {len(state['outputs'])} 个。已核对末轮回执和当前材料摘要。",
        "此报告记录原验收决定。导出时未重新运行验收命令。",
        "",
        "## 逐轮结果",
        "",
        "| 轮次 | 通过项 | 当轮决定 |",
        "| --- | --- | --- |",
    ]
    actions = {"accept": "通过", "revise": "返工", "pause": "暂停"}
    for turn in turns:
        decision = turn.get("codex")
        if decision:
            count = sum(c["passed"] for c in decision["checks"])
            result = f"{count}/{len(checks)}"
            action = actions[decision["action"]]
        else:
            result, action = "—", "中断"
        if "recovery" in turn:
            action += "，" + ("恢复复核" if turn["recovery"]["action"] == "review" else "恢复返工")
        lines.append(f"| {turn['round']} | {result} | {action} |")
    if details:
        lines.extend(["", "## 目标与复测证据", "", "包含原始业务材料，请在分享前审阅。", "", quote(state["goal"])])
        for i, check in enumerate(checks, 1):
            lines.extend(
                ["", f"### 条件 {i}", "", quote(state["criteria"][i - 1]), "", quote(check["evidence"])]
            )
        lines.extend(["", "## 验收意见", "", quote(verdict["assessment"])])
    else:
        lines.extend(["", "已省略项目、会话标识、路径、任务原文与证据正文。"])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description="复核已验收记录，生成 Markdown 报告")
    parser.add_argument("id")
    parser.add_argument("--workspace", type=Path, required=True, help="实现方的原工作区绝对路径")
    parser.add_argument("--details", action="store_true", help="明确要求时附带目标、标准和核验依据")
    parser.add_argument("--output", type=Path, help="工作区内尚不存在的 .md 文件。默认仅输出到终端")
    args = parser.parse_args()
    if not re.fullmatch("[a-f0-9]{16}", args.id):
        raise ReportError("流程编号无效")
    base = args.workspace
    if (
        not base.is_absolute()
        or len(base.drive) != 2
        or base == base.parent
        or not base.is_dir()
        or len(base.resolve().drive) != 2
    ):
        raise ReportError("必须指定原始本地工作区")
    with cycle.sessions.hold("cycle/" + args.id):
        state = auto.read(cycle.BASE / (args.id + ".json"))
        if not isinstance(state, dict) or state.get("phase") != "accepted":
            raise ReportError("仅已验收流程可以生成报告")
        base = base.resolve()
        if cycle.roots(state)["dsh"] != base:
            raise ReportError("当前工作区与原流程不一致")
        for k in cycle.ROLES:
            path = Path(state["targets"][k]["cwd"])
            if not path.is_absolute() or len(path.drive) != 2 or path == path.parent:
                raise ReportError("不支持非本地会话目录")
        cycle.validate_history(state, args.id)
        cycle.verify_evidence(state)
        result = {}
        cycle.check_accepted_materials(state, result)
        if result.get("materials_current") is not True:
            raise ReportError("材料已变动或无法核实，拒绝导出旧结论")
        report = render(state, args.details)
        if args.output:
            out = base / args.output
            if out.suffix.lower() != ".md" or not out.is_relative_to(base):
                raise ReportError("输出必须为工作区内的新 Markdown 文件")
            rel = str(out.relative_to(base))
            with cycle.sessions.hold("desktop-queue"):
                path, _ = auto.scoped_file(base, rel)
                auto._check_conflicts({"report": {"cwd": str(base)}}, {"report": {"outputs": [rel]}})
                with path.open("x", encoding="utf-8", newline="\n") as dst:
                    dst.write(report)
        else:
            print(report, end="")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ReportError as exc:
        sys.exit(str(exc))
    except ValueError:
        sys.exit("记录或证据未通过核验，未导出")
    except FileExistsError:
        sys.exit("文件已存在，请指定新文件名")
    except (TypeError, KeyError, AttributeError, OSError, IndexError, RecursionError):
        sys.exit("无法读取完整验收证据或创建报告")
