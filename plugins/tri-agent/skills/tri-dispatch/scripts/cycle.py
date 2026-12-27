"""Durable desktop review cycle. Only Codex may author a decision."""
import argparse
import datetime as dt
import json
from pathlib import Path
import re
import secrets
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import autodispatch as auto
import desktop
import handoff
import tri_sessions as sessions

BASE = auto.ROOT / "cycles"
ROLES = ("dsh", "agy")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def line(value, length=1000):
    require(isinstance(value, str) and value.strip(), "缺少非空文本")
    value = " ".join(value.split())
    require(len(value) <= length, f"文本过长，请精简至 {length} 字")
    return value


def save(state):
    state["updated"] = handoff.now().isoformat(timespec="seconds")
    desktop.write(BASE / (state["id"] + ".json"), state)


def roots(state):
    return {key: Path(row["cwd"]).resolve() for key, row in state["targets"].items()}


def review_files(state):
    base = roots(state)
    files = []
    for name in state["inputs"] + state["outputs"]:
        path, _ = auto.scoped_file(base["dsh"], name)
        require(path.is_relative_to(base["agy"]), "审核会话无法访问同一产物，先选择可读取交付文件的桌面项目")
        rel = str(path.relative_to(base["agy"]))
        auto.scoped_file(base["agy"], rel)
        if rel not in files:
            files.append(rel)
    return files


def snapshot(state):
    base = roots(state)["dsh"]
    return {n: auto.scoped_file(base, n)[1] for n in state["inputs"] + state["outputs"]}


def available():
    return [k for k in ROLES if not auto.health(k)["ready"]]


def create(spec, project, ttl):
    require(
        isinstance(spec, dict)
        and set(spec) <= {"goal", "criteria", "inputs", "outputs", "targets", "max_rounds"},
        "计划只接受 goal、criteria、inputs、outputs、targets、max_rounds",
    )
    criteria = spec.get("criteria")
    require(isinstance(criteria, list) and criteria, "需要逐项验收标准")
    criteria = [line(c, 350) for c in criteria]
    require(len(set(criteria)) == len(criteria), "验收标准不能重复")
    state = dict(
        id=secrets.token_hex(8),
        job_binding=1,
        phase="implement",
        project=project,
        ttl=ttl,
        goal=line(spec.get("goal"), 700),
        criteria=criteria,
        inputs=spec.get("inputs", []),
        outputs=spec.get("outputs", []),
        targets={},
        rounds=[{"round": 1}],
    )
    if "max_rounds" in spec:
        limit = spec["max_rounds"]
        require(type(limit) is int and limit > 0, "max_rounds 必须为正整数")
        state["max_rounds"] = limit
    require(len(brief(state)) <= 1150, "请压缩目标和验收条件，详细规格可放入 inputs")
    require(not (project and "targets" in spec), "项目绑定和手选会话只用一种")
    selected = desktop.bindings_for_queue(project) if project else spec.get("targets")
    require(isinstance(selected, dict) and set(selected) == set(ROLES), "需指定两个桌面会话")
    for k in ROLES:
        require(isinstance(selected[k], dict), "会话格式不正确")
        row = desktop.resolve(k, selected[k])
        state["targets"][k] = {n: row[n] for n in ("title", "session", "cwd")}
    auto.scope({"dsh": state["targets"]["dsh"]}, {"dsh": state})
    require(len(set(map(Path, state["outputs"]))) == len(state["outputs"]), "重复的交付路径")
    state["review_files"] = review_files(state)
    require(len(state["review_files"]) <= 15, "单轮最多审核 15 个不同文件")
    # Outputs need not exist yet. Count the exact JSON shape auto.scope will submit for AGY.
    review_scope = {"inputs": state["review_files"], "outputs": {}}
    require(len(json.dumps(review_scope, ensure_ascii=False)) <= 2000, "复核文件清单太长，请拆分任务")
    state["baseline"] = snapshot(state)
    return state


