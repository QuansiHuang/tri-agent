// Launched only by test_bridge.py. Exercise copied, standalone plugin folders.
import {test} from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import {setTimeout as sleep} from "node:timers/promises";
import path from "node:path";
import {pathToFileURL} from "node:url";
import {randomUUID} from "node:crypto";

const home=process.cwd();
assert.equal(process.env.LOCALAPPDATA,path.join(home,"local"));
assert.equal(process.env.USERPROFILE,home);
const root=path.join(home,"local","tri-agent","v3");
const {start}=await import(pathToFileURL(path.join(home,"antigravity/receiver.mjs")));
const {apply}=await import(pathToFileURL(path.join(home,"deepseek/index.mjs")));
const get=file=>JSON.parse(fs.readFileSync(file,"utf8"));
const put=(file,data)=>fs.writeFileSync(file,JSON.stringify(data));
const routes=path.join(root,"routes.json");
const heartbeat=key=>path.join(root,key+".json");

// Drive polling explicitly. All queue I/O and Promise continuations run normally.
function polls(t,accelerate=false){
  const callbacks=new Set();
  const nativeSet=global.setTimeout, nativeClear=global.clearTimeout;
  t.mock.method(global,"setTimeout",(fn,ms,...args)=>{
    // Expire the first send only after its intended host callback is entered.
    // Slow filesystem validation must not replace the stall being exercised.
    if(typeof accelerate === "object" && accelerate && ms>3000){
      const timer={cancelled:false};
      accelerate.promise.then(()=>{ if(!timer.cancelled)fn(...args); });
      accelerate=false;
      return timer;
    }
    if(ms!==750)return nativeSet(fn,accelerate === true && ms>1000 ? 50 : ms,...args);
    callbacks.add(fn);
    return fn;
  });
  t.mock.method(global,"clearTimeout",timer=>{
    if(timer && Object.hasOwn(timer,"cancelled")){ timer.cancelled=true;return; }
    if(!callbacks.delete(timer))nativeClear(timer);
  });
  return async()=>{
    const batch=[...callbacks];
    assert.ok(batch.length,"expected an active poll");
    for(const fn of batch){
      if(callbacks.delete(fn))await fn();
    }
  };
}

function publish(key="agy"){
  const id=randomUUID().replaceAll("-","").slice(0,10);
  const session=(key==="dsh"?"session-":"")+randomUUID();
  const {instance}=get(heartbeat(key));
  const dest={cwd:home,title:"模拟会话"};
  const item={key,session,instance,...dest,body:"【Tri-Agent "+id+"-"+key+"】测试"};
  const req={id,until:Date.now()+60000,workers:{[key]:item}};
  const pending=path.join(root,"pending",id+".json");
  const receipt=path.join(root,"receipts",id+"-"+key+".json");
  put(routes,{[key]:{[session]:dest}});
  put(pending,req);
  return {id,session,item,dest,pending,receipt,req};
}

test("offline hosts cannot claim work, including immediately after a healthy poll",async t=>{
  const poll=polls(t), sent=[];
  let online=false;
  const stop=await start("agy",(_,text)=>sent.push(text),()=>online);
  t.after(stop);
  const job=publish();
  await poll();
  assert.deepEqual(sent,[]);
  assert.equal(fs.existsSync(job.receipt),false);
  online=true;
  await poll();
  assert.equal(get(heartbeat("agy")).available,true);
  assert.equal(get(job.receipt).status,"accepted");
  online=false;
  const second=publish();
  await poll();
  assert.equal(get(heartbeat("agy")).available,false);
  assert.equal(fs.existsSync(second.receipt),false);
  assert.deepEqual(sent,[job.item.body]);
});

test("a failed health probe stays offline and can recover",async t=>{
  const poll=polls(t);
  let online=false;
  const stop=await start("agy",()=>{},()=>{
    if(!online)throw Error("private error");
    return true;
  });
  t.after(stop);
  assert.equal(get(heartbeat("agy")).available,false);
  online=true;
  await poll();
  assert.equal(get(heartbeat("agy")).available,true);
});

test("matching malformed route data cannot authorize a send",async t=>{
  const poll=polls(t), sent=[];
  t.after(await start("agy",(_,text)=>sent.push(text),()=>true));
  for(const [field,value] of [
    ["title",undefined],["title",false],["title","  "],
    ["cwd",undefined],["cwd",null],["cwd","relative"],["cwd",path.parse(home).root],
    ["key","dsh"]
  ]){
    const job=publish();
    job.item[field]=value;
    job.dest[field]=value;
    put(routes,{agy:{[job.session]:job.dest}});
    put(job.pending,job.req);
    await poll();
    assert.equal(fs.existsSync(job.receipt),false,field+" "+value);
    assert.deepEqual(sent,[]);
  }
  const job=publish();
  await poll();
  assert.deepEqual(sent,[job.item.body]);
});

