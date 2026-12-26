#!/usr/bin/env node
'use strict';
// Audited synthetic-only acceptance: TRAIN fit, VAL selection/gates, then one
// frozen independent TEST pass for every formal seed/method. Never a paper result.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const {fit}=require('./fit.cjs');
const score=require('./score.cjs');
const out=path.resolve(process.argv[2]||'research-acceptance-output');
const seeds=[17,23,31,47,59];
const methods={full:'product',without_product:'linear',baseline_bias:'bias'};
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
const stats=a=>{const mean=a.reduce((x,y)=>x+y,0)/a.length;return {mean,sampleSD:Math.sqrt(a.reduce((x,y)=>x+(y-mean)**2,0)/(a.length-1))};};
function check(x,msg){if(!x)throw Error(msg);}
function write(name,value){const data=typeof value==='string'?value:JSON.stringify(value,null,2)+'\n';fs.writeFileSync(path.join(out,name),data,{flag:'wx'});return sha(data);}
function train(method,seed,phase){
  const checkpoint=fit({feature:methods[method],learningRate:0.03,epochs:24,seed});
  check(checkpoint.selectedOn==='VAL','selection was not VAL');
  return {phase,method,seed,selectedOn:'VAL',selectedEpoch:checkpoint.epoch,
    valAccuracyPct:checkpoint.valAccuracyPct,checkpoint};
}
function validate(ledger,manuscript){
  check(ledger.syntheticOnly===true&&!ledger.paperClaim,'real-paper claim is forbidden');
  check(manuscript.syntheticOnly===true&&manuscript.claims.length===0,'unqualified manuscript claim');
  check(ledger.events.join(',')==='pilot_full,ablation_same_seed,module_gate_pass,formal_5x3,test_after_freeze',
    'stage order or freeze boundary invalid');
  check(ledger.formal.length===15&&new Set(ledger.formal.map(x=>x.method+':'+x.seed)).size===15,'formal matrix incomplete');
  check(ledger.pilot.seed===ledger.ablation.seed&&ledger.pilot.valAccuracyPct>=75&&
    ledger.moduleDeltaPP===ledger.pilot.valAccuracyPct-ledger.ablation.valAccuracyPct&&ledger.moduleDeltaPP>=10,'invalid pilot gate');
  for(const row of ledger.formal){
    check(seeds.includes(row.seed)&&Object.hasOwn(methods,row.method)&&row.phase==='formal','unknown matrix entry');
    check(row.selectedOn==='VAL'&&row.frozen===true&&row.testCount===320&&
      Number.isFinite(row.accuracyPct)&&row.accuracyPct>=0&&row.accuracyPct<=100,'invalid formal evidence');
    check(row.checkpointFile===row.method+'-'+row.seed+'.json'&&
      sha(fs.readFileSync(path.join(out,row.checkpointFile)))===row.checkpointSha256,'checkpoint evidence mismatch');
  }
  return true;
}
function negativeTests(ledger,manuscript){
  let rejected=0;
  for(const mutate of [
    x=>{x.formal[0].seed=123;},x=>{x.ablation.seed++;},x=>{x.formal[0].checkpointSha256='';},
    x=>x.formal.pop(),x=>x.events.splice(2,1),x=>{x.paperClaim=true;},
    x=>{x.formal[0].selectedOn='TEST';},x=>{x.formal[0].frozen=false;}
  ]){
    const copy=JSON.parse(JSON.stringify(ledger));mutate(copy);
    try{validate(copy,manuscript);}catch{rejected++;}
  }
  const bad=JSON.parse(JSON.stringify(manuscript));bad.claims=['publishable accuracy'];
  try{validate(ledger,bad);}catch{rejected++;}
  check(rejected===9,'negative acceptance tests did not reject');return rejected;
}
fs.mkdirSync(out,{recursive:false});
const pilot=train('full',17,'pilot');
check(pilot.valAccuracyPct>=75,'pilot gate failed');
const ablation=train('without_product',pilot.seed,'ablation');
const moduleDeltaPP=pilot.valAccuracyPct-ablation.valAccuracyPct;
check(moduleDeltaPP>=10,'module effectiveness gate failed; stop before formal');
const frozen=[];
for(const seed of seeds)for(const method of Object.keys(methods)){
  const row=train(method,seed,'formal'),bytes=Buffer.from(JSON.stringify(row.checkpoint));
  const checkpointFile=method+'-'+seed+'.json';
  const checkpointSha256=write(checkpointFile,bytes.toString());
  const {checkpoint,...record}=row;
  frozen.push({...record,frozen:true,checkpointFile,checkpointSha256});
}
// Seal the entire experiment before the first held-out evaluation.
const formal=frozen.map(row=>{
  const bytes=fs.readFileSync(path.join(out,row.checkpointFile));
  check(sha(bytes)===row.checkpointSha256,'checkpoint changed before scoring');
  const model=JSON.parse(bytes.toString());
  check(model.seed===row.seed&&model.model.feature===methods[row.method],'wrong model');
  const result=score(model);
  check(sha(JSON.stringify(model))===row.checkpointSha256,'checkpoint changed during scoring');
  return {...row,...result};
});
const byMethod={};
for(const method of Object.keys(methods)){
  const rows=seeds.map(seed=>formal.find(x=>x.method===method&&x.seed===seed));
  const values=rows.map(x=>x.accuracyPct),pairedDeltaPP=rows.map((x,i)=>
    formal.find(y=>y.method==='full'&&y.seed===seeds[i]).accuracyPct-x.accuracyPct);
  byMethod[method]={values,...stats(values),pairedDeltaPP,...Object.fromEntries(Object.entries(stats(pairedDeltaPP)).map(([k,v])=>['delta'+k[0].toUpperCase()+k.slice(1),v]))};
}
const ledger={schema:'tri-agent-synthetic-ledger/v1',syntheticOnly:true,paperClaim:false,
  split:{TRAIN:'rng-171',VAL:'rng-172',TEST:'rng-173',testShift:0.08},seeds,methods,
  events:['pilot_full','ablation_same_seed','module_gate_pass','formal_5x3','test_after_freeze'],
  pilot:{...pilot,checkpoint:undefined},ablation:{...ablation,checkpoint:undefined},moduleDeltaPP,formal,summary:byMethod};