def brief(state):
    return state["goal"] + "。验收标准：" + "；".join(f"{i}. {c}" for i, c in enumerate(state["criteria"], 1))


def build(state, key, turn=None):
    if turn is None:
        turn = state["rounds"][-1]
    task = f"第{turn['round']}轮。" + brief(state)
    spec = state["targets"][key].copy()
    if key == "dsh":
        task += "。你负责实现，按要求交付并说明具体改动、自查证据和尚未解决的问题。"
        if turn.get("revision"):
            task += "Codex 返工指令：" + turn["revision"]
        if not state["outputs"]:
            task += "交付完整文字答案，限 900 字。"
        writable = turn.get("write", state["outputs"])
        inputs = list(
            dict.fromkeys(state["inputs"] + [f for f in state["outputs"] if f not in writable])
        )
        spec.update(inputs=inputs, outputs=writable)
    else:
        task += (
            "。你是独立审核者，只读。核对实际交付，主动找反例、边界问题、遗漏和回归。"
            "逐条列出通过、未通过或无法验证，以及对应证据。问题给出严重度、位置、复现条件、影响和修复建议。"
            "最后给 Codex 总结未解决事项。不得声称已运行未执行的测试，不修改交付文件。"
        )
        if not state["outputs"]:
            task += "仅针对附带的待审文本评价内容与正确性。"
        spec.update(inputs=state["review_files"], outputs=[])
    spec["task"] = line(task, 2500)
    return spec


def check_project(state):
    project = state.get("project")
    if not project:
        return
    try:
        bound = desktop.bindings_for_queue(project)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError("无法核对原项目绑定，已停止，请核实项目后恢复") from exc
    targets = state["targets"]
    require(
        set(bound) == set(targets) == set(ROLES)
        and all(
            (bound[k]["session"], bound[k]["title"], Path(bound[k]["cwd"]))
            == (targets[k]["session"], targets[k]["title"], Path(targets[k]["cwd"]))
            for k in ROLES
        ),
        "项目绑定已变化，已停止，请核实原目标后恢复",
    )


def publish(state, key):
    check_project(state)
    turn = state["rounds"][-1]
    expected = state["baseline"] if key == "dsh" else turn["snapshot"]
    require(snapshot(state) == expected, "派发前材料已变化，请重新核对，未发送")
    if key == "agy":
        require(review_files(state) == state["review_files"], "复核清单与原计划不匹配，未派发")
    spec = build(state, key)

    def remember(job_id):
        # Persist the id before the queue becomes visible. Interrupted sends are never retried blindly.
        turn[key + "_job"] = job_id
        turn[key + "_prompt"] = spec["task"]
        state["phase"] = "waiting_" + key
        save(state)

    result = auto.submit(
        SimpleNamespace(ttl=state["ttl"], project=state.get("project"), check=False),
        tasks={key: spec},
        before_publish=remember,
        cycle={"id": state["id"], "round": turn["round"], "role": key},
        review_text=turn["dsh_answer"] if key == "agy" and not state["outputs"] else None,
    )
    require(result.get("published"), "桌面接收器离线，未派发")


def scope_matches(state, key, item):
    expected = build(state, key)
    scope = item.get("scope")
    outputs = {name: state["baseline"][name] for name in expected["outputs"]}
    return (
        isinstance(scope, dict)
        and scope.get("inputs") == expected["inputs"]
        and scope.get("outputs") == outputs
    )


