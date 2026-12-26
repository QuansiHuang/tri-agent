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
    require(isinstance(spec, dict) and set(spec) <= {"goal","criteria","inputs","outputs","targets"},
            "计划只接受 goal、criteria、inputs、outputs、targets")
    criteria = spec.get("criteria")
    require(isinstance(criteria, list) and criteria, "需要逐项验收标准")
    criteria = [line(c, 350) for c in criteria]
    require(len(set(criteria)) == len(criteria), "验收标准不能重复")
    state = dict(id=secrets.token_hex(8), phase="implement", project=project, ttl=ttl,
                 goal=line(spec.get("goal"), 700), criteria=criteria, inputs=spec.get("inputs", []),
                 outputs=spec.get("outputs", []), targets={}, rounds=[{"round":1}])
    require(len(brief(state)) <= 1150, "请压缩目标和验收条件，详细规格可放入 inputs")
    require(not (project and "targets" in spec), "项目绑定和手选会话只用一种")
    selected = desktop.bindings_for_queue(project) if project else spec.get("targets")
    require(isinstance(selected, dict) and set(selected)==set(ROLES), "需指定两个桌面会话")
    for k in ROLES:
        require(isinstance(selected[k],dict), "会话格式不正确")
        row = desktop.resolve(k, selected[k])
        state["targets"][k] = {n:row[n] for n in ("title","session","cwd")}
    auto.scope({"dsh":state["targets"]["dsh"]},{"dsh":state})
    require(len(set(map(Path,state["outputs"])))==len(state["outputs"]), "重复的交付路径")
    state["review_files"] = review_files(state)
    require(len(state["review_files"])<=15, "单轮最多审核 15 个不同文件")
    state["baseline"] = snapshot(state)
    return state


def brief(state):
    return state["goal"]+"。验收标准："+"；".join(
        f"{i}. {c}" for i,c in enumerate(state["criteria"],1))


def build(state, key):
    turn = state["rounds"][-1]
    task = f"第{turn['round']}轮。"+brief(state)
    spec = state["targets"][key].copy()
    if key == "dsh":
        task += "。你负责实现，按要求交付并说明具体改动、自查证据和尚未解决的问题。"
        if turn.get("revision"):
            task += "Codex 返工指令："+turn["revision"]
        if not state["outputs"]:
            task += "交付完整文字答案，限 900 字。"
        writable = turn.get("write", state["outputs"])
        inputs = list(dict.fromkeys(state["inputs"]+[f for f in state["outputs"] if f not in writable]))
        spec.update(inputs=inputs, outputs=writable)
    else:
        task += ("。你是独立审核者，只读。核对实际交付，主动找反例、边界问题、遗漏和回归。"
                 "逐条列出通过、未通过或无法验证，以及对应证据。问题给出严重度、位置、复现条件、影响和修复建议。"
                 "最后给 Codex 总结未解决事项。不得声称已运行未执行的测试，不修改交付文件。")
        if not state["outputs"]:
            task += "仅针对附带的待审文本评价内容与正确性。"
        spec.update(inputs=state["review_files"], outputs=[])
    spec["task"] = line(task,2500)
    return spec


def publish(state, key):
    turn = state["rounds"][-1]
    expected = state["baseline"] if key=="dsh" else turn["snapshot"]
    require(snapshot(state)==expected, "派发前材料已变化，请重新核对，未发送")
    spec = build(state,key)
    def remember(job_id):
        # Persist the id before the queue becomes visible. Interrupted sends are never retried blindly.
        turn[key+"_job"]=job_id
        turn[key+"_prompt"]=spec["task"]
        state["phase"]="waiting_"+key
        save(state)
    result=auto.submit(SimpleNamespace(ttl=state["ttl"],project=None,check=False),
                       tasks={key:spec},before_publish=remember,
                       review_text=turn["dsh_answer"] if key=="agy" and not state["outputs"] else None)
    require(result.get("published"), "桌面接收器离线，未派发")


