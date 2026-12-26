// Desktop-owned, local-only receiver. No network listener, browser, keyboard, or clipboard.
import {promises as fs} from "node:fs";
import path from "node:path";
import {randomUUID} from "node:crypto";
const base=path.resolve(process.env.LOCALAPPDATA,"tri-agent","v3");
const validId=/^[0-9a-f]{10}$/;
const validSession=/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;

async function load(file) {
  const st=await fs.lstat(file);
  if(!st.isFile() || st.isSymbolicLink() || st.size>64000 || st.nlink!==1) throw Error("invalid_record");
  return JSON.parse(await fs.readFile(file,"utf8"));
}
async function write(file,obj){
  const tmp=file+"."+randomUUID()+".tmp";
  await fs.writeFile(tmp,JSON.stringify(obj),{flag:"wx"});
  try { await fs.rename(tmp,file); } finally { await fs.rm(tmp,{force:true}); }
}
function valid(key,sid){
  return typeof sid==="string" && (key==="dsh" ? sid.startsWith("session-") && validSession.test(sid.slice(8)) : validSession.test(sid));
}
export async function start(key,send,health){
  if(!["agy","dsh"].includes(key)) throw Error("invalid_target");
  const pending=path.join(base,"pending"), receipts=path.join(base,"receipts");
  for(const folder of [base,pending,receipts]){
    await fs.mkdir(folder,{recursive:true});
    if((await fs.lstat(folder)).isSymbolicLink()) throw Error("bad_root");
  }
  let stopped=false, timer, last=0, running=false;
  const instance=randomUUID();
  async function processOne(id){
    const file=path.join(pending,id+".json");
    const req=await load(file);
    const item=req.workers?.[key];
    if(!item || req.id!==id || !valid(key,item.session) || item.instance!==instance) return;
    const rc=path.join(receipts,id+"-"+key+".json");
    try{await fs.access(rc);return;}catch(e){if(e.code!=="ENOENT")throw e;}
    const started=Date.now();
    if(!Number.isSafeInteger(req.until) || req.until<=started || req.until-started>120000) return;
    if(typeof item.body!=="string" || !item.body.startsWith("【Tri-Agent "+id+"-"+key+"】") ||
       item.body.length>7500 || /[\x00-\x1f]/.test(item.body)) return;
    const auth=await load(path.join(base,"routes.json"));
    const dest=auth[key]?.[item.session];
    if(!dest || dest.cwd!==item.cwd || dest.title!==item.title) return;
    if(stopped || Date.now()>=req.until) return;
    const record={id,key,instance,session:item.session,started,status:"claim"};
    // Exclusive create before any action. Failure or crash never replays a prompt.
    try{await fs.writeFile(rc,JSON.stringify(record),{flag:"wx"});}
    catch(e){if(e.code==="EEXIST")return;throw e;}
    try{
      if(stopped || Date.now()>=req.until) throw Error("expired");
      await send(item.session,item.body);
      record.status="accepted";
    }catch(err){
      record.status=["expired","busy","not_loaded","wrong_id","not_available"].includes(err.message) ? "failed" : "unconfirmed";
      record.reason=["expired","busy","not_loaded","no_ack","wrong_id","not_available"].includes(err.message) ? err.message : "send_unconfirmed";
    }
    record.finished=Date.now();
    await write(rc,record);
  }
  async function tick(){
    if(stopped || running)return;
    running=true;
    try{
      if(Date.now()-last>4000){
        const available=await health();
        await write(path.join(base,key+".json"),{key,version:3,instance,at:Date.now(),available:!!available});
        last=Date.now();
      }
      for(const name of await fs.readdir(pending)){
        const id=name.slice(0,-5);
        if(stopped)break;
        if(name.endsWith(".json")&&validId.test(id)){
          try{await processOne(id);}catch{ /* Partial/invalid local data never becomes a send. */ }
        }
      }
    }finally{
      running=false;
      if(!stopped)timer=setTimeout(()=>tick().catch(()=>{}),750);
    }
  }
  await tick();
  return ()=>{stopped=true;clearTimeout(timer);};
}
