import {test} from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {randomUUID} from "node:crypto";

const home=process.cwd();
for(const [name,dir] of Object.entries({
  USERPROFILE:"",HOME:"",LOCALAPPDATA:"local",DSH_HOME:".dsh",
  ANTIGRAVITY_EXECUTABLE_DATA_DIR:"fake-app"
}))assert.equal(process.env[name],path.join(home,dir));
const {apply}=await import("./deepseek/index.mjs");
const {start}=await import("./antigravity/receiver.mjs");
const root=path.join(home,"local","tri-agent","v3");
const read=file=>JSON.parse(fs.readFileSync(file,"utf8"));
const put=(file,value)=>fs.writeFileSync(file,JSON.stringify(value));
const beat=key=>read(path.join(root,key+".json"));
const routes=path.join(root,"routes.json");

function driver(t){
  const pending=new Set(), schedule=global.setTimeout, cancel=global.clearTimeout;
  t.mock.method(global,"setTimeout",(fn,ms,...args)=>{
    if(ms!==750)return schedule(fn,ms,...args);
    pending.add(fn);
    return fn;
  });
  t.mock.method(global,"clearTimeout",id=>{if(!pending.delete(id))cancel(id);});
  return async()=>{
    assert.ok(pending.size);
    for(const fn of [...pending])if(pending.delete(fn))await fn();
  };
}

function job(key="agy"){
  const id=randomUUID().replaceAll("-","").slice(0,10);
  const session=(key==="dsh"?"session-":"")+randomUUID();
  const dest={title:"模拟会话",cwd:home};
  const item={key,instance:beat(key).instance,session,...dest,body:"【Tri-Agent "+id+"-"+key+"】测试"};
  const req={id,until:Date.now()+60000,workers:{[key]:item}};
  const src=path.join(root,"pending",id+".json");
  const rc=path.join(root,"receipts",id+"-"+key+".json");
  put(routes,{[key]:{[session]:dest}});
  put(src,req);
  return {req,item,src,rc};
}

function host(t,resolveAgent,flush=()=>true){
  return {
    agents:{},sessionController:{resolveAgent},sessions:{flush},
    effect:async fn=>t.after(await fn())
  };
}

test("DeepSeek advertises only callable services and recovers on repair",async t=>{
  const poll=driver(t), calls=[];
  const ctx=host(t,null);
  await apply(ctx);
  assert.equal(beat("dsh").available,false);
  const task=job("dsh");
  ctx.sessionController.resolveAgent=id=>({
    agent:{id,status:"idle",session:{},followup:()=>calls.push(id)}
  });
  ctx.sessions.flush={};
  await poll();
  assert.equal(beat("dsh").available,false);
  assert.equal(fs.existsSync(task.rc),false);
  assert.deepEqual(calls,[]);
  ctx.sessions.flush=()=>true;
  await poll();
  assert.equal(beat("dsh").available,true);
  assert.equal(read(task.rc).status,"accepted");
  assert.deepEqual(calls,[task.item.session]);
});

test("incomplete DeepSeek agents refuse before any side effect",async t=>{
  const poll=driver(t), calls=[];
  let missing;
  await apply(host(t,id=>{
    const agent={id,status:"idle",session:{},followup:()=>calls.push(id)};
    delete agent[missing];
    return {agent};
  }));
  for(missing of ["session","followup"]){
    const task=job("dsh");
    await poll();
    assert.equal(read(task.rc).status,"failed");
    assert.equal(read(task.rc).reason,"not_loaded");
    assert.deepEqual(calls,[]);
  }
});

test("DeepSeek cannot confirm a different session after asynchronous host work",async t=>{
  const poll=driver(t), original={}, writes=[];
  let mode, agent, calls=0;
  await apply(host(t,id=>{
    agent={id,status:"idle",session:original,async followup(){
      calls++;
      await Promise.resolve();
      if(mode==="followup")this.session={};
    }};
    return {agent};
  },async session=>{
    writes.push(session);
    if(mode==="flush")agent.id="session-"+randomUUID();
    return true;
  }));
  for(mode of ["followup","flush"]){
    const task=job("dsh");
    await poll();
    assert.equal(read(task.rc).status,"unconfirmed");
    assert.equal(read(task.rc).reason,"no_ack");
    await poll();
  }
  assert.equal(calls,2);
  assert.equal(writes.length,1);
  assert.equal(writes[0],original);
});