def poll(state,key):
    turn=state["rounds"][-1]
    job_id=turn[key+"_job"]
    with sessions.hold("status/"+job_id):
        job=auto.read(auto.OUT/(job_id+".json"))
        require(job and job["id"]==job_id and set(job["workers"])=={key}, "任务记录不匹配")
        item=job["workers"][key]
        require(item["session"]==state["targets"][key]["session"] and
                Path(item["root"])==roots(state)[key], "回传会话或路径不匹配")
        finished=auto.check(job)
    if not job["ok"]:
        # The reply file can appear before the receiver replaces its initial claim.
        pending = item["delivery"] in ("claim","pending","unconfirmed")
        if (finished and not pending) or handoff.now()>=dt.datetime.fromisoformat(job["expires"]):
            state["phase"]="blocked"
            state["reason"]=f"{key} {job_id} {item['delivery']} / {item['status']}，先核实部分结果，禁止重复投递"
            save(state)
        return False
    turn[key+"_answer"]=item["answer"]
    current=snapshot(state)
    if key=="dsh":
        permitted=set(turn.get("write",state["outputs"]))
        if any(current[n]!=v for n,v in state["baseline"].items() if n not in permitted):
            state.update(phase="blocked",reason="只读材料被改动，需由 Codex 核查")
        elif any(current.get(n)!=v for n,v in item["artifacts"].items()):
            state.update(phase="blocked",reason="交付文件在回传后发生变化")
        else:
            turn["snapshot"]=current
            state["phase"]="review"
    elif (not state["outputs"] and
          (Path(item["folder"])/"submission.txt").read_bytes()!=turn["dsh_answer"].encode("utf-8")):
        state.update(phase="blocked",reason="待审文本已变化，需重新复核")
    elif turn["snapshot"]!=current:
        state.update(phase="blocked",reason="复核期间验收材料发生变化，不能沿用该结论")
    else:
        state["phase"]="judge"
    save(state)
    return True


def decide(state, decision):
    turn=state["rounds"][-1]
    require(state["phase"]=="judge", "必须先完成本轮独立复核")
    require(isinstance(decision,dict) and decision.get("review_job")==turn["agy_job"],
            "验收必须对应本轮审核任务号")
    require(snapshot(state)==turn["snapshot"], "审核后文件已变化，旧结论不能验收")
    checks=decision.get("checks")
    require(isinstance(checks,list) and len(checks)==len(state["criteria"]), "每条标准都要有独立核验结果")
    for i,c in enumerate(checks,1):
        require(isinstance(c,dict) and c.get("criterion")==i and type(c.get("passed")) is bool,
                "须逐项按编号给出布尔结论")
        line(c.get("evidence"),2000)
    line(decision.get("assessment"),2000)
    action=decision.get("action")
    require(action in ("accept","revise","pause"), "无效的验收动作")
    if action=="accept":
        require(all(c["passed"] for c in checks) and decision.get("unresolved")==[],
                "仍有不合格项或未解决问题，拒绝验收")
        state["phase"]="accepted"
    elif action=="pause":
        state.update(phase="paused",reason=decision["assessment"])
    else:
        issues=decision.get("unresolved")
        require(isinstance(issues,list) and issues, "返工需列出明确的未解决问题")
        for issue in issues:line(issue)
        prompt=line(decision.get("prompt"),1000)
        outputs=decision.get("write",state["outputs"])
        require(isinstance(outputs,list) and all(isinstance(n,str) and n in state["outputs"] for n in outputs)
                and len(outputs)==len(set(outputs)), "返工不得扩大文件修改范围")
        require(not state["outputs"] or outputs, "请选择本轮必须修改的文件")
        if turn.get("revision")==prompt:
            raise ValueError("不能重复同一返工提示，请调整方案或明确暂停原因")
        state["baseline"]=turn["snapshot"]
        state["rounds"].append(dict(round=turn["round"]+1,revision=prompt,write=outputs))
        state["phase"]="implement"
    turn["codex"]=decision
    save(state)


