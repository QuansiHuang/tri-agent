'use strict';
// Independent scorer takes a frozen checkpoint, never exposes individual rows.
const {rng,sample,predict}=require('./fit.cjs');
module.exports=function evaluate(ckpt){
  if(!Number.isSafeInteger(ckpt.seed)||ckpt.seed<0||ckpt.seed>=2**32||
      ckpt.selectedOn!=='VAL'||ckpt.split!=='synthetic-v1')throw Error('checkpoint mismatch');
  const before=JSON.stringify(ckpt);
  Object.freeze(ckpt.model.weights);
  Object.freeze(ckpt.model);
  const stream=rng(173);
  let hits=0;
  const count=320;
  for(let i=0;i<count;i++){
    const row=sample(stream,0.08);
    const p=predict(ckpt.model,row.input);
    if(!Number.isFinite(p))throw Error('invalid prediction');
    hits+=Number(Number(p>=0.5)===row.label);
  }
  if(JSON.stringify(ckpt)!==before)throw Error('model mutated');
  return {testCount:count,accuracyPct:100*hits/count};
};