def job_worker(state, key, job, *, recovering=False):
    job_id = state["rounds"][-1][key + "_job"]
    target = state["targets"][key]
    abandoned = (
        isinstance(job, dict)
        and job.get("published") is False
        and job.get("publication_error") == "not_published"
        and job.get("managed") is True
    )
    require(
        isinstance(job, dict)
        and job.get("id") == job_id
        and (job.get("published") is True or abandoned)
        and isinstance(job.get("workers"), dict)
        and set(job["workers"]) == {key},
        "原任务缺失或记录不匹配，禁止重复投递",
    )
    # A crash after closing a job and before saving recovery can leave our own marker.
    require(
        not job.get("verified_closed") or (recovering and job["verified_closed"] == state["id"]),
        "原任务已有关闭记录，须核实所属流程",
    )
    item = job["workers"][key]
    require(
        isinstance(item, dict)
        and item.get("session") == target["session"]
        and item.get("title") == target["title"]
        and isinstance(item.get("root"), str)
        and Path(item["root"]) == roots(state)[key],
        "回传会话、标题或路径不匹配",
    )
    # Review-only recovery reuses the last implementation, not the previous review.
    original = next(t for t in state["rounds"] if t.get(key + "_job") == job_id)
    owner = job.get("cycle")
    require(
        Path(item["folder"]) == roots(state)[key] / ".tri-agent" / (job_id + "-" + key), "交接目录与原目标不一致"
    )
    if owner is not None or "job_binding" in state:
        require(
            isinstance(owner, dict)
            and type(owner.get("round")) is int
            and owner == {"id": state["id"], "round": original["round"], "role": key},
            "原任务不属于此流程、轮次或角色",
        )
    else:
        # Old records carry no linkage. Require the complete legacy task prefix.
        folder = Path(item["folder"])
        handoff.normal(folder.parent)
        handoff.normal(folder)
        task = handoff.normal(folder / "task.txt")
        require(task.stat().st_size <= 64000 and task.stat().st_nlink == 1, "历史任务文件格式不符")
        prefix = f"【Tri-Agent {job_id}-{key}】原桌面会话的独立任务：" + build(state, key, original)["task"]
        suffix = " 额外允许只读此待审文本 " if key == "agy" and not state["outputs"] else " 工作区 "
        require(task.read_text(encoding="utf-8").startswith(prefix + suffix), "旧任务与原始目标不符，请先核对旧版记录")
    return item


def verify_evidence(state):
    turn = state["rounds"][-1]
    for key in ROLES:
        ident = turn[key + "_job"]
        with sessions.hold("status/" + ident):
            job = auto.read(auto.OUT / (ident + ".json"))
            item = job_worker(state, key, job)
            require(
                job.get("ok") is True
                and item.get("delivery") == "accepted"
                and item.get("status") == "received"
                and item.get("answer") == turn.get(key + "_answer"),
                "实现或复核答复与任务记录不一致，不能验收",
            )


def poll(state, key):
    turn = state["rounds"][-1]
    job_id = turn[key + "_job"]
    try:
        return collect_reply(state, key)
    except sessions.LockBusy:
        return False
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        FileNotFoundError,
        NotADirectoryError,
    ) as exc:
        # Permanent evidence errors must survive a restart. Leave transient lock errors retryable.
        reason = str(exc) if type(exc) is ValueError else type(exc).__name__
        state.update(phase="blocked", reason=f"{key} {job_id} 回传或材料核查失败（{reason}），先核实原记录，禁止重复投递")
        save(state)
        return False