test("the route table has its own byte budget and advertises it in heartbeats",async t=>{
  const poll=polls(t), sent=[];
  t.after(await start("agy",(_,text)=>sent.push(text),()=>true));
  const limit=4*1024*1024;
  const job=publish();
  // A large independent session should not prevent the current session from running.
  const data=get(routes);
  for(let i=0;i<600;i++)data.agy[randomUUID()]={cwd:home,title:"其他会话 "+i};
  put(routes,data);
  assert.ok(fs.statSync(routes).size>64000);
  await poll();
  assert.deepEqual(sent,[job.item.body]);
  assert.equal(get(heartbeat("agy")).routesLimit,limit);

  const other=publish();
  const bytes=fs.readFileSync(routes);
  fs.appendFileSync(routes," ".repeat(limit+1-bytes.length));
  await poll();
  assert.equal(fs.existsSync(other.receipt),false);
  fs.truncateSync(routes,limit);
  fs.appendFileSync(other.pending," ".repeat(64001-fs.statSync(other.pending).size));
  await poll();
  assert.equal(fs.existsSync(other.receipt),false);
  put(other.pending,other.req);
  await poll();
  assert.deepEqual(sent,[job.item.body,other.item.body]);
});

async function desktop(t,methods={}){
  const poll=polls(t,methods.accelerate);
  const agent={status:"idle",session:{},followup:()=>{},...methods.agent};
  const ctx={
    agents:{},sessions:{flush:methods.flush??(async()=>true)},
    sessionController:{resolveAgent:methods.resolve??(async id=>({agent:{...agent,id}}))},
    effect:async fn=>{t.after(await fn());}
  };
  await apply(ctx);
  return {poll,ctx};
}

test("DeepSeek persists only after asynchronous followup succeeds",async t=>{
  const events=[];
  const {poll}=await desktop(t,{
    agent:{async followup(msg){
      assert.equal(msg.source.kind,"tri-agent-desktop");
      await Promise.resolve();
      events.push("queued");
    }},
    flush:async()=>{events.push("persisted");return true;}
  });
  const job=publish("dsh");
  await poll();
  assert.deepEqual(events,["queued","persisted"]);
  assert.equal(get(job.receipt).status,"accepted");
});

test("a rejected followup cannot be acknowledged by an unrelated flush",async t=>{
  let calls=0, flushes=0;
  const {poll}=await desktop(t,{
    agent:{followup(){
      calls++;
      const result=Promise.reject(Error("private detail"));
      result.catch(()=>{}); // Permit observation even if the adapter ignores the promise.
      return result;
    }},
    flush:async()=>{flushes++;return true;}
  });
  const job=publish("dsh");
  await poll();
  await poll();
  assert.equal(get(job.receipt).status,"unconfirmed");
  assert.equal(calls,1);
  assert.equal(flushes,0);
  assert.ok(!fs.readFileSync(job.receipt,"utf8").includes("private"));
});

test("an explicit negative followup skips persistence",async t=>{
  let flushes=0;
  const {poll}=await desktop(t,{
    agent:{followup:()=>false},
    flush:async()=>{flushes++;return true;}
  });
  const job=publish("dsh");
  await poll();
  assert.equal(get(job.receipt).reason,"no_ack");
  assert.equal(flushes,0);
});

test("a host exception after attempting delivery is never a definitive refusal",async t=>{
  let calls=0;
  const {poll}=await desktop(t,{
    agent:{followup(){
      calls++;
      if(calls===1)throw Error("busy");
      if(calls===2)throw null;
    }},
    flush:async()=>{throw Error("wrong_id");}
  });
  for(let i=1;i<=3;i++){
    const job=publish("dsh");
    await poll();
    const rc=get(job.receipt);
    assert.equal(rc.status,"unconfirmed");
    assert.equal(rc.reason,"no_ack");
    await poll();
    assert.equal(calls,i);
  }
});

test("a resolver reporting busy refuses delivery before followup",async t=>{
  const {poll}=await desktop(t,{resolve:async()=>({error:{code:"session/writer-held"}})});
  const job=publish("dsh");
  await poll();
  const rc=get(job.receipt);
  assert.equal(rc.status,"failed");
  assert.equal(rc.reason,"busy");
});