const manuscript={syntheticOnly:true,title:'Synthetic CPU acceptance evidence',claims:[],notice:'程序验收数据，不是真实论文结果，不支持投稿主张。'};
validate(ledger,manuscript);const rejectedNegativeCases=negativeTests(ledger,manuscript);
const ledgerSha256=write('ledger.json',ledger),manuscriptSha256=write('main.json',manuscript);
const header=['method',...seeds.map(x=>'seed_'+x),'mean_pct','sample_sd_pct',...seeds.map(x=>'full_minus_method_pp_'+x),'mean_delta_pp','sample_sd_delta_pp'];
const lines=[header.join(',')];
for(const [method,x] of Object.entries(byMethod))lines.push([method,...x.values,x.mean,x.sampleSD,...x.pairedDeltaPP,x.deltaMean,x.deltaSampleSD].join(','));
const resultsSha256=write('results.csv',lines.join('\r\n')+'\r\n');
const receipt={syntheticOnly:true,status:'accepted_program_only',modelSessions:false,deploymentAllowed:false,split:ledger.split,
  pilotValAccuracyPct:pilot.valAccuracyPct,ablationValAccuracyPct:ablation.valAccuracyPct,moduleDeltaPP,
  formal:byMethod,rejectedNegativeCases,artifacts:{'ledger.json':ledgerSha256,'main.json':manuscriptSha256,'results.csv':resultsSha256}};
write('receipt.json',receipt);console.log(JSON.stringify(receipt));
