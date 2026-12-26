'use strict';
const fs=require('node:fs'),crypto=require('node:crypto');
const {fit}=require('./fit.cjs');
const evaluate=require('./score.cjs');
const digest=file=>crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const [mode,kind]=process.argv.slice(2);
if(!['fixed','linked'].includes(kind))throw Error('Specify fixed or linked');
const file=kind+'-checkpoint.json';
if(mode==='train'){
  const cfg=kind==='fixed'?{feature:'product',learningRate:0.03,epochs:24}:JSON.parse(fs.readFileSync('config.json','utf8'));
  const ckpt=fit(cfg);
  fs.writeFileSync(file,JSON.stringify(ckpt),{flag:'wx'});
  fs.writeFileSync(file+'.sha256',digest(file),{flag:'wx'});
  const {model,...stats}=ckpt;
  console.log('TRAIN '+JSON.stringify({kind,...stats,checkpoint:digest(file)}));
}else if(mode==='score'){
  const hash=fs.readFileSync(file+'.sha256','utf8');
  if(hash!==digest(file))throw Error('frozen checkpoint mismatch');
  const result=evaluate(JSON.parse(fs.readFileSync(file,'utf8')));
  if(hash!==digest(file))throw Error('checkpoint changed');
  console.log('SCORE '+JSON.stringify({kind,...result,checkpoint:hash}));
}else throw Error('Specify train or score');
