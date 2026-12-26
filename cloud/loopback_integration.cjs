#!/usr/bin/env node
'use strict';
// Starts planner, executor and auditor as independent processes on 127.0.0.1.
// It validates the protocol only and does not impersonate any model provider.
const {spawn}=require('node:child_process');
const readline=require('node:readline');
const path=require('node:path');
const roles=['planner','executor','auditor'];
const children=[];
function ensure(value,message){if(!value)throw Error(message);}
function start(role){
  return new Promise((resolve,reject)=>{
    const child=spawn(process.execPath,[path.join(__dirname,'loopback_role.cjs'),role],
      {stdio:['ignore','pipe','inherit'],env:{PATH:process.env.PATH},shell:false});
    children.push(child);
    child.once('error',reject);
    child.once('exit',code=>code!==null&&reject(Error(role+' exited '+code)));
    const lines=readline.createInterface({input:child.stdout});
    lines.once('line',line=>{
      try{
        const ready=JSON.parse(line);
        ensure(ready.ready&&ready.role===role&&ready.host==='127.0.0.1'&&ready.keyless,'invalid ready record');
        resolve({role,url:'http://127.0.0.1:'+ready.port+'/run'});
      }catch(error){reject(error);}
    });
  });
}
async function post(endpoint,body,expected=200){
  const response=await fetch(endpoint,{method:'POST',redirect:'error',headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body),signal:AbortSignal.timeout(60000)});
  ensure(response.status===expected,'unexpected HTTP '+response.status);
  return response.json();
}
async function main(){
  const endpoints=Object.fromEntries((await Promise.all(roles.map(start))).map(x=>[x.role,x.url]));
  const proposal=await post(endpoints.planner,{});
  ensure(proposal.experiment?.trainer==='fixed','planner escaped fixed trainer');
  const execution=await post(endpoints.executor,proposal);
  ensure(execution.taskId===proposal.taskId,'executor changed task id');
  const badDigest={...execution,checkpointSha256:'0'.repeat(64)};
  const digestRejection=await post(endpoints.auditor,
    {protocol:proposal.protocol,expectedTaskId:proposal.taskId,execution:badDigest},400);
  ensure(digestRejection.error==='checkpoint digest mismatch','auditor accepted bad digest');
  const taskRejection=await post(endpoints.auditor,
    {protocol:proposal.protocol,expectedTaskId:crypto.randomUUID(),execution},400);
  ensure(taskRejection.error==='task id mismatch','auditor accepted bad task id');
  const review=await post(endpoints.auditor,
    {protocol:proposal.protocol,expectedTaskId:proposal.taskId,execution});
  ensure(review.independent&&review.taskId===proposal.taskId&&
    review.checkpointSha256===execution.checkpointSha256,'invalid audit receipt');
  console.log(JSON.stringify({keyless:true,transport:'127.0.0.1',processes:roles,
    protocol:proposal.protocol,taskId:proposal.taskId,checkpointSha256:review.checkpointSha256,
    independent:review.independent,testCount:review.testCount,accuracyPct:review.accuracyPct,
    negativeTests:['task-id','sha256'],modelSessions:false}));
}
const crypto=require('node:crypto');
main().catch(error=>{console.error(error.message);process.exitCode=1;}).finally(()=>{
  for(const child of children)if(child.exitCode===null)child.kill();
});