test("reject damaged message text without losing genuine Unicode",async t=>{
  const poll=driver(t), sent=[];
  t.after(await start("agy",(_,text)=>sent.push(text),()=>true));
  for(const malformed of ["bytes","surrogate","blank","title","cwd"]){
    const {req,item,src,rc}=job();
    if(malformed==="bytes"){
      const data=fs.readFileSync(src);
      data[data.indexOf("测试")]=255;
      fs.writeFileSync(src,data);
    }else{
      if(malformed==="surrogate")item.body+="\ud800";
      if(malformed==="blank")item.body=item.body.replace("测试","   ");
      if(["title","cwd"].includes(malformed)){
        item[malformed]+="\udfff";
        put(routes,{agy:{[item.session]:{cwd:item.cwd,title:item.title}}});
      }
      put(src,req);
    }
    await poll();
    assert.equal(fs.existsSync(rc),false,malformed);
    assert.deepEqual(sent,[]);
  }
  const ok=job();
  ok.item.body+=" 🧪 \ufffd";
  put(ok.src,ok.req);
  await poll();
  assert.deepEqual(sent,[ok.item.body]);
});

test("a pending record replaced after inspection must pass a fresh poll",async t=>{
  const poll=driver(t), sent=[];
  t.after(await start("agy",(_,text)=>sent.push(text),()=>true));
  const {src,item,req,rc}=job();
  const inspect=fs.promises.lstat;
  let swapped=false;
  t.mock.method(fs.promises,"lstat",async (file,...args)=>{
    const info=await inspect(file,...args);
    if(file===src && !swapped){
      swapped=true;
      item.body=item.body.replace("测试","替换");
      put(src+".new",req);
      fs.renameSync(src+".new",src);
    }
    return info;
  });
  await poll();
  assert.equal(swapped,true);
  assert.equal(fs.existsSync(rc),false);
  assert.deepEqual(sent,[]);
  await poll();
  assert.deepEqual(sent,[item.body]);
});

test("an append during a partial read cannot extend its byte budget",async t=>{
  const poll=driver(t), sent=[];
  t.after(await start("agy",(_,text)=>sent.push(text),()=>true));
  const {src,req,item,rc}=job(), size=fs.statSync(src).size;
  const open=fs.promises.open;
  let total=0;
  t.mock.method(fs.promises,"open",async (file,...args)=>{
    const handle=await open(file,...args);
    if(file===src && !total){
      const read=handle.read.bind(handle);
      handle.read=async (buf,offset,length)=>{
        const chunk=await read(buf,offset,Math.min(length,64));
        if(!total)fs.appendFileSync(src," ".repeat(64000));
        total+=chunk.bytesRead;
        return chunk;
      };
    }
    return handle;
  });
  await poll();
  assert.equal(total,size);
  assert.equal(fs.existsSync(rc),false);
  put(src,req);
  await poll();
  assert.deepEqual(sent,[item.body]);
});

for(const stage of ["resolve","after","retry","removed"]){
  test("a lost claim cannot be overwritten or replayed: "+stage,async t=>{
    const poll=driver(t), calls=[];
    let task,replacement;
    function replace(){
      if(stage==="removed"){
        fs.unlinkSync(task.rc);
      }else{
        replacement={...read(task.rc),instance:randomUUID(),status:"accepted"};
        put(task.rc,replacement);
      }
    }
    await apply(host(t,id=>{
      if(stage==="resolve")replace();
      return {agent:{id,status:"idle",session:{},followup(){
        calls.push(id);
        if(stage==="after" || stage==="removed")replace();
      }}};
    }));
    task=job("dsh");
    const rename=fs.promises.rename;
    t.mock.method(fs.promises,"rename",async (from,to)=>{
      if(stage==="retry" && to===task.rc && !replacement){
        replace();
        throw Object.assign(Error(),{code:"EPERM"});
      }
      return rename(from,to);
    });
    for(let i=0;i<2;i++){
      await poll();
      assert.deepEqual(calls,stage==="resolve"?[]:[task.item.session]);
      if(stage==="removed")assert.equal(fs.existsSync(task.rc),false);
      else assert.deepEqual(read(task.rc),replacement);
      assert.equal(fs.readdirSync(path.dirname(task.rc)).some(n=>n.endsWith(".tmp")),false);
    }
  });
}

test("a short deadline can run before a long call earlier in directory order",async t=>{
  const poll=driver(t), sent=[];
  let clock=Date.now(), slow;
  t.mock.method(Date,"now",()=>clock);
  t.after(await start("agy",id=>{
    sent.push(id);
    if(id===slow.item.session)clock+=20000;
  },()=>true));
  slow=job();
  const urgent=job(), next=job();
  urgent.req.until=clock+10000;
  put(urgent.src,urgent.req);
  const auth={agy:{}};
  for(const {item} of [slow,urgent,next]){
    auth.agy[item.session]={title:item.title,cwd:home};
  }
  put(routes,auth);
  const list=fs.promises.readdir;
  t.mock.method(fs.promises,"readdir",async (dir,...args)=>
    dir===path.dirname(slow.src)?[slow,next,urgent].map(j=>path.basename(j.src)):list(dir,...args)
  );
  await poll();
  assert.deepEqual(sent,[urgent.item.session,slow.item.session,next.item.session]);
});