def collect_reply(state, key):
    turn = state["rounds"][-1]
    job_id = turn[key + "_job"]
    with sessions.hold("status/" + job_id):
        job = auto.read(auto.OUT / (job_id + ".json"))
        item = job_worker(state, key, job)
        if not scope_matches(state, key, item):
            state.update(phase="blocked", reason="实际派发的材料清单与本轮计划不匹配，请核查任务记录")
            save(state)
            return False
        finished = auto.check(job)
    if not job["ok"]:
        # The reply file can appear before the receiver replaces its initial claim.
        pending = item["delivery"] in ("claim", "pending", "unconfirmed")
        if (
            item["status"] == "late"
            or (finished and not pending)
            or handoff.now() >= dt.datetime.fromisoformat(job["expires"])
        ):
            state["phase"] = "blocked"
            state["reason"] = f"{key} {job_id} {item['delivery']} / {item['status']}，先核实部分结果，禁止重复投递"
            save(state)
        return False
    turn[key + "_answer"] = item["answer"]
    current = snapshot(state)
    if key == "dsh":
        permitted = set(turn.get("write", state["outputs"]))
        if any(current[n] != v for n, v in state["baseline"].items() if n not in permitted):
            state.update(phase="blocked", reason="只读材料被改动，需由 Codex 核查")
        elif set(item.get("artifacts", {})) != permitted:
            state.update(phase="blocked", reason="回传交付清单与本轮要求不匹配")
        elif any(current.get(n) != v for n, v in item["artifacts"].items()):
            state.update(phase="blocked", reason="交付文件在回传后发生变化")
        else:
            turn["snapshot"] = current
            state["phase"] = "review"
    elif not state["outputs"] and handoff.normal(
        Path(item["folder"]) / "submission.txt"
    ).read_bytes() != turn["dsh_answer"].encode("utf-8"):
        state.update(phase="blocked", reason="待审文本已变化，需重新复核")
    elif turn["snapshot"] != current:
        state.update(phase="blocked", reason="复核期间验收材料发生变化，不能沿用该结论")
    else:
        state["phase"] = "judge"
    save(state)
    return True


def check_fields(record, allowed):
    require(isinstance(record, dict), "决定或恢复记录须为对象")
    if record.get("action") == "revise":
        allowed = allowed | {"prompt", "write"}
    require(set(record) <= allowed, "记录包含与当前动作不符的字段")


def revision_prompt(state, record):
    prompt = line(record.get("prompt"), 1000)
    require(all(turn.get("revision") != prompt for turn in state["rounds"]), "不能重复历史返工提示，请调整方案或明确暂停原因")
    return prompt


def budget_spent(state):
    return "max_rounds" in state and len(state["rounds"]) >= state["max_rounds"]


def validate_decision(state, turn, decision):
    require(
        isinstance(decision, dict) and decision.get("review_job") == turn["agy_job"], "验收必须对应本轮审核任务号"
    )
    check_fields(decision, {"review_job", "action", "checks", "assessment", "unresolved"})
    checks = decision.get("checks")
    require(isinstance(checks, list) and len(checks) == len(state["criteria"]), "每条标准都要有独立核验结果")
    for i, c in enumerate(checks, 1):
        require(
            isinstance(c, dict)
            and set(c) == {"criterion", "passed", "evidence"}
            and type(c["criterion"]) is int
            and c["criterion"] == i
            and type(c["passed"]) is bool,
            "须逐项按编号给出布尔结论",
        )
        line(c.get("evidence"), 2000)
    line(decision.get("assessment"), 2000)
    action = decision.get("action")
    require(action in ("accept", "revise", "pause"), "无效的验收动作")
    if action == "accept":
        require(
            all(c["passed"] for c in checks) and decision.get("unresolved") == [], "仍有不合格项或未解决问题，拒绝验收"
        )
    return action


def decide(state, decision):
    turn = state["rounds"][-1]
    require(state["phase"] == "judge", "必须先完成本轮独立复核")
    require(snapshot(state) == turn["snapshot"], "审核后文件已变化，旧结论不能验收")
    action = validate_decision(state, turn, decision)
    verify_evidence(state)
    if action == "accept":
        state["phase"] = "accepted"
    elif action == "pause":
        state.update(phase="paused", reason=decision["assessment"])
    else:
        issues = decision.get("unresolved")
        require(isinstance(issues, list) and issues, "返工需列出明确的未解决问题")
        for issue in issues:
            line(issue)
        prompt = revision_prompt(state, decision)
        outputs = decision.get("write", state["outputs"])
        require(
            isinstance(outputs, list)
            and all(isinstance(n, str) and n in state["outputs"] for n in outputs)
            and len(outputs) == len(set(outputs)),
            "返工不得扩大文件修改范围",
        )
        require(not state["outputs"] or outputs, "请选择本轮必须修改的文件")
        if budget_spent(state):
            state.update(phase="paused", reason="已达到用户指定轮次上限，需明确续额才能继续")
        else:
            state["baseline"] = turn["snapshot"]
            state["rounds"].append(dict(round=turn["round"] + 1, revision=prompt, write=outputs.copy()))
            state["phase"] = "implement"
    turn["codex"] = decision
    save(state)


