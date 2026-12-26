#!/usr/bin/env node
'use strict';
// Keyless protocol fixture. These are three local processes, not model sessions.
const http=require('node:http');
const crypto=require('node:crypto');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {spawnSync}=require('node:child_process');
const evaluate=require('./score.cjs');
const role=process.argv[2];
const sha=value=>crypto.createHash('sha256').update(value).digest('hex');
function ensure(value,message){if(!value)throw Error(message);}
function readBody(request){
  return new Promise((resolve,reject)=>{
    let body='';
    request.setEncoding('utf8');
    request.on('data',chunk=>{
      body+=chunk;
      if(body.length>1024*1024)request.destroy(Error('request too large'));
    });
    request.on('end',()=>{try{resolve(JSON.parse(body||'{}'));}catch(error){reject(error);}});
    request.on('error',reject);
  });
}
function plan(){
  return {protocol:'tri-agent-loopback-v1',taskId:crypto.randomUUID(),
    experiment:{fixture:'synthetic-xor-v1',proposal:'Fit the fixed CPU classifier and evaluate a frozen checkpoint.',
      trainer:'fixed',evaluation:'independent'}};
}
function execute(message){
  ensure(message?.protocol==='tri-agent-loopback-v1','protocol mismatch');
  ensure(/^[0-9a-f-]{36}$/.test(message.taskId),'invalid task id');
  ensure(message.experiment?.fixture==='synthetic-xor-v1'&&message.experiment?.trainer==='fixed',
    'unapproved experiment');
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'tri-agent-fixed-'));
  try{
    const result=spawnSync(process.execPath,[path.join(__dirname,'run.cjs'),'train','fixed'],
      {cwd:folder,encoding:'utf8',timeout:60000,shell:false,env:{PATH:process.env.PATH}});
    ensure(!result.error&&result.status===0,'fixed trainer failed');
    const checkpoint=fs.readFileSync(path.join(folder,'fixed-checkpoint.json'));
    const checkpointSha256=sha(checkpoint);
    ensure(fs.readFileSync(path.join(folder,'fixed-checkpoint.json.sha256'),'utf8')===checkpointSha256,
      'trainer digest mismatch');
    return {protocol:message.protocol,taskId:message.taskId,checkpointSha256,
      checkpoint:checkpoint.toString('base64'),trainer:'fixed'};
  }finally{fs.rmSync(folder,{recursive:true,force:true});}
}
function audit(message){
  const execution=message?.execution;
  ensure(message?.protocol==='tri-agent-loopback-v1'&&execution?.protocol===message.protocol,'protocol mismatch');
  ensure(execution.taskId===message.expectedTaskId,'task id mismatch');
  ensure(execution.trainer==='fixed','trainer mismatch');
  ensure(/^[a-f0-9]{64}$/.test(execution.checkpointSha256),'invalid digest');
  const checkpoint=Buffer.from(execution.checkpoint||'','base64');
  ensure(checkpoint.length>0&&sha(checkpoint)===execution.checkpointSha256,'checkpoint digest mismatch');
  const result=evaluate(JSON.parse(checkpoint.toString('utf8')));
  return {protocol:message.protocol,taskId:execution.taskId,checkpointSha256:execution.checkpointSha256,
    independent:true,...result};
}
ensure(['planner','executor','auditor'].includes(role),'Specify planner, executor or auditor');
const handler=role==='planner'?plan:role==='executor'?execute:audit;
const server=http.createServer(async(request,response)=>{
  try{
    ensure(request.method==='POST'&&request.url==='/run','unsupported request');
    const output=handler(await readBody(request));
    response.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify(output));
  }catch(error){
    response.writeHead(400,{'Content-Type':'application/json'}).end(JSON.stringify({error:error.message}));
  }
});
server.listen(0,'127.0.0.1',()=>{
  const address=server.address();
  console.log(JSON.stringify({ready:true,role,host:address.address,port:address.port,keyless:true}));
});