test("bounded lookahead isolates bad records and skips a withdrawn neighbor",async t=>{
  const poll=driver(t), sent=[], jobs=[];
  let opened=0,first;
  t.after(await start("agy",id=>{
    if(!sent.length){
      first=opened;
      fs.unlinkSync(jobs[1].src);
    }
    sent.push(id);
  },()=>true));
  const auth={agy:{}}, until=Date.now()+60000;
  for(let i=0;i<34;i++){
    const task=job();
    jobs.push(task);
    task.req.until=until;
    put(task.src,task.req);
    auth.agy[task.item.session]={title:task.item.title,cwd:home};
  }
  put(routes,auth);
  fs.writeFileSync(jobs[2].src,"{");
  const dir=path.dirname(jobs[0].src), open=fs.promises.open;
  t.mock.method(fs.promises,"readdir",async ()=>jobs.map(j=>path.basename(j.src)));
  t.mock.method(fs.promises,"open",async (file,...args)=>{
    if(path.dirname(file)===dir)opened++;
    return open(file,...args);
  });
  await poll();
  assert.ok(first<jobs.length);
  assert.deepEqual(sent,jobs.filter((_,i)=>i!==1 && i!==2).map(j=>j.item.session));
  assert.equal(fs.existsSync(jobs[1].rc),false);
});

test("a slow initial probe cannot reclaim a later receiver's heartbeat",async t=>{
  const poll=driver(t), entered=Promise.withResolvers(), release=Promise.withResolvers(), sent=[];
  const older=start("agy",()=>sent.push("old"),()=>{
    entered.resolve();
    return release.promise;
  });
  await entered.promise;
  t.after(await start("agy",()=>sent.push("new"),()=>true));
  const current=beat("agy");
  const task=job();
  release.resolve(true);
  const stopOld=await older;
  t.after(stopOld);
  assert.deepEqual(beat("agy"),current);
  await stopOld();
  assert.deepEqual(beat("agy"),current);
  await poll();
  assert.deepEqual(sent,["new"]);
  assert.equal(read(task.rc).status,"accepted");
});

test("an unsuccessful replacement leaves the previous receiver live",async t=>{
  const poll=driver(t), sent=[];
  t.after(await start("agy",id=>sent.push(id),()=>true));
  const task=job();
  const rename=fs.promises.rename;
  let fail=true;
  t.mock.method(fs.promises,"rename",async (from,to)=>{
    if(fail && to===path.join(root,"agy.json"))throw Error("storage unavailable");
    return rename(from,to);
  });
  await assert.rejects(start("agy",()=>{},()=>true),/storage unavailable/);
  fail=false;
  const now=Date.now()+5000;
  t.mock.method(Date,"now",()=>now);
  await poll();
  assert.deepEqual(sent,[task.item.session]);
  assert.equal(beat("agy").at,now);
});

test("sidecar checks local helper files before advertising availability",async t=>{
  const poll=driver(t);
  const wrapper=path.join(home,".gemini","antigravity","bin","agentapi.bat");
  const bin=path.join(home,"local","Programs","antigravity","resources","bin","language_server.exe");
  const line='"'+bin+'" agentapi %*\r\n';
  fs.mkdirSync(path.dirname(wrapper),{recursive:true});
  fs.mkdirSync(bin,{recursive:true});
  fs.writeFileSync(wrapper,line);
  const previous=process.listeners("SIGTERM");
  await import("./antigravity/sidecar.mjs");
  const stop=process.listeners("SIGTERM").find(fn=>!previous.includes(fn));
  t.after(async()=>{
    process.off("SIGTERM",stop);
    process.off("SIGINT",stop);
    await stop();
  });
  assert.equal(beat("agy").available,false,"directory instead of file");
  fs.rmdirSync(bin);
  fs.writeFileSync(bin,"");
  await poll();
  assert.equal(beat("agy").available,false,"empty file");
  fs.writeFileSync(bin,"mock only");
  for(const file of [bin,wrapper]){
    fs.linkSync(file,file+".link");
    await poll();
    assert.equal(beat("agy").available,false,"multiply linked helper");
    fs.unlinkSync(file+".link");
  }
  for(const content of ["x".repeat(65536)+"\n"+line,Buffer.concat([Buffer.from([255,10]),Buffer.from(line)]),line+"other"]){
    fs.writeFileSync(wrapper,content);
    await poll();
    assert.equal(beat("agy").available,false,"unexpected wrapper");
  }
  fs.writeFileSync(wrapper,"@echo off\r\n"+line);
  await poll();
  assert.equal(beat("agy").available,true);
  const resolve=fs.realpathSync.native;
  t.mock.method(fs.realpathSync,"native",file=>file===bin?path.join(home,"redirected"):resolve(file));
  await poll();
  assert.equal(beat("agy").available,false,"redirected binary");
});