def recover(state, record):
    # Never accept, repeat a delivery, or change the original scope from a recovery record.
    last = state["rounds"][-1]
    require(state["phase"] in ("blocked", "paused"), "只有明确中断的流程才可恢复")
    check_project(state)
    fields = {"job", "verified_idle", "evidence", "action"}
    if budget_spent(state):
        fields.update({"max_rounds", "budget_evidence"})
    check_fields(record, fields)
    if budget_spent(state):
        require(
            type(record.get("max_rounds")) is int and record["max_rounds"] > state["max_rounds"],
            "原轮次额度已用完，需用户明确授权新的 max_rounds",
        )
        line(record.get("budget_evidence"), 2000)
    require(
        record.get("job") and record["job"] == last.get("agy_job", last.get("dsh_job")), "请先核对中断的实际任务号"
    )
    require(record.get("verified_idle") is True, "必须先核实原任务已经结束")
    line(record.get("evidence"), 2000)
    new = snapshot(state)
    allowed = last.get("write", state["outputs"])
    baseline = state["baseline"]
    if last.get("codex", {}).get("action") == "revise":
        # The proposed revision was saved but not dispatched at the budget limit.
        allowed = last["codex"].get("write", state["outputs"])
        baseline = last["snapshot"]
    require(all(new[k] == v for k, v in baseline.items() if k not in allowed), "本轮只读材料已变化，请核实或恢复原文件后重试")
    turn = {"round": last["round"] + 1}
    if record.get("action") == "review":
        require(last.get("snapshot") == new, "原交付与当前材料不一致，请恢复原件或明确返工")
        require("dsh_answer" in last and all(new.get(k) for k in state["outputs"]), "缺少可审核的交付物")
        turn.update(
            dsh_answer=last["dsh_answer"], dsh_job=last["dsh_job"], snapshot=new, write=allowed.copy()
        )
        phase = "review"
    else:
        require(record.get("action") == "revise", "恢复只能重新审核或返工")
        write = record.get("write", allowed)
        require(
            isinstance(write, list)
            and (write or not state["outputs"])
            and all(x in allowed for x in write)
            and len(write) == len(set(write))
            and all(new[x] or x in write for x in state["outputs"]),
            "请核实返工范围和缺失文件",
        )
        turn.update(revision=revision_prompt(state, record), write=write.copy())
        phase = "implement"
    with sessions.hold("desktop-queue"), sessions.hold("status/" + record["job"]):
        path = auto.OUT / (record["job"] + ".json")
        job = auto.read(path)
        key = "agy" if "agy_job" in last else "dsh"
        item = job_worker(state, key, job, recovering=True)
        require(scope_matches(state, key, item), "请先核查不匹配的任务文件清单")
        if not job["ok"]:
            (auto.ROOT / "pending" / (record["job"] + ".json")).unlink(missing_ok=True)
            job["verified_closed"] = state["id"]
            desktop.write(path, job)
    if budget_spent(state):
        last["previous_max_rounds"] = state["max_rounds"]
        state["max_rounds"] = record["max_rounds"]
    state["phase"] = phase
    last["recovery"] = record
    last["interruption"] = state.pop("reason", "")
    state["baseline"] = new
    state["rounds"].append(turn)
    save(state)


