'use strict';
// Durable, keyless handoff envelopes for official web/CLI sessions. Imported
// files are untrusted data: this module never executes their payload and a
// manual import can never authorize training, writing, or deployment.
const crypto=require('node:crypto');
const fs=require('node:fs');
const {check,owners}=require('./engine.cjs');
const schema='tri-agent-session-relay/v1';
const sha=x=>crypto.createHash('sha256').update(x).digest('hex');
const stable=x=>JSON.stringify(x,(_,v)=>v&&typeof v==='object'&&!Array.isArray(v)?
  Object.fromEntries(Object.entries(v).sort(([a],[b])=>a<b?-1:a>b?1:0)):v);
function target(s){
  if(s.mode==='ready'&&owners[s.phase])return {role:owners[s.phase]==='agy'?'gemini':'deepseek',stage:s.phase};
  if(s.mode==='review'||s.mode==='scoring')return {role:'codex',stage:s.phase+'_audit'};
  check(false,'当前阶段没有可导出的会话任务');
}
function upstream(s){
  const out={id:s.id,phase:s.phase,mode:s.mode,round:s.round,version:s.version,summary:s.summary||{},stateDigest:s.stateDigest};
  for(const k of ['pending','trainer','request','checkpoint'])if(s[k]!==undefined)out[k]=s[k];
  return out;
}
function bounded(value,depth=0){
  check(depth<=8,'回复嵌套过深');
  if(value===null||['string','boolean'].includes(typeof value))return;
  if(typeof value==='number'){check(Number.isFinite(value),'回复含非有限数值');return;}
  check(typeof value==='object','回复含不支持的类型');
  const values=Array.isArray(value)?value:Object.values(value);
  check(values.length<=200,'回复项目过多');
  values.forEach(x=>bounded(x,depth+1));
}
function exact(x,keys){
  check(x&&typeof x==='object'&&!Array.isArray(x)&&
    JSON.stringify(Object.keys(x).sort())===JSON.stringify([...keys].sort()),'会话回复字段不匹配');
}
function make(s,challenge=crypto.randomBytes(16).toString('hex')){
  check(/^[0-9a-f]{32}$/.test(challenge),'挑战码不符');
  const {role,stage}=target(s),up=upstream(s),upstreamSha256=sha(stable(up));
  const relayId=[s.id,'v'+s.version,role,stage].join('-');
  const binding={schema,relayId,role,stage,challenge,upstreamSha256};
  // Do not include file contents or free-form user instructions in the envelope.
  const task=role==='gemini'?'Propose two falsifiable routes and a fixed protocol.':
    role==='codex'?'Audit evidence, list blockers and limitations.':
    stage==='build'?'Describe implementation, safeguards and training settings.':
    'Draft main-text claims tied to verified evidence only.';
  return {...binding,task,upstream:up,replyTemplate:{...binding,payload:{text:''}}};
}
const blocked={verified:false,deploymentAllowed:false};
function validate(req,reply){
  exact(reply,Object.keys(req.replyTemplate));
  for(const k of ['schema','relayId','role','stage','challenge','upstreamSha256'])
    check(reply[k]===req[k],'会话回复不匹配 '+k);
  bounded(reply);
  check(reply.payload&&typeof reply.payload.text==='string'&&reply.payload.text.trim(),'回复内容为空');
}
function service(s,safe){
  const key=make(s).relayId;
  const base='.tri-agent/research/'+s.id+'/relay/'+key+'/';
  const request=()=>safe(base+'request.json'),receipt=()=>safe(base+'receipt.json');
  const read=file=>{
    check(fs.statSync(file).size<=131072,'文件过大');
    return JSON.parse(fs.readFileSync(file,'utf8').replace(/^\uFEFF/,''));
  };
  const write=(file,value)=>{
    const data=JSON.stringify(value)+'\n';
    check(Buffer.byteLength(data)<=131072,'文件过大');
    fs.writeFileSync(file,data,{flag:'wx',mode:0o600});
  };
  function current(){
    const saved=read(request());
    check(typeof saved.challenge==='string','缺少挑战码');
    const expected=make(s,saved.challenge);
    check(JSON.stringify(saved)===JSON.stringify(expected),'请求或上游状态已改变');
    return expected;
  }
  function status(id=key){
    check(id===key,'只查询当前阶段的接力编号');
    const req=current(),done=fs.existsSync(receipt());
    if(done)validate(req,read(receipt()).reply);
    return {relayId:key,status:done?'blocked_unverified':'awaiting_reply',...blocked};
  }
  function exportRequest(){
    fs.mkdirSync(safe(base),{recursive:true,mode:0o700});
    if(!fs.existsSync(request()))write(request(),make(s));
    return {...current(),...status()};
  }
  function importReply(file){
    const req=current();
    check(!fs.existsSync(receipt()),'拒绝重放会话回复');
    const reply=read(file);
    validate(req,reply);
    write(receipt(),{status:'blocked_unverified',...blocked,reply});
    return status();
  }
  return {exportRequest,importReply,status};
}
module.exports={service,make,validate};
