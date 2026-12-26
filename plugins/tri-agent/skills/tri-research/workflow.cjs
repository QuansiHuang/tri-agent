'use strict';
// io is deliberately small; the offline test replaces the filesystem and the
// desktop transport, but exercises the same coordinator as the native CLI.
const {init,plan,request,summary,resultTable,step,check,owners,outputs,stages}=require('./engine.cjs');

function workflow(io) {
  const dir=s=>'research_runs/'+s.id+'/r'+s.round+'/';
  const hashes=(s,files)=>Object.fromEntries(files.map(f=>[f,io.hash(dir(s)+f)]));
  const trainer=s=>io.digest(JSON.stringify(hashes(s,['train.py','settings.json','protocol.json'])));
  function create(id,goal,brief) {
    const s=init(id,goal);
    check(typeof brief==='string'&&brief.trim()&&brief.length<=32000,'简报为空或太长');
    io.newRound(dir(s));
    io.write(dir(s)+'brief.md',brief);
    s.frozen=hashes(s,['brief.md']);
    return s;
  }
  function verify(s){
    for(const [f,digest] of Object.entries(s.frozen)){
      check(io.hash(dir(s)+f)===digest,'已审核文件变化 '+f);
    }
  }
  function inspect(s){
    verify(s);
    const out={id:s.id,phase:s.phase,mode:s.mode,round:s.round,version:s.version,
      folder:dir(s),summary:summary(s),pending:s.pending};
    if(s.mode==='ready'&&owners[s.phase])out.plan=plan(s);
    if(s.mode==='review'&&s.phase==='build')out.trainer=trainer(s);
    if(stages.includes(s.phase)&&['ready','running','failed','scoring'].includes(s.mode)){
      out.request=request(s);
      if(s.mode==='scoring')out.checkpoint=s.checkpoint;
    }
    return out;
  }
  function sent(s,project,receipt){
    const key=owners[s.phase], w=receipt.workers?.[key];
    check(receipt.published===true&&w&&io.sameRoot(w.root),'未派发或回执的工作区不符');
    const next=step(s,{type:'sent',version:s.version,job:receipt.id,owner:key});
    next.project=project;
    next.sessions={...s.sessions,[key]:w.session};
    next.expected=plan(s)[key].outputs;
    return next;
  }
  function dispatch(s,project){
    verify(s);
    check(project&&(!s.project||project===s.project),'项目绑定变更');
    const spec=plan(s),key=owners[s.phase];
    const target=io.preflight(project,spec);
    check(io.sameRoot(target.cwd)&&(!s.sessions?.[key]||s.sessions[key]===target.session),
      '目标工作区或会话不符');
    // Submit the exact checked session, never re-resolve a mutable project alias.
    const row={cwd:target.cwd,title:target.title,session:target.session};
    const result=io.send({[key]:{...spec[key],...row}});
    check(result.workers?.[key]?.session===target.session,'派发会话变化，请核查回执');
    return sent(s,project,result);
  }
  function receive(s){
    check(s.mode==='waiting','没有等待中的任务');
    const record=io.status(s.pending);
    const key=owners[s.phase], w=record.workers?.[key];
    check(w&&record.id===s.pending&&w.session===s.sessions[key]&&io.sameRoot(w.root),'回执身份不符');
    check(record.ok===true&&w.status==='received'&&w.delivery==='accepted',
      '尚无有效回执，核实原会话，勿重发 '+w.delivery+'/'+w.status);
    verify(s);
    for(const f of s.expected){
      check(w.artifacts?.[f]===io.hash(f),'交付摘要不符 '+f);
    }
    const next=step(s,{type:'received',version:s.version,owner:key,job:record.id,ok:true});
    next.frozen={...s.frozen,...hashes(s,outputs[s.phase])};
    delete next.expected;
    return next;
  }
  function decide(s,e){
    check(['review','score','stop','retry','pause','resume','recover'].includes(e.type),'本接口只接受审核、评分、停止或失败重试');
    check(e.version===s.version,'过期决定');
    verify(s);
    if(e.type==='recover'){
      check(s.mode==='waiting'&&s.pending===e.job,'并非当前在途任务');
      const rec=io.status(s.pending), worker=rec.workers?.[owners[s.phase]];
      check(rec.id===s.pending&&rec.ok===false&&worker&&worker.session===s.sessions[owners[s.phase]]
        &&io.sameRoot(worker.root)&&(
          ['failed','no_ack'].includes(worker.delivery)||
          ['expired','blocked','missing_output','changed_after_receipt','late'].includes(worker.status)),
        '无法确认失败终态，不允许重派');
    }
    if(e.type==='score'){
      const run=dir(s)+'runs/'+request(s).id+'/';
      check(io.hash(run+'checkpoint.bin')===s.checkpoint&&io.hash(run+'selection.json')===s.selection,
        '评分前检查点或选模记录变化');
    }
    const next=step(s,e);
    if(e.type==='recover')delete next.expected;
    if(e.type!=='review')return next;
    if(e.action==='replan'){
      const brief=io.read(dir(s)+'brief.md');
      io.newRound(dir(next));
      io.write(dir(next)+'brief.md',brief);
      next.frozen=hashes(next,['brief.md']);
    }else if(e.action==='revise'){
      for(const f of next.write)delete next.frozen[f];
    }else if(s.phase==='design'){
      io.json(dir(s)+'protocol.json',next.protocol);
      Object.assign(next.frozen,hashes(next,['protocol.json']));
    }else if(s.phase==='build'){
      check(e.trainer===trainer(s),'提交审核的代码摘要不符');
      const settings=JSON.parse(io.read(dir(s)+'settings.json'));
      check(settings&&typeof settings==='object'&&!Array.isArray(settings),'训练配置无效');
    }else if(s.phase==='formal'){
      io.json(dir(s)+'ledger.json',{results:s.results,summary:summary(s)});
      io.write(dir(s)+'results.csv',resultTable(s));
      Object.assign(next.frozen,hashes(next,['ledger.json','results.csv']));
    }
    return next;
  }
  function launch(s,id,save){
    verify(s);
    const q=request(s);
    const running=step(s,{type:'launch',version:s.version,id,trainer:trainer(s)});
    const folder=dir(s),run=folder+'runs/'+q.id+'/';
    io.newRound(run);
    io.json(run+'request.json',q);
    save(running); // durable before spawn; never relaunch when outcome is unknown
    const result=io.train(folder,q);
    check(Number.isInteger(result.code),'训练退出状态未知，请核实进程和日志');
    io.json(run+'exit.json',{id,code:result.code});
    return collect(running);
  }
  function collect(s) {
    check(s.mode==='running','没有待核实的训练');
    verify(s);
    const q=request(s),run=dir(s)+'runs/'+q.id+'/';
    const exit=JSON.parse(io.read(run+'exit.json'));
    check(exit.id===q.id&&Number.isInteger(exit.code),'终态与任务不匹配');
    check(JSON.stringify(JSON.parse(io.read(run+'request.json')))===JSON.stringify(q),'请求已改变');
    const e={type:'exit',version:s.version,id:q.id,code:exit.code};
    if(exit.code===0){
      const r=JSON.parse(io.read(run+'selection.json'));
      check(r.id===q.id&&r.seed===q.seed&&r.split===q.split&&typeof r.evidence==='string'&&r.evidence.trim(),
        '选模依据或任务标识不符');
      e.selectedOn=r.selectedOn;
      e.checkpoint=io.hash(run+'checkpoint.bin');
    }
    const next=step(s,e);
    if(exit.code===0) next.selection=io.hash(run+'selection.json');
    return next;
  }
  return {create,inspect,dispatch,receive,decide,launch,collect,verify};
}
module.exports=workflow;