def validate_history(state, uid):
    """Check local history before using stored job ids or dispatching from a resumed phase."""
    require(isinstance(state, dict) and state.get("id") == uid, "流程编号不对应")
    turns = state.get("rounds")
    require(isinstance(turns, list) and turns, "缺少流程轮次")
    phase = state.get("phase")
    require(
        phase
        in (
            "implement",
            "waiting_dsh",
            "review",
            "waiting_agy",
            "judge",
            "blocked",
            "paused",
            "accepted",
        ),
        "流程状态无效",
    )
    require(type(state["ttl"]) is int and 30 <= state["ttl"] <= 900, "原任务时限无效")
    if "max_rounds" in state:
        require(type(state["max_rounds"]) is int and state["max_rounds"] >= len(turns), "轮次额度不匹配")
    require(isinstance(state["criteria"], list) and state["criteria"], "缺少验收标准")
    materials = set(state["inputs"] + state["outputs"])
    require(set(state["baseline"]) == materials, "基线与材料清单不匹配")
    seen = set()
    previous = None
    for index, turn in enumerate(turns, 1):
        require(
            isinstance(turn, dict) and type(turn.get("round")) is int and turn["round"] == index,
            "流程轮次不连续",
        )
        write = turn.get("write", state["outputs"])
        require(
            isinstance(write, list)
            and len(write) == len(set(write))
            and set(write) <= set(state["outputs"])
            and (write or not state["outputs"]),
            "轮次写入范围无效",
        )
        reuse = previous and previous.get("recovery", {}).get("action") == "review"
        if previous and not reuse:
            authority = previous.get("recovery", previous.get("codex"))
            default = state["outputs"]
            if "recovery" in previous:
                default = previous.get("write", default)
                if previous.get("codex", {}).get("action") == "revise":
                    default = previous["codex"].get("write", state["outputs"])
            require(
                authority.get("action") == "revise"
                and line(authority["prompt"]) == turn.get("revision")
                and authority.get("write", default) == write,
                "返工范围或指令与上轮决定不匹配",
            )
        if reuse:
            require(
                turn.get("dsh_job") == previous["dsh_job"]
                and turn.get("dsh_answer") == previous["dsh_answer"],
                "重新复核未沿用原交付",
            )
        for key in ROLES:
            if key + "_job" not in turn:
                require(key + "_answer" not in turn and key + "_prompt" not in turn, "任务记录不完整")
                continue
            ident = turn[key + "_job"]
            require(isinstance(ident, str) and re.fullmatch("[0-9a-f]{10}", ident), "任务编号无效")
            if key == "dsh" and reuse:
                continue
            require(ident not in seen, "流程复用了历史任务编号")
            seen.add(ident)
            require(build(state, key, turn)["task"] == turn.get(key + "_prompt"), "轮次指令、目标或验收标准与原派发不一致")
        if "agy_job" in turn or "snapshot" in turn:
            require(turn.get("dsh_answer") and set(turn["snapshot"]) == materials, "待审材料记录不完整")
        if "codex" in turn:
            require(turn.get("agy_answer"), "缺少独立复核结果")
            action = validate_decision(state, turn, turn["codex"])
            require(
                (action == "accept") == (index == len(turns) and phase == "accepted"), "验收决定与流程状态不匹配"
            )
        if index < len(turns):
            require(
                "recovery" in turn or turn.get("codex", {}).get("action") == "revise", "历史轮次缺少返工或恢复依据"
            )
        previous = turn
    require(
        ("codex" in turn) == (phase in ("paused", "accepted")) and "recovery" not in turn, "当前轮次与决定不匹配"
    )
    require(("dsh_job" in turn) == (phase != "implement"), "实现任务与流程状态不匹配")
    if phase != "blocked":
        require(
            ("agy_job" in turn) == (phase in ("waiting_agy", "judge", "paused", "accepted")),
            "复核任务与流程状态不匹配",
        )
        require(("snapshot" in turn) == (phase not in ("implement", "waiting_dsh")), "交付快照与流程状态不匹配")
        require(("agy_answer" in turn) == (phase in ("judge", "paused", "accepted")), "复核答复与流程状态不匹配")


