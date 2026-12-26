'use strict';
// All transport, files, receipts and scores are local test fixtures.
// We fit a tiny linear model on generated samples, never dispatch a real agent.
const {plan,request,summary,resultTable,check}=require('./engine.cjs');
const workflow=require('./workflow.cjs');
const protocol=require('./protocol.example.json');
let guardCount=0,fitCount=0;
function rejects(fn,label) {
  try{fn();}catch(e){if(!e.message.includes(label))throw e;guardCount++;return;}
  throw Error('Expected rejection: '+label);
}
function model(seed,method){
  // Tiny deterministic CPU smoke fit with a disjoint evaluation fixture.
  let w=seed/2000;
  const scale=method==='without_feature'?0.6:1;
  const train=[-3,-2,-1,1,2,3];
  for(let epoch=0;epoch<20;epoch++){
    for(const x of train)w-=0.02*(w*x*scale-Math.sign(x))*x*scale;
  }
  fitCount++;
  return {w};
}
function evaluate(m){
  const test=[-2.6,-1.6,1.4,2.4];
  return 100*test.filter(x=>Math.sign(x*m.w)===Math.sign(x)).length/test.length;
}
const disk=new Map(),events=[];
let receipt,seq=0,fail=true;
const read=f=>{check(disk.has(f),'missing '+f);return disk.get(f);};
const write=(f,v)=>disk.set(f,v);
const json=(f,v)=>write(f,JSON.stringify(v));
// Non-cryptographic test double, never used by the CLI.
const digest=x=>Array.from(x).reduce((n,c)=>(Math.imul(n,31)+c.charCodeAt(0))>>>0,1).toString(16).padStart(64,'0');
const hash=f=>digest(read(f));
const wf=workflow({
  newRound(){},read,write,json,hash,digest,sameRoot:p=>p==='demo',
  preflight(project,spec){
    const k=Object.keys(spec)[0];
    return {session:k,title:k,cwd:'demo'};
  },
  send(spec){
    const key=Object.keys(spec)[0],t=spec[key];
    events.push(key);
    for(const f of t.inputs)read(f);
    for(const f of t.outputs)write(f,f.endsWith('.json')?'{}':'synthetic fixture '+seq);
    const w={session:t.session,root:t.cwd,delivery:'accepted',status:'received',
      artifacts:Object.fromEntries(t.outputs.map(f=>[f,hash(f)]))};
    receipt={published:true,id:String(++seq).padStart(10,'0'),workers:{[key]:w},ok:true};
    return receipt;
  },
  status:()=>receipt,
  train(folder,q){
    if(fail){fail=false;return {code:1};}
    const run=folder+'runs/'+q.id+'/';
    json(run+'checkpoint.bin',model(q.seed,q.method));
    json(run+'selection.json',{...q,selectedOn:'VAL',evidence:'fixed epoch smoke test'});
    return {code:0};
  }
});
let s=wf.create('demo','Synthetic protocol test','No human or project data');
const event=(type,fields)=>({type,version:s.version,...fields});
const approve=fields=>event('review',{action:'approve',evidence:'offline test only',...fields});
function deliver(){
  s=wf.dispatch(s,'demo');
  rejects(()=>wf.dispatch(s,'demo'),'不可派发');
  rejects(()=>wf.decide(s,event('recover',{job:s.pending,idle:true,evidence:'false retry'})),'无法确认');
  receipt.ok=false;
  rejects(()=>wf.receive(s),'尚无有效回执');
  receipt.ok=true;
  s=wf.receive(s);
}
function train(){
  const q=request(s),version=s.version;
  const running=state=>{check(state.version===version+1,'missing durable intent');s=state;};
  s=wf.launch(s,q.id,running);
  if(s.mode==='failed'){
    rejects(()=>wf.decide(s,event('retry',{idle:false,evidence:'busy'})),'未确认');
    s=wf.decide(s,event('retry',{idle:true,evidence:'fixture exited'}));
    check(request(s).id!==q.id,'retry identity');
    return train();
  }
  rejects(()=>wf.launch(s,q.id,running),'审核不符');
  const value=evaluate(JSON.parse(read(wf.inspect(s).folder+'runs/'+q.id+'/checkpoint.bin')));
  const score=event('score',{id:q.id,metric:q.metric,tasks:q.tasks,split:q.split,checkpoint:s.checkpoint,
    value,frozen:true,valOnly:true,independent:true,evidence:'synthetic fixture only'});
  rejects(()=>wf.decide(s,{...score,split:'wrong'}),'不一致');
  rejects(()=>wf.decide(s,{...score,raw:[1]}),'字段不匹配');
  rejects(()=>wf.decide(s,{...score,independent:false}),'未核实');
  rejects(()=>wf.decide(s,{...score,value:NaN}),'百分制');
  if(q.phase==='pilot'){
    const bad=wf.decide(s,{...score,value:0});
    rejects(()=>wf.decide(bad,{...approve(),version:bad.version}),'未达阶段目标');
    const next=wf.decide(bad,{...approve(),action:'replan',version:bad.version});
    check(next.round===2&&next.phase==='design'&&!next.results.pilot.length,'replan failed');
  }
  s=wf.decide(s,score);
  rejects(()=>wf.decide(s,score),'过期');
}
s=wf.decide(s,event('pause',{evidence:'pause fixture'}));
rejects(()=>wf.dispatch(s,'demo'),'不可派发');
s=wf.decide(s,event('resume',{evidence:'resume fixture'}));
check(plan(s).agy.inputs.length===1,'Gemini first');
rejects(()=>request(s),'没有待执行训练');
deliver();
const old=approve({protocol});
rejects(()=>wf.decide(s,approve({protocol:{...protocol,seeds:[1,1,2,3,4]}})),'独立正式种子');
s=wf.decide(s,approve({action:'revise',evidence:'Add a falsification test.'}));
deliver();
rejects(()=>wf.decide(s,old),'过期');
s=wf.decide(s,approve({protocol}));
deliver();
const info=wf.inspect(s),file=info.folder+'train.py',original=read(file);
write(file,'changed');
rejects(()=>wf.decide(s,approve({trainingAuthorized:true,trainer:info.trainer})),'文件变化');
write(file,original);
rejects(()=>wf.decide(s,approve({trainer:info.trainer})),'授权');
s=wf.decide(s,approve({trainingAuthorized:true,trainer:info.trainer}));
train();
s=wf.decide(s,approve());
train();
rejects(()=>wf.decide(s,approve({modules:{feature:{supported:false}}})),'缺少模块');
s=wf.decide(s,approve({modules:{feature:{supported:true,evidence:'simulated gate, not a scientific claim'}}}));
while(s.mode==='ready'&&s.phase==='formal')train();
const metrics=summary(s);
const partial=JSON.parse(JSON.stringify(s));
partial.results.formal.pop();
rejects(()=>resultTable(partial),'尚未齐全');
check(s.results.pilot[0].seed===s.results.ablation[0].seed,'unpaired seed');
check(metrics.formalPass&&s.results.formal.length===15&&metrics.formal.full.sampleSD===0,'formal summary');
const varied=JSON.parse(JSON.stringify(s));
varied.results.formal.filter(r=>r.method==='full').forEach((r,i)=>r.value=81+i);
check(!summary(varied).formalPass&&Math.abs(summary(varied).formal.full.sampleSD-Math.sqrt(2.5))<1e-10,'SD or threshold');
const csv=resultTable(varied).trim().split('\r\n').map(line=>line.split(','));
check(csv.length===4&&csv[0].length===15&&csv.every(row=>row.length===15),'CSV dimensions');
check(csv[1][0]==='full'&&csv[1][6]==='83'&&csv[2][13]==='-17','CSV pairing sign');
check(Math.abs(Number(csv[2][14])-Math.sqrt(2.5))<1e-10,'paired SD');
rejects(()=>wf.decide(s,approve()),'写作授权');
s=wf.decide(s,approve({writingAuthorized:true}));
check(plan(s).dsh.inputs.some(f=>f.endsWith('ledger.json')),'missing ledger');
const csvPath=wf.inspect(s).folder+'results.csv';
check(read(csvPath)===resultTable(s)&&plan(s).dsh.inputs.includes(csvPath),'unverified table');
write(csvPath,'tampered');
rejects(()=>wf.dispatch(s,'demo'),'文件变化');
write(csvPath,resultTable(s));
deliver();
s=wf.decide(s,approve());
check(s.mode==='accepted'&&events.join()==='agy,agy,dsh,dsh'&&fitCount===17,'role order');
const mainEvents=events.slice();
const recovery=wf.create('recover','Synthetic recovery','offline');
const queued=wf.dispatch(recovery,'demo');
receipt.ok=false;
receipt.workers.agy.status='blocked';
const restore={type:'recover',job:queued.pending,version:queued.version,idle:true,evidence:'verified fixture closed'};
rejects(()=>wf.decide(queued,{...restore,idle:false}),'需核实原接单');
const cleared=wf.decide(queued,restore);
check(cleared.mode==='ready'&&!cleared.pending,'recovery failed');

console.log(JSON.stringify({synthetic:true,events:mainEvents,fitCount,guardCount,mode:s.mode}));
