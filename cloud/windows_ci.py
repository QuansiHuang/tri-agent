"""Windows integration check. Synthetic session indexes, no credentials or model calls.
Exercises the real Windows queue, Node CLI and Python training subprocess in a temporary workspace.
"""
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid

BASE = Path(__file__).resolve().parents[1] / "plugins/tri-agent/skills"
RESEARCH = BASE / "tri-research"
DESKTOP = BASE / "tri-dispatch/scripts/desktop.py"
TRAINER = Path(__file__).with_name("train_fixture.py")


def put(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj), encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def prepare(home, root):
    agy = str(uuid.uuid4())
    dsh = "session-" + str(uuid.uuid4())
    cache = home / ".gemini/antigravity/conversation_summaries.db"
    cache.parent.mkdir(parents=True)
    db = sqlite3.connect(cache)
    try:
        db.execute("CREATE TABLE conversation_summaries (conversation_id, title, last_modified_time,"
                   " workspace_uris, status, not_fully_idle, parent_conversation_id)")
        db.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?)",
                   (agy, "plan", 1700000000000, json.dumps([root.as_uri()]), "IDLE", 0, ""))
        db.commit()
    finally:
        db.close()
    (home / ".dsh/sessions/test" / dsh).mkdir(parents=True)
    put(home / ".dsh/storages/session_projcache/sessions" / (dsh + ".json"), {
        "record": {"identity": {"cwd": str(root), "sessionId": dsh, "createdAt": 1700000000000},
                   "rows": {"title": {"val": "build"}}}})
    put(root / "binding.json", {"agy": {"title": "plan", "session": agy, "cwd": str(root)},
                                 "dsh": {"title": "build", "session": dsh, "cwd": str(root)}})


def test(home):
    root = home / "研究 workspace"
    root.mkdir()
    prepare(home, root)
    env = dict(USERPROFILE=str(home), HOME=str(home), LOCALAPPDATA=str(home / "local"),
               DSH_HOME=str(home / ".dsh"), TRI_PYTHON=sys.executable, PYTHONUTF8="1")
    for k in ("PATH", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "PATHEXT", "WINDIR"):
        if k in os.environ:
            env[k] = os.environ[k]
    queue = home / "local/tri-agent/v3"

    def invoke(*args, reject=False):
        result = subprocess.run(args, cwd=root, env=env, text=True, encoding="utf-8",
                                capture_output=True, timeout=45)
        if reject:
            assert result.returncode != 0, "stale or duplicate action accepted"
            return
        if result.returncode:
            raise RuntimeError(result.stderr[:500])
        return json.loads(result.stdout)

    def cli(cmd, *args, **kwargs):
        return invoke("node", RESEARCH / "research.cjs", cmd, "cloud", *args, **kwargs)

    def decide(s, **fields):
        put(root / "decision.json", dict(version=s["version"], evidence="CI fixture", **fields))
        return cli("decide", "decision.json")

    def deliver(s, key):
        instance = str(uuid.uuid4())
        put(queue / (key + ".json"), dict(key=key, version=3, available=True, instance=instance,
                                          at=time.time_ns() // 1000000))
        assert list(s["plan"]) == [key]
        pending = cli("send", "fixture")
        jid = pending["pending"]
        cli("send", "fixture", reject=True)
        req = read(queue / "pending" / (jid + ".json"))
        assert list(req["workers"]) == [key]
        item = read(queue / "runs" / (jid + ".json"))["workers"][key]
        assert item["instance"] == instance and Path(item["root"]) == root
        for output in item["scope"]["outputs"]:
            file = root / output
            assert file.resolve().is_relative_to(root)
            if file.name == "train.py":
                shutil.copyfile(TRAINER, file)
            elif file.name == "settings.json":
                put(file, {"epochs": 18, "lr": 0.03})
            else:
                file.write_text("Synthetic product feature, not a paper claim.", encoding="utf-8")
        (Path(item["folder"]) / "reply.txt").write_text(item["token"] + "\nfixture", encoding="utf-8")
        put(queue / "receipts" / (jid + "-" + key + ".json"),
            dict(key=key, id=jid, instance=instance, session=item["session"],
                 started=time.time_ns() // 1000000, status="accepted"))
        checked = cli("poll")
        assert checked["mode"] == "review"
        print("QUEUE", key, "CLI -> Python -> fixture receipt -> verified files")
        return checked

    invoke(sys.executable, "-I", "-B", "-X", "utf8", DESKTOP, "--select", "binding.json", "--project", "fixture")
    (root / "brief.md").write_text("Synthetic XOR exercise", encoding="utf-8")
    state = deliver(cli("init", "brief.md"), "agy")
    protocol = read(RESEARCH / "protocol.example.json")
    protocol.update(tasks=["synthetic"], modules=["product"], stageTarget=70,
                    stageMetric="Synthetic accuracy", aggregation="One synthetic task")
    state = decide(state, type="review", action="approve", protocol=protocol)
    state = deliver(state, "dsh")
    state = decide(state, type="review", action="approve", trainer=state["trainer"], trainingAuthorized=True)
    req = state["request"]
    assert req["phase"] == "pilot" and req["seed"] == 17
    score = cli("run", req["id"])
    assert score["mode"] == "scoring"
    cli("run", req["id"], reject=True)
    run = root / state["folder"] / "runs" / req["id"]
    ckpt = run / "checkpoint.bin"
    assert hashlib.sha256(ckpt.read_bytes()).hexdigest() == score["checkpoint"]
    assert read(run / "exit.json")["code"] == 0
    weights = read(ckpt)
    rng = random.Random(173)
    correct = 0
    for _ in range(320):
        x, y = rng.uniform(-1, 1), rng.uniform(-1, 1)
        label = x*y + rng.uniform(-0.08, 0.08) > 0
        a, b = x + 0.08, y - 0.08
        correct += (weights[0] + weights[1]*a + weights[2]*b + weights[3]*a*b > 0) == label
    accuracy = 100 * correct / 320
    result = decide(score, type="score", id=req["id"], split=req["split"], metric=req["metric"],
                    tasks=req["tasks"], value=accuracy, checkpoint=score["checkpoint"],
                    independent=True, valOnly=True, frozen=True)
    assert result["summary"]["pilotPass"] and accuracy > 75
    cli("decide", "decision.json", reject=True)
    ready = decide(result, type="review", action="approve")
    assert ready["phase"] == "ablation" and ready["request"]["seed"] == req["seed"]
    print("WINDOWS_CPU", json.dumps(dict(accuracyPct=accuracy, count=320, checkpoint=score["checkpoint"],
                                        selected=read(run/"selection.json")["epoch"], next=ready["phase"])))


if __name__ == "__main__":
    if not __debug__ or sys.platform != "win32":
        raise SystemExit("Requires Windows Python without -O")
    with tempfile.TemporaryDirectory(prefix="tri-cloud-") as tmp:
        test(Path(tmp).resolve())