test("a non-Error rejection closes the claim without recording host details",async t=>{
  const poll=polls(t);
  t.after(await start("agy",()=>Promise.reject(null),()=>true));
  const job=publish();
  await poll();
  assert.equal(get(job.receipt).status,"unconfirmed");
  assert.equal(get(job.receipt).reason,"send_unconfirmed");
});

test("stop marks this instance offline and cancels further polling",async t=>{
  const poll=polls(t);
  const stop=await start("agy",()=>assert.fail("unexpected send"),()=>true);
  const before=get(heartbeat("agy"));
  await Promise.all([stop(),stop()]);
  const after=get(heartbeat("agy"));
  assert.equal(after.available,false);
  assert.equal(after.instance,before.instance);
  await assert.rejects(poll(),/expected an active poll/);
});

test("a replacement receiver owns the heartbeat and retires the previous instance",async t=>{
  const poll=polls(t), sent=[];
  const first=await start("agy",()=>sent.push("stale"),()=>true);
  t.after(first);
  const old=publish();
  const second=await start("agy",()=>sent.push("current"),()=>true);
  t.after(second);
  const current=get(heartbeat("agy"));
  assert.notEqual(current.instance,old.item.instance);
  await poll();
  assert.deepEqual(sent,[]);
  assert.equal(fs.existsSync(old.receipt),false);
  await first();
  assert.deepEqual(get(heartbeat("agy")),current);
  publish();
  await poll();
  assert.deepEqual(sent,["current"]);
});

for(const mode of ["withdrawn","edited","rerouted","expired","replaced","offline"]){
  test("DeepSeek revalidates after resolving a session: "+mode,async t=>{
    const now=Date.now();
    let clock=now, job, calls=0;
    t.mock.method(Date,"now",()=>clock);
    const {poll,ctx}=await desktop(t,{resolve:async id=>{
      if(mode==="withdrawn")fs.unlinkSync(job.pending);
      if(mode==="edited"){
        job.item.body+=" changed";
        put(job.pending,job.req);
      }
      if(mode==="rerouted")put(routes,{dsh:{}});
      if(mode==="expired")clock=job.req.until;
      if(mode==="replaced"){
        const beat=heartbeat("dsh");
        put(beat,{...get(beat),instance:randomUUID()});
      }
      if(mode==="offline")ctx.agents=null;
      return {agent:{id,status:"idle",session:{},followup(){calls++;}}};
    }});
    job=publish("dsh");
    await poll();
    assert.equal(calls,0);
    assert.equal(get(job.receipt).status,"failed");
    assert.equal(get(job.receipt).reason,mode==="expired"?"expired":"not_available");
  });
}

async function finishes(fn,release){
  const bound=new AbortController();
  try{
    const stalled=Symbol("stalled");
    const result=await Promise.race([
      fn,sleep(5000,stalled,{signal:bound.signal})
    ]);
    assert.notEqual(result,stalled,"host promise blocked the entire receiver");
    return result;
  }finally{
    bound.abort();
    release();
    await fn;
  }
}

test("a hanging probe publishes offline and can recover",async t=>{
  const poll=polls(t,true);
  const gate=Promise.withResolvers();
  let online=false;
  const started=start("agy",()=>{},()=>online || gate.promise);
  t.after(async()=>{const stop=await started;await stop();});
  await finishes(started,()=>gate.resolve(true));
  assert.equal(get(heartbeat("agy")).available,false);
  online=true;
  await poll();
  assert.equal(get(heartbeat("agy")).available,true);
});

for(const stage of ["resolve","followup","flush"]){
  test("a stalled "+stage+" cannot block the next task or deliver twice",async t=>{
    const gate=Promise.withResolvers();
    const events=[];
    let stalled=true;
    const entered=Promise.withResolvers();
    function block(){entered.resolve();return gate.promise;}
    const {poll}=await desktop(t,{
      accelerate:entered,
      resolve:async id=>{
        if(stalled && stage==="resolve")await block();
        return {agent:{id,status:"idle",session:{},async followup(){
          events.push(id);
          if(stalled && stage==="followup")await block();
        }}};
      },
      flush:async()=>{
        if(stalled && stage==="flush")await block();
        return true;
      }
    });
    const first=publish("dsh");
    await finishes(poll(),()=>gate.resolve(true));
    assert.equal(get(first.receipt).status,"unconfirmed");
    stalled=false;
    const second=publish("dsh");
    await poll();
    await poll();
    assert.equal(get(second.receipt).status,"accepted");
    assert.equal(get(first.receipt).status,"unconfirmed");
    assert.deepEqual(events,stage==="resolve"?[second.session]:[first.session,second.session]);
  });
}

