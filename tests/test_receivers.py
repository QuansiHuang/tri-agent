"""Offline Windows receiver checks using Node.js and fake desktop hosts."""
import argparse
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch
import shutil, time, subprocess as sp
from types import SimpleNamespace

MOCK_HOST = """
import {pathToFileURL} from 'node:url';
import fs from 'node:fs';
import path from 'node:path';
const src=process.argv[2];
const {start}=await import(pathToFileURL(path.join(src,'receivers/antigravity/receiver.mjs')));
const {apply}=await import(pathToFileURL(path.join(src,'receivers/deepseek/index.mjs')));
const ids=JSON.parse(fs.readFileSync('plan.json','utf8'));
function fake(k,s,text){
 if(s!==ids[k].session)throw Error('wrong_id');
 const a=text.match(/Tri-Agent ([0-9a-f]{10})-/)[1];
 const out=path.join(process.cwd(),'.tri-agent',a+'-'+k,'reply.txt');
 const token=text.match(/首行写 ([a-f0-9]{12})/)[1];
 fs.appendFileSync('mock.log',k+' '+a+' '+Date.now()+'\\n');
 fs.writeFileSync(out,token+'\\n'+k+'-MOCK',{flag:'wx'});
}
const sid=ids.dsh.session;
const agent={id:sid,status:'idle',session:{},followup(m){fake('dsh',sid,m.content[0].text)}};
const host={agents:{get:()=>undefined},sessions:{flush:async()=>true},sessionController:{resolveAgent:async(s)=>s===sid?{agent}:{error:{code:'session/not-found'}}},effect:async fn=>await fn()};
await apply(host);
await start('agy',async(s,t)=>fake('agy',s,t),()=>true);
setTimeout(()=>process.exit(0),25000);
"""

DEFAULT_SCRIPTS = (
    Path(__file__).resolve().parents[1]
    / "plugins/tri-agent/skills/tri-dispatch/scripts"
)


def run(src, work):
    test = work
    import autodispatch as a
    import desktop as d

    assert all(
        path.is_relative_to(work)
        for path in (a.ROOT, a.OUT, a.handoff.STORE, a.sessions.STATE)
    )
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node.js is required for receiver checks")

    def target(key, spec):
        return dict(
            key=key, title=spec["title"], session=spec["session"], cwd=spec["cwd"]
        )

    def issue():
        return a.submit(
            SimpleNamespace(plan=test / "plan.json", ttl=120, project=None, check=False)
        )

    def wait(fn):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            if fn():
                return True
            time.sleep(0.15)
        return False

    def jsobj(p, x):
        p.parent.mkdir(exist_ok=True, parents=True)
        p.write_text(json.dumps(x))

    task = {
        k: dict(
            title="Synthetic test",
            session=("session-" if k == "dsh" else "") + str(uuid.uuid4()),
            task="verify",
            cwd=str(test),
        )
        for k in ("agy", "dsh")
    }
    jsobj(test / "plan.json", task)
    with patch.object(d, "resolve", target):
        assert not issue()["published"]
        print("Missing receivers: blocked before publish")
        (test / "mock.mjs").write_text(MOCK_HOST, encoding="utf-8")
        with sp.Popen(
            [node, "mock.mjs", str(src)], cwd=test, creationflags=sp.CREATE_NO_WINDOW
        ) as child:
            try:
                assert wait(lambda: all(a.health(k)["ready"] for k in task))
                j = issue()
                p = a.ROOT / "pending" / (j["id"] + ".json")
                orig = d.read(p)
                assert wait(lambda: a.check(j))
                assert j["ok"]
                for k in task:
                    assert j["workers"][k]["answer"] == k + "-MOCK"
                print(
                    "Isolated synthetic hosts: both messages and both receipts validated"
                )
                d.write(p, orig)
                for i in range(3):
                    new_id = uuid.uuid4().hex[:10]
                    altered = json.loads(json.dumps(orig).replace(j["id"], new_id))
                    if i == 0:
                        altered["until"] = a.now() - 1000
                    if i == 1:
                        for item in altered["workers"].values():
                            item["instance"] = "no"
                    if i == 2:
                        for item in altered["workers"].values():
                            item["title"] = "other"
                    d.write(p.parent / (new_id + ".json"), altered)
                time.sleep(1.8)
                assert child.poll() is None, "mock host exited early"
                lines = (test / "mock.log").read_text().splitlines()
                assert len(lines) == 2, lines
                print(
                    "Replay, expired, stale instance and mismatched target: no further sends"
                )
                print(
                    "Isolated mock send gap (ms)",
                    abs(int(lines[1].split()[2]) - int(lines[0].split()[2])),
                )
            finally:
                child.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scripts", nargs="?", type=Path, default=DEFAULT_SCRIPTS)
    src = parser.parse_args().scripts.resolve()
    if not (src / "autodispatch.py").is_file():
        parser.error(f"Missing autodispatch.py in {src}")
    if not __debug__:
        parser.error("Run without -O so all checks are enabled")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(src))
    with tempfile.TemporaryDirectory(prefix="tri-agent-test-") as tmp:
        work = Path(tmp).resolve()
        with patch.dict(
            os.environ,
            LOCALAPPDATA=str(work / "data"),
            USERPROFILE=str(work),
            HOME=str(work),
            DSH_HOME=str(work / ".dsh"),
            NODE_OPTIONS="",
        ):
            run(src, work)


if __name__ == "__main__":
    main()
