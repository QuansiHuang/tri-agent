'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {spawnSync}=require('node:child_process');
const {make}=require('./session-relay.cjs');
const cwd=fs.mkdtempSync(path.join(os.tmpdir(),'tri-relay-'));
function call(command,args=[],fail=false){
  const r=spawnSync(process.execPath,[path.join(__dirname,'research.cjs'),command,'demo',...args],
    {cwd,encoding:'utf8',shell:false,timeout:10000});
  if(r.error)throw r.error;
  assert.equal(r.status,fail?1:0,r.stderr);
  return fail?r.stderr:JSON.parse(r.stdout);
}
try{
  const file=f=>path.join(cwd,f);
  const write=data=>fs.writeFileSync(file('reply.json'),JSON.stringify(data));
  fs.writeFileSync(file('brief.md'),'Synthetic integration test');
  const before=call('init',['brief.md']);
  const req=call('relay-export');
  assert.equal(req.role,'gemini');
  assert.equal(req.status,'awaiting_reply');
  assert.deepEqual(call('relay-export'),req);
  assert.equal(make({...before,phase:'build'}).role,'deepseek');
  assert.equal(make({...before,mode:'review'}).role,'codex');
  const good={...req.replyTemplate,payload:{text:'Synthetic response only'}};
  const refuse=delta=>{
    write({...good,...delta});
    call('relay-import',['reply.json'],true);
  };
  for(const k of ['schema','relayId','role','stage','challenge','upstreamSha256'])refuse({[k]:'wrong'});
  refuse({deploymentAllowed:true});
  refuse({payload:{text:''}});
  refuse({payload:{text:'ok',x:[[[[[[[[[[1]]]]]]]]]]}});
  refuse({payload:{text:'x'.repeat(140000)}});
  write(good);
  const status=call('relay-import',['reply.json']);
  assert.deepEqual(status,{relayId:req.relayId,status:'blocked_unverified',verified:false,deploymentAllowed:false});
  assert.deepEqual(call('relay-status'),status);
  assert.match(call('relay-import',['reply.json'],true),/重放/);
  assert.deepEqual(call('show'),before);
  const state=file('.tri-agent/research/demo/state.json');
  const changed=JSON.parse(fs.readFileSync(state,'utf8'));
  changed.goal='different';
  fs.writeFileSync(state,JSON.stringify(changed));
  assert.match(call('relay-export',[],true),/上游/);
  changed.version++;
  fs.writeFileSync(state,JSON.stringify(changed));
  assert.notEqual(call('relay-export').relayId,req.relayId);
  refuse({});
  console.log('PASS: synthetic relay only, modelSessions=false deploymentAllowed=false');
}finally{fs.rmSync(cwd,{recursive:true,force:true});}
