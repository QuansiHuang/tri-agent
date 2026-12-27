// Test-only desktop callbacks. All work and replies use fixed sandbox paths.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {pathToFileURL} from "node:url";

const [src, nonce] = process.argv.slice(2);
const root = fs.realpathSync(process.cwd());
const read = file => fs.readFileSync(file, "utf8");
const project = path.join(root, "project");
const file = name => path.join(project, name);
assert(Number(process.versions.node.split(".")[0]) >= 22, "Node.js 22+ required");
assert.match(nonce, /^[0-9a-f]{32}$/);
assert.equal(read("sandbox"), nonce);
for (const [name, folder] of Object.entries({
  LOCALAPPDATA: "local", HOME: "home", USERPROFILE: "home", DSH_HOME: "home/.dsh",
})) {
  const expected = path.join(root, folder);
  assert.equal(process.env[name], expected);
  assert.equal(fs.realpathSync(expected), expected);
}
assert(!process.env.NODE_OPTIONS);
const {targets} = JSON.parse(read("plan.json"));
for (const target of Object.values(targets)) assert.equal(target.cwd, project);
const receiver = name => import(pathToFileURL(path.join(src, "receivers", name)));
const {start} = await receiver("antigravity/receiver.mjs");
const {apply} = await receiver("deepseek/index.mjs"); // imports deepseek/receiver.mjs

function implement(text, cases) {
  const output = file("totals.json");
  let totals;
  if (!fs.existsSync(output)) {
    // Deliberate defect in every group except the first. Fix one per followup.
    totals = cases.map((xs, i) => xs.reduce((s, x) => s + (i ? Math.abs(x) : x), 0));
    fs.writeFileSync(file("count.txt"), String(cases.length), {flag: "wx"});
  } else {
    const [, group] = text.match(/修正第(\d+)组的负数处理/) ?? [];
    assert(group && cases[group - 1], "missing targeted correction");
    totals = JSON.parse(read(output));
    totals[group - 1] = cases[group - 1].reduce((s, x) => s + x, 0);
  }
  fs.writeFileSync(output, JSON.stringify(totals));
  return "已写入 " + totals.length + " 组结果，请逐组复算";
}

function review(cases) {
  const totals = JSON.parse(read(file("totals.json")));
  assert.equal(totals.length, cases.length);
  assert.equal(read(file("count.txt")), String(cases.length));
  const failures = [];
  for (const [i, row] of cases.entries()) {
    let expected = 0;
    for (const n of row) expected += n;
    if (totals[i] !== expected) failures.push(i + 1);
  }
  return failures.length ? "求和错误的组号 " + failures.join(",") : "数量和逐组求和均正确";
}

function receive(key, session, text) {
  try {
    assert.equal(session, targets[key].session);
    const [, id, role] = text.match(/^【Tri-Agent ([0-9a-f]{10})-(dsh|agy)】/) ?? [];
    assert.equal(role, key);
    const folder = file(".tri-agent/" + id + "-" + key);
    assert.equal(fs.realpathSync(folder), folder);
    const reply = path.join(folder, "reply.txt");
    assert.equal(read(path.join(folder, "task.txt")), text);
    assert(text.includes(reply));
    const [, token] = text.match(/首行写 ([a-f0-9]{12})/) ?? [];
    assert(token);
    // Compare the delivered permissions, not just the saved job metadata.
    const scope = JSON.parse(text.match(/\{\s*"可读"[^{}]+\}/u)?.[0]);
    const retry = fs.existsSync(file("totals.json"));
    const outputs = ["totals.json", "count.txt"];
    const inputs = key === "agy" ? ["cases.json", ...outputs] :
      retry ? ["cases.json", "count.txt"] : ["cases.json"];
    const writes = key === "agy" ? [] : retry ? ["totals.json"] : outputs;
    assert.deepEqual(scope["可读"].sort(), inputs.sort());
    assert.deepEqual(scope["允许新增或修改"].sort(), writes.sort());
    const cases = JSON.parse(read(file("cases.json")));
    const answer = key === "dsh" ? implement(text, cases) : review(cases);
    fs.appendFileSync("events.log", key + " " + id + "\n");
    fs.writeFileSync(reply, token + "\n" + answer, {flag: "wx"});
  } catch (error) {
    // Surface failed assertions even though receivers catch host exceptions.
    console.error(error);
    process.exit(1);
  }
}

const agent = {
  id: targets.dsh.session, status: "idle", session: {},
  followup(message) {
    assert.equal(message.role, "user");
    assert.equal(message.source.kind, "tri-agent-desktop");
    receive("dsh", this.id, message.content[0].text);
  },
};
const stop = [];
await apply({
  agents: {get: () => undefined},
  sessions: {flush: async session => session === agent.session},
  sessionController: {resolveAgent: async sid => sid === agent.id ? {agent} : {error: {code: "session/not-found"}}},
  effect: async fn => stop.push(await fn()),
});
stop.push(await start("agy", async (sid, text) => receive("agy", sid, text), () => true));
process.stdin.on("end", () => stop.forEach(dispose => dispose()));
process.stdin.resume();