def recover(state, record):
    # Never accept, repeat a delivery, or change the original scope from a recovery record.
    last=state["rounds"][-1]
    require(state["phase"] in ("blocked","paused"),"只有明确中断的流程才可恢复")
    require(record.get("job") and record["job"]==last.get("agy_job",last.get("dsh_job")),
            "请先核对中断的实际任务号")
    require(record.get("verified_idle") is True,"必须先核实原任务已经结束")
    line(record.get("evidence"),2000)
    new=snapshot(state)
    require(all(new[k]==state["baseline"][k] for k in state["inputs"] if k not in state["outputs"]),
            "原始输入已变化，请按新基准重新立项")
    turn={"round":last["round"]+1}
    if record.get("action")=="review":
        require("dsh_answer" in last and all(new.get(k) for k in state["outputs"]),
                "缺少可审核的交付物")
        turn.update(dsh_answer=last["dsh_answer"],dsh_job=last["dsh_job"],snapshot=new)
        state["phase"]="review"
    else:
        require(record.get("action")=="revise","恢复只能重新审核或返工")
        write=record.get("write",state["outputs"])
        require(isinstance(write,list) and (write or not state["outputs"]) and
                all(x in state["outputs"] for x in write) and
                all(new[x] or x in write for x in state["outputs"]), "请核实返工范围和缺失文件")
        turn.update(revision=line(record.get("prompt")),write=write)
        state["phase"]="implement"
    with sessions.hold("desktop-queue"), sessions.hold("status/"+record["job"]):
        path=auto.OUT/(record["job"]+".json")
        job=desktop.read(path)
        if not job["ok"]:
            (auto.ROOT/"pending"/(record["job"]+".json")).unlink(missing_ok=True)
            job["verified_closed"]=state["id"]
            desktop.write(path,job)
    last["recovery"]=record
    last["interruption"]=state.pop("reason","")
    state["baseline"]=new
    state["rounds"].append(turn)
    save(state)


def advance(state,wait):
    end=time.monotonic()+wait
    while True:
        phase=state["phase"]
        if phase in ("implement","review"):
            offline=available() if phase=="implement" else (["agy"] if not auto.health("agy")["ready"] else [])
            if offline:
                return "接收器未就绪："+", ".join(offline)+"。未派发本阶段，请就绪后恢复。"
            publish(state,"dsh" if phase=="implement" else "agy")
        elif phase in ("waiting_dsh","waiting_agy"):
            if poll(state,phase.split("_")[1]):continue
            if state["phase"]=="blocked" or time.monotonic()>=end:return None
            time.sleep(1)
        else:return None


def main():
    ap=argparse.ArgumentParser(allow_abbrev=False,description="DeepSeek 实现，Antigravity 复核，Codex 逐项验收")
    op=ap.add_mutually_exclusive_group(required=True)
    op.add_argument("--start",type=Path)
    op.add_argument("--resume")
    op.add_argument("--show")
    ap.add_argument("--project")
    decision=ap.add_mutually_exclusive_group()
    decision.add_argument("--decision",type=Path)
    decision.add_argument("--recover",type=Path)
    ap.add_argument("--wait",type=int,default=30)
    ap.add_argument("--ttl",type=int,default=600)
    args=ap.parse_args()
    if ((args.decision or args.recover) and not args.resume) or (args.project and not args.start) or not 30<=args.ttl<=900 or not 0<=args.wait<=1800:
        ap.error("参数组合错误")
    if args.start:
        state=create(desktop.read(args.start),args.project,args.ttl)
        uid=state["id"]
    else:
        uid=args.resume or args.show
        require(re.fullmatch("[0-9a-f]{16}",uid),"无效流程编号")
    with sessions.hold("cycle/"+uid):
        if args.start:
            save(state)
        else:
            state=desktop.read(BASE/(uid+".json"))
            require(state["id"]==uid, "流程编号不对应")
        print("流程编号 "+uid,file=sys.stderr,flush=True)
        if args.decision:
            decide(state,desktop.read(args.decision))
        if args.recover:
            recover(state,desktop.read(args.recover))
        warning=None if args.show else advance(state,args.wait)
        result={k:v for k,v in state.items() if k not in ("rounds","baseline")}
        result.update(current=state["rounds"][-1],record=str(BASE/(uid+".json")))
        if warning:result["warning"]=warning
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return int(bool(warning) or state["phase"] in ("blocked","paused"))


if __name__=="__main__":
    try:sys.exit(main())
    except (ValueError,OSError,TypeError,KeyError,AttributeError) as e:sys.exit(str(e))