test("long host calls keep heartbeats fresh without a second queue consumer",async t=>{
  const poll=polls(t), entered=Promise.withResolvers(), gate=Promise.withResolvers();
  let clock=Date.now(), calls=0;
  t.mock.method(Date,"now",()=>clock);
  t.after(await start("agy",async()=>{
    calls++;
    entered.resolve();
    await gate.promise;
  },()=>true));
  const first=publish();
  const active=poll();
  await entered.promise;
  const second=publish();
  try{
    clock+=16000; // Python treats an unchanged heartbeat as stale after 15 seconds.
    await poll();
    assert.equal(get(heartbeat("agy")).at,clock);
    assert.equal(calls,1);
    assert.equal(get(first.receipt).status,"claim");
    assert.equal(fs.existsSync(second.receipt),false);
  }finally{
    gate.resolve();
    await active;
  }
  await poll();
  assert.equal(calls,2);
  assert.equal(get(second.receipt).status,"accepted");
});

test("failed startup does not leave an orphan receiver polling",async t=>{
  const poll=polls(t);
  const file=heartbeat("agy");
  fs.renameSync(file,file+".save");
  fs.mkdirSync(file);
  try{
    await assert.rejects(start("agy",()=>{},()=>true));
  }finally{
    fs.rmdirSync(file);
    fs.renameSync(file+".save",file);
  }
  await assert.rejects(poll(),/expected an active poll/);
});

test("mixed queue load isolates invalid records and never replays a claim",async t=>{
  const poll=polls(t), calls=[];
  t.after(await start("agy",async id=>{
    calls.push(id);
    if(calls.length===1)throw Error("host unavailable");
  },()=>true));
  const auth={agy:{}}, jobs=[];
  for(let i=0;i<32;i++){
    const job=publish();
    jobs.push(job);
    auth.agy[job.session]=job.dest;
  }
  put(routes,auth);
  fs.writeFileSync(path.join(root,"pending","0000000000.json"),"{");
  put(jobs[0].receipt,{status:"claim"});
  await poll();
  await poll();
  assert.equal(calls.length,31);
  assert.equal(new Set(calls).size,31);
  assert.equal(get(jobs[0].receipt).status,"claim");
  assert.equal(jobs.filter(j=>get(j.receipt).status==="accepted").length,30);
  assert.equal(jobs.filter(j=>get(j.receipt).status==="unconfirmed").length,1);
});

test("a busy receipt target only retries the file replacement, never the host action",async t=>{
  const poll=polls(t),sent=[];
  const stop=await start("agy",(_,text)=>sent.push(text),()=>true);
  t.after(stop);
  const job=publish();
  const rename=fs.promises.rename;
  let blocked=0;
  t.mock.method(fs.promises,"rename",async (src,dst)=>{
    if(dst===job.receipt && blocked<2) {
      blocked++;
      throw Object.assign(new Error("temporary sharing violation"),{code:blocked===1?"EPERM":"EBUSY"});
    }
    return rename(src,dst);
  });
  await poll();
  await poll();
  assert.deepEqual(sent,[job.item.body]);
  assert.equal(get(job.receipt).status,"accepted");
  assert.equal(blocked,2);
  assert.equal(fs.readdirSync(path.dirname(job.receipt)).filter(f=>f.endsWith(".tmp")).length,0);
});

test("receipt remains claimed after permanent storage failure and cannot be replayed",async t=>{
  const poll=polls(t),sent=[];
  t.after(await start("agy",(_,text)=>sent.push(text),()=>true));
  const job=publish();
  const rename=fs.promises.rename;
  let attempts=0;
  t.mock.method(fs.promises,"rename",async (src,dst)=>{
    if(dst===job.receipt) {
      attempts++;
      throw Object.assign(new Error("disk failure"),{code:"ENOSPC"});
    }
    return rename(src,dst);
  });
  await poll();
  await poll();
  assert.equal(attempts,1);
  assert.equal(get(job.receipt).status,"claim");
  assert.deepEqual(sent,[job.item.body]);
});

test("diagnostics can tell a newly loaded receiver from a stale installation",async t=>{
  polls(t);
  const stop=await start("agy",()=>{},()=>true);
  t.after(stop);
  const beat=get(heartbeat("agy"));
  assert.match(beat.receiverVersion,/^\d+\.\d+\.\d+$/);
});
