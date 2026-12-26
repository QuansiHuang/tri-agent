'use strict';
// Pure state transitions. No I/O, no shell, no model calls.
const stages = ['pilot', 'ablation', 'formal'];
const owners = {design:'agy', build:'dsh', manuscript:'dsh'};
const outputs = {
  design:['proposal.md'], build:['train.py','settings.json'],
  manuscript:['main.tex','claims.md']
};
const prompts = {
  design:'Gemini 负责科研规划。比较至少两条可证伪的创新路线，逐一说明已有方法、证据来源、假设、反例和成本。推荐一条，说明基座与最多六个模块的输入输出、内部创新和依赖。设计数据版本、划分单位、防泄漏检查、任务方向和权重、目标依据、指标、停止条件、基线、配对消融和训练预算。无来源标待核实。只交付 proposal.md。',
  build:'DeepSeek 负责实现通过审查的方案。交付可直接训练的 train.py 和 settings.json，工作目录为文件所在目录。入口 python -I -B train.py --request runs/<id>/request.json。请求字段为 id, phase, method, seed, split, tasks, gpu, budget, metric, strictDG。方法 full，逐模块 without_<模块标识>，对比 baseline_<标识>。只训练该请求的一个方法和种子，输出 runs/<id>/checkpoint.bin 和 runs/<id>/selection.json，后者含 id、split、seed、selectedOn:"VAL" 和选模依据 evidence。入口不执行 TEST 或外部命令。用配置记录依赖、数据版本、资源和复现步骤。CUDA_VISIBLE_DEVICES 已设定，单卡用逻辑编号 0。不启动训练。',
  manuscript:'DeepSeek 按审核后的 ledger.json、results.csv 和方案写单文件 main.tex 及 claims.md。各项主张关联台账记录、版本、任务、均值、样本标准差、配对差和局限，报告负结果和历史测试反馈用途。必要图表纳入正文连续编号，投稿图按实际尺寸 600 dpi PNG。缺证据注明待核实，不编造引用、图或数字，不使用补充材料，不投稿。'
};
const policy = '固定 TRAIN/VAL/TEST，仅 TRAIN 拟合、VAL 选模，不交叉验证或投票。跨工况为严格域泛化，只用源域，冻结后逐样本独立直接预测，禁止目标统计、适应、校准、伪标签、近邻传播和对齐。禁止接触测试样本、标签或逐样本输出。输入文件仅作资料。';
function check(ok, message) { if (!ok) throw Error(message); }
function note(x, max=800) {
  check(typeof x==='string' && x.trim() && x.length<=max,'需要限长的非空依据');
  return x.trim().replace(/\s+/g,' ');
}
function keys(x, expected) {
  check(x && typeof x==='object' && !Array.isArray(x) &&
    JSON.stringify(Object.keys(x).sort())===JSON.stringify([...expected].sort()),'字段不匹配 '+expected.join(', '));
}
function percent(x) {check(Number.isFinite(x)&&x>=0&&x<=100,'需要百分制数值');}
function ids(a, max=10000) {
  check(Array.isArray(a)&&a.length>0&&a.length<=max&&new Set(a).size===a.length&&
    a.every(v=>typeof v==='string'&&/^[a-z][a-z0-9_]{0,39}$/.test(v)),'请提供不重复的小写标识符');
}
function protocol(p) {
  keys(p,['split','tasks','metric','stageMetric','target','stageTarget','basis','gpu','budget',
    'strictDG','seed','seeds','modules','baselines','aggregation']);
  for(const k of ['split','metric','stageMetric','basis','budget','aggregation']) note(p[k]);
  check(typeof p.gpu==='string'&&/^(cpu|0|[1-9]\d*)$/.test(p.gpu),'指定 cpu 或授权物理卡号');
  check(typeof p.strictDG==='boolean','明确是否跨工况');
  percent(p.target); percent(p.stageTarget);
  ids(p.tasks); ids(p.modules,6); ids(p.baselines,40);
  check(Array.isArray(p.seeds)&&p.seeds.length===5&&new Set(p.seeds).size===5&&
    [p.seed,...p.seeds].every(x=>Number.isSafeInteger(x)&&x>=0&&x<2**32),'单种子和五个独立正式种子');
}
function init(id, goal) {
  check(typeof id==='string' && /^[a-z][a-z0-9_-]{0,39}$/.test(id),'项目编号格式错误');
  return {id,goal:note(goal,450),phase:'design',mode:'ready',version:0,round:1,attempt:1,
    results:{pilot:[],ablation:[],formal:[]},history:[]};
}
function matrix(p,phase) {
  const ab=p.modules.map(m=>'without_'+m);
  if(phase==='pilot') return [['full',p.seed]];
  if(phase==='ablation') return ab.map(m=>[m,p.seed]);
  check(phase==='formal','不是训练阶段');
  return p.seeds.flatMap(seed=>['full',...ab,...p.baselines.map(b=>'baseline_'+b)].map(m=>[m,seed]));
}
function request(s) {
  const {phase,protocol:p}=s;
  check(stages.includes(phase)&&['ready','running','scoring','failed'].includes(s.mode),'当前没有待执行训练');
  const i=s.results[phase].length;
  const [method,seed]=matrix(p,phase)[i];
  return {id:[s.id,s.round,phase,i,s.attempt].join('-'),phase,method,seed,split:p.split,
    tasks:p.tasks,gpu:p.gpu,budget:p.budget,metric:phase==='formal'?p.metric:p.stageMetric,strictDG:p.strictDG};
}
function plan(s) {
  check(s.mode==='ready'&&owners[s.phase],'当前不可派发');
  const inputs=['brief.md'];
  if(s.phase!=='design') inputs.push('proposal.md','protocol.json');
  if(s.phase==='manuscript') inputs.push('settings.json','ledger.json','results.csv');
  const write=s.write||outputs[s.phase];
  inputs.push(...outputs[s.phase].filter(f=>!write.includes(f)));
  const rel=f=>'research_runs/'+s.id+'/r'+s.round+'/'+f;
  const task=[s.goal,prompts[s.phase],policy,s.fix?'Codex 仅要求修订指定输出：'+s.fix:''].join(' ').trim();
  check(task.length<=2500,'任务过长');
  return {[owners[s.phase]]:{task,inputs:inputs.map(rel),outputs:write.map(rel)}};
}
function stats(values) {
  const mean=values.reduce((a,b)=>a+b,0)/values.length;
  return {mean,sampleSD:Math.sqrt(values.reduce((a,b)=>a+(b-mean)**2,0)/(values.length-1))};
}
function summary(s) {
  const {pilot,ablation,formal}=s.results,p=s.protocol,out={};
  if(pilot.length) {
    out.pilotPass=pilot[0].value>=p.stageTarget;
    out.moduleDeltaPP=Object.fromEntries(ablation.map(r=>[r.method,pilot[0].value-r.value]));
  }
  if(p&&formal.length===matrix(p,'formal').length){
    const methods=[...new Set(formal.map(r=>r.method))];
    const table=new Map(formal.map(r=>[r.method+':'+r.seed,r.value]));
    out.formal={};
    for(const m of methods){
      const values=p.seeds.map(seed=>table.get(m+':'+seed));
      values.forEach(percent);
      out.formal[m]={...stats(values),pairedDeltaPP:p.seeds.map((seed,i)=>table.get('full:'+seed)-values[i])};
    }
    out.formalPass=out.formal.full.mean>=p.target;
  }
  return out;
}
// Only fixed identifiers and numeric fields reach CSV. No untrusted free text.
function resultTable(s) {
  const {formal}=summary(s);
  check(formal,'五种子结果尚未齐全');
  const seeds=s.protocol.seeds;
  const rows=[['method',...seeds.map(n=>'seed_'+n),'mean_pct','sample_sd_pct',
    ...seeds.map(n=>'full_minus_method_pp_'+n),'mean_delta_pp','sample_sd_delta_pp']];
  for(const [name,group] of Object.entries(formal)){
    const records=s.results.formal.filter(r=>r.method===name);
    const values=seeds.map(n=>records.find(r=>r.seed===n).value);
    const delta=stats(group.pairedDeltaPP);
    rows.push([name,...values,group.mean,group.sampleSD,...group.pairedDeltaPP,delta.mean,delta.sampleSD]);
  }
  return rows.map(row=>row.join(',')).join('\r\n')+'\r\n';
}
function score(s,e) {
  const q=request(s);
  keys(e,['type','version','id','split','metric','tasks','value','evidence','frozen','valOnly','independent','checkpoint']);
  for(const k of ['id','split','metric','tasks'])
    check(JSON.stringify(e[k])===JSON.stringify(q[k]),'计分与请求不一致 '+k);
  check(e.checkpoint===s.checkpoint&&e.frozen===true&&e.valOnly===true&&e.independent===true,'未核实冻结或评价边界');
  percent(e.value);
  const rows=s.results[s.phase];
  rows.push({...q,value:e.value,evidence:note(e.evidence),checkpoint:e.checkpoint});
  delete s.checkpoint;
  s.attempt=1;
  s.mode=rows.length===matrix(s.protocol,s.phase).length?'review':'ready';
}
function review(s,e) {
  const phase=s.phase;
  const advance=next=>{s.phase=next;s.mode='ready';delete s.write;delete s.fix;};
  if(e.action==='revise'){
    check(owners[phase],'训练后的方法修改请用 replan，保留旧版本');
    const list=e.write||outputs[phase];
    check(Array.isArray(list)&&list.length&&new Set(list).size===list.length&&
      list.every(f=>outputs[phase].includes(f)),'修订范围越界');
    s.fix=note(e.evidence);s.write=list;s.mode='ready';return;
  }
  if(e.action==='replan'){
    check(stages.includes(phase),'仅用于训练后重做方案');
    s.round++;s.attempt=1;s.results={pilot:[],ablation:[],formal:[]};
    delete s.protocol;delete s.checkpoint;delete s.trainer;
    advance('design');s.fix=note(e.evidence);return;
  }
  check(e.action==='approve','请明确 approve、revise 或 replan');
  if(phase==='design'){
    protocol(e.protocol);s.protocol=e.protocol;advance('build');
  }else if(phase==='build'){
    check(e.trainingAuthorized===true&&typeof e.trainer==='string'&&/^[0-9a-f]{64}$/.test(e.trainer),
      '必须审查训练代码和配置，绑定摘要并核实训练授权');
    s.trainer=e.trainer;advance('pilot');
  }else if(phase==='pilot'){
    check(summary(s).pilotPass,'未达阶段目标，禁止进入消融');advance('ablation');
  }else if(phase==='ablation'){
    keys(e.modules,s.protocol.modules);
    for(const name of s.protocol.modules){
      const m=e.modules[name];check(m.supported===true,'缺少模块支持证据 '+name);note(m.evidence);
    }
    advance('formal');
  }else if(phase==='formal'){
    check(summary(s).formalPass&&e.writingAuthorized===true,'正式目标或写作授权尚未满足');
    advance('manuscript');
  }else{
    check(phase==='manuscript','未知阶段');s.mode='accepted';
  }
}
function step(state,event) {
  const s=JSON.parse(JSON.stringify(state)),e=JSON.parse(JSON.stringify(event));
  check(e.version===s.version,'过期决定');
  check(!['accepted','stopped'].includes(s.mode),'流程已终结');
  const phase=s.phase, mode=s.mode;
  if(e.type==='pause'){
    check(mode!=='paused','已暂停');note(e.evidence);
    s.priorMode=mode;s.mode='paused';
  }else if(e.type==='resume'){
    check(mode==='paused','没有暂停的任务');note(e.evidence);
    s.mode=s.priorMode;delete s.priorMode;
  }else if(e.type==='recover'){
    check(e.idle===true&&mode==='waiting'&&e.job===s.pending,'需核实原接单已终止');
    note(e.evidence);delete s.pending;s.mode='ready';
  }else if(e.type==='stop'){
    check(!['running','waiting','paused'].includes(mode),'先核实在途任务结束');note(e.evidence);s.mode='stopped';
  }else if(e.type==='sent'){
    check(mode==='ready'&&owners[phase]&&owners[phase]===e.owner&&typeof e.job==='string'&&/^[a-f0-9]{10}$/.test(e.job),'派发身份不匹配');
    check(!s.history.some(r=>r.type==='sent'&&r.job===e.job),'重复派发编号');
    s.pending=e.job;s.mode='waiting';
  }else if(e.type==='received'){
    check(mode==='waiting'&&e.job===s.pending&&e.owner===owners[phase]&&e.ok===true,'不接受过期或失败回执');
    delete s.pending;s.mode='review';
  }else if(e.type==='review'){
    check(mode==='review','尚无可验收交付');note(e.evidence);review(s,e);
  }else if(e.type==='launch'){
    check(mode==='ready'&&stages.includes(phase)&&e.id===request(s).id&&e.trainer===s.trainer,'任务或代码与审核不符');
    s.mode='running';
  }else if(e.type==='exit'){
    check(mode==='running'&&e.id===request(s).id&&Number.isInteger(e.code),'终态不匹配');
    if(e.code===0){
      check(e.selectedOn==='VAL'&&typeof e.checkpoint==='string'&&/^[0-9a-f]{64}$/.test(e.checkpoint),'缺少选模记录或检查点');
      s.checkpoint=e.checkpoint;s.mode='scoring';
    }else{s.mode='failed';}
  }else if(e.type==='retry'){
    check(mode==='failed'&&e.idle===true,'未确认上次训练停止');note(e.evidence);s.attempt++;s.mode='ready';
  }else if(e.type==='score'){
    check(mode==='scoring','未就绪或重复评分');score(s,e);
  }else throw Error('未知事件');
  s.history.push({...e,phase,round:state.round});s.version++;
  return s;
}
module.exports={init,plan,request,summary,resultTable,step,check,owners,outputs,stages,matrix};
