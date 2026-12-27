// Desktop-owned, local-only receiver. No network listener, browser, keyboard, or clipboard.
import {promises as fs} from "node:fs";
import path from "node:path";
import {randomUUID} from "node:crypto";
const base=path.resolve(process.env.LOCALAPPDATA,"tri-agent","v3");
const validId=/^[0-9a-f]{10}$/;
const validSession=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;

const routesLimit=4*1024*1024;
const receiverVersion="3.2.0";
async function load(file,limit=64000) {
  const st=await fs.lstat(file);
  if(!st.isFile() || st.isSymbolicLink() || st.size>limit || st.nlink!==1) throw Error("invalid_record");
  const bytes=await fs.readFile(file);
  if(bytes.length>limit)throw Error("invalid_record");
  return JSON.parse(bytes.toString("utf8"));
}
async function write(file,obj,retryReceipt=false){
  const tmp=file+"."+randomUUID()+".tmp";
  const handle=await fs.open(tmp,"wx");
  try {
    try { await handle.writeFile(JSON.stringify(obj)); }
    finally { await handle.close(); }
    for(let attempt=0;;attempt++){
      try { await fs.rename(tmp,file); return; }
      catch(error){
        // Windows readers can momentarily hold the claim without delete sharing.
        // Retry only this rename. Never invoke the desktop action a second time.
        if(!retryReceipt || attempt>=5 || !["EPERM","EBUSY","EACCES"].includes(error.code))throw error;
        await new Promise(resolve=>setTimeout(resolve,15*(2**attempt)));
      }
    }
  } finally { await fs.rm(tmp,{force:true}); }
}
function valid(key,sid){
  return typeof sid==="string" && (key==="dsh" ? sid.startsWith("session-") && validSession.test(sid.slice(8)) : validSession.test(sid));
}
function validTarget(key,item){
  if(item.key!==undefined && item.key!==key)return false;
  if(typeof item.title!=="string" || !item.title.trim())return false;
  const cwd=item.cwd;
  if(typeof cwd!=="string" || !path.isAbsolute(cwd) || /[\x00-\x1f]/.test(cwd))return false;
  if(process.platform==="win32" && !/^(?:[a-z]:|[\\/]{2})/i.test(cwd))return false;
  const full=path.resolve(cwd);
  return full!==path.parse(full).root;
}
// A timed-out host promise may still settle. The caller must close any send guard.
async function bounded(value,ms){
  let timer;
  try{
    const timeout=new Promise((_,reject)=>{
      timer=setTimeout(()=>reject(Error("no_ack")),ms);
    });
    return await Promise.race([value,timeout]);
  }finally{clearTimeout(timer);}
}

// Serialise lifecycle writes when desktop effects overlap in one host.
let heartbeats=Promise.resolve();
export async function start(key,send,health){
  if(!["agy","dsh"].includes(key)) throw Error("invalid_target");
  const pending=path.join(base,"pending"), receipts=path.join(base,"receipts");
  for(const folder of [base,pending,receipts]){
    await fs.mkdir(folder,{recursive:true});
    if((await fs.lstat(folder)).isSymbolicLink()) throw Error("bad_root");
  }
  let stopped=false, timer, last=0, running=false, available;
  const instance=randomUUID(), beat=path.join(base,key+".json");
  let closing;
  async function ownsHeartbeat(){
    if((await load(beat)).instance===instance)return true;
    stopped=true;
    return false;
  }
  function publish(ready){
    const update=heartbeats.then(async()=>{
      if(available!==undefined && !await ownsHeartbeat())return;
      if(ready && stopped)return;
      await write(beat,{key,version:3,routesLimit,receiverVersion,instance,at:Date.now(),available:ready});
      available=ready;
      last=Date.now();
    });
    heartbeats=update.catch(()=>{});
    return update;
  }
  async function probe(){
    try{return (await bounded(health(),3000))===true;}catch{return false;}
  }
  async function routed(item){
    const auth=await load(path.join(base,"routes.json"),routesLimit);
    const dest=auth[key]?.[item.session];
    return dest && dest.cwd===item.cwd && dest.title===item.title;
  }
  async function processOne(id){
    const file=path.join(pending,id+".json");
    const req=await load(file);
    const item=req.workers?.[key];
    if(!item || req.id!==id || !valid(key,item.session) || item.instance!==instance || !validTarget(key,item)) return;
    const rc=path.join(receipts,id+"-"+key+".json");
    try{await fs.access(rc);return;}catch(e){if(e.code!=="ENOENT")throw e;}
    const started=Date.now();
    if(!Number.isSafeInteger(req.until) || req.until<=started || req.until-started>120000) return;
    if(typeof item.body!=="string" || !item.body.startsWith("【Tri-Agent "+id+"-"+key+"】") ||
       item.body.length>7500 || /[\x00-\x1f]/.test(item.body)) return;
    if(!await routed(item))return;
    if(stopped || Date.now()>=req.until) return;
    const record={id,key,instance,session:item.session,started,status:"claim"};
    // Exclusive create before any action. Failure or crash never replays a prompt.
    try{await fs.writeFile(rc,JSON.stringify(record),{flag:"wx"});}
    catch(e){if(e.code==="EEXIST")return;throw e;}
    // The dispatcher may withdraw a pending file while the host loads a session.
    let open=true;
    async function assertCurrent(){
      if(!open || Date.now()>=req.until)throw Error("expired");
      try{
        if(stopped || !await probe() || !await ownsHeartbeat() || !await routed(item))throw Error();
        const current=await load(file);
        const target=current.workers?.[key];
        if(current.id!==id || current.until!==req.until || !target ||
           ["key","session","instance","cwd","title","body"].some(k=>target[k]!==item[k]))throw Error();
      }catch{throw Error("not_available");}
      if(!open || stopped)throw Error("not_available");
      if(Date.now()>=req.until)throw Error("expired");
    }
    try{
      await assertCurrent();
      const remaining=Math.min(30000,req.until-Date.now());
      if(remaining<=0)throw Error("expired");
      await bounded(send(item.session,item.body,assertCurrent),remaining);
      record.status="accepted";
    }catch(err){
      const reason=err?.message;
      const refused=["expired","busy","not_loaded","wrong_id","not_available"].includes(reason);
      record.status=refused ? "failed" : "unconfirmed";
      record.reason=refused || reason==="no_ack" ? reason : "send_unconfirmed";
    }finally{
      open=false;
    }
    record.finished=Date.now();
    await write(rc,record,true);
  }
  async function drain(){
    running=true;
    try{
      for(const name of await fs.readdir(pending)){
        const id=name.slice(0,-5);
        if(stopped || !available)break;
        if(name.endsWith(".json")&&validId.test(id)){
          try{await processOne(id);}catch{ /* Invalid local data never becomes a send. */ }
        }
      }
    }finally{running=false;}
  }
  async function tick(initial=false){
    if(stopped)return;
    try{
      const ready=await probe();
      if(stopped)return;
      if(ready!==available || Date.now()-last>4000)await publish(ready);
      else if(!await ownsHeartbeat())return;
      // Return the drain promise without awaiting it here. Heartbeats continue
      // during a long host call, but there is only ever one queue reader.
      if(!initial && ready && !stopped && !running)return drain();
    }finally{
      if(!stopped && available!==undefined)timer=setTimeout(()=>tick().catch(()=>{}),750);
    }
  }
  await tick(true);
  return ()=>{
    stopped=true;
    clearTimeout(timer);
    // Keep the last heartbeat's natural expiry as a fallback on filesystem failure.
    return closing??=publish(false).catch(()=>{});
  };
}