def advance(state, wait):
    end = time.monotonic() + wait
    while True:
        phase = state["phase"]
        if phase in ("implement", "review"):
            offline = (
                available()
                if phase == "implement"
                else (["agy"] if not auto.health("agy")["ready"] else [])
            )
            if offline:
                return "接收器未就绪：" + ", ".join(offline) + "。未派发本阶段，请就绪后恢复。"
            publish(state, "dsh" if phase == "implement" else "agy")
        elif phase in ("waiting_dsh", "waiting_agy"):
            if poll(state, phase.split("_")[1]):
                continue
            if state["phase"] == "blocked" or time.monotonic() >= end:
                return None
            time.sleep(1)
        else:
            return None


def check_accepted_materials(state, result):
    # Keep acceptance historical. Report today's files separately without rewriting the record.
    try:
        current = snapshot(state)
    except (OSError, ValueError):
        result["materials_current"] = None
        return "无法核对已验收材料，历史结论不能证明当前文件仍达标"
    accepted = state["rounds"][-1]["snapshot"]
    changed = [name for name, digest in accepted.items() if current.get(name) != digest]
    result["materials_current"] = not changed
    if changed:
        result["changed_files"] = changed
        return "验收后材料已变化，历史结论不能证明当前文件仍达标"


def main():
    ap = argparse.ArgumentParser(
        allow_abbrev=False, description="DeepSeek 实现，Antigravity 复核，Codex 逐项验收"
    )
    op = ap.add_mutually_exclusive_group(required=True)
    op.add_argument("--start", type=Path)
    op.add_argument("--check", type=Path, help="检查完整目标计划、两个接收器和在途任务，不创建流程或派发")
    op.add_argument("--resume")
    op.add_argument("--show")
    ap.add_argument("--project")
    decision = ap.add_mutually_exclusive_group()
    decision.add_argument("--decision", type=Path)
    decision.add_argument("--recover", type=Path)
    ap.add_argument("--wait", type=int, default=30)
    ap.add_argument("--ttl", type=int, default=600)
    args = ap.parse_args()
    if (
        ((args.decision or args.recover) and not args.resume)
        or (args.project and not (args.start or args.check))
        or not 30 <= args.ttl <= 900
        or not 0 <= args.wait <= 1800
    ):
        ap.error("参数组合错误")
    if args.start or args.check:
        state = create(desktop.read(args.start or args.check), args.project, args.ttl)
        if args.check:
            tasks = {key: build(state, key) for key in ROLES}
            result = auto.check_sequence(tasks, state["review_files"], args.ttl)
            result.update(
                inputs=state["inputs"],
                outputs=state["outputs"],
                review_files=state["review_files"],
                max_rounds=state.get("max_rounds"),
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(not result["ok"])
        uid = state["id"]
    else:
        uid = args.resume or args.show
        require(re.fullmatch("[0-9a-f]{16}", uid), "无效流程编号")
    with sessions.hold("cycle/" + uid):
        if args.start:
            save(state)
        else:
            state = auto.read(BASE / (uid + ".json"))
            validate_history(state, uid)
            if args.resume:
                check_project(state)
        print("流程编号 " + uid, file=sys.stderr, flush=True)
        if args.decision:
            decide(state, desktop.read(args.decision))
        if args.recover:
            recover(state, desktop.read(args.recover))
        warning = None if args.show else advance(state, args.wait)
        result = {k: v for k, v in state.items() if k not in ("rounds", "baseline")}
        result.update(current=state["rounds"][-1], record=str(BASE / (uid + ".json")))
        if state["phase"] == "accepted":
            warning = check_accepted_materials(state, result)
        if warning:
            result["warning"] = warning
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(bool(warning) or state["phase"] in ("blocked", "paused"))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, TypeError, KeyError, AttributeError) as e:
        sys.exit(str(e))
