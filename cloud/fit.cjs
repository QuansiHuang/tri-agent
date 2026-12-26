'use strict';
// Synthetic integration fixture, never a paper result. TRAIN and VAL sample
// generators use separate streams. No held-out record enters the optimizer.
function rng(seed) {
  let state=seed>>>0;
  return ()=>((state=(Math.imul(1664525,state)+1013904223)>>>0)/4294967296);
}
function sample(random,shift) {
  const x=random()*2-1, y=random()*2-1;
  const label=Number(x*y+0.16*(random()-0.5)>0);
  return {input:[x+shift,y-shift],label};
}
function map(input,feature) {
  const [x,y]=input;
  return feature==='product'?[1,x,y,x*y]:feature==='linear'?[1,x,y]:[1];
}
function predict(model,input) {
  const z=map(input,model.feature).reduce((sum,x,i)=>sum+x*model.weights[i],0);
  return 1/(1+Math.exp(-z));
}
function loss(model,rows) {
  let total=0;
  for(const {input,label} of rows) {
    const p=predict(model,input);
    total-=Math.log(Math.max(1e-12,label?p:1-p));
  }
  return total/rows.length;
}
function fit({feature,learningRate,epochs,seed=17}) {
  if(!['product','linear','bias'].includes(feature)||![0.01,0.03,0.05].includes(learningRate)
      ||![12,24,36].includes(epochs)||!Number.isSafeInteger(seed)||seed<0||seed>=2**32)
    throw Error('unapproved configuration');
  const train=rng(171),val=rng(172),init=rng(seed);
  const a=Array.from({length:512},()=>sample(train,0));
  const b=Array.from({length:192},()=>sample(val,0));
  const model={feature,weights:map([0,0],feature).map(()=>init()*0.02-0.01)};
  const initialLoss=loss(model,a);
  let best=null;
  for(let epoch=1;epoch<=epochs;epoch++){
    for(const row of a){
      const x=map(row.input,feature),error=predict(model,row.input)-row.label;
      model.weights=model.weights.map((w,i)=>w-learningRate*error*x[i]);
    }
    const valLoss=loss(model,b);
    if(!best||valLoss<best.valLoss){
      const valAccuracyPct=100*b.filter(row=>Number(predict(model,row.input)>=0.5)===row.label).length/b.length;
      best={seed,split:'synthetic-v1',selectedOn:'VAL',epoch,valLoss,valAccuracyPct,initialLoss,
        trainLoss:loss(model,a),model:{feature,weights:[...model.weights]}};
    }
  }
  if(feature==='product'&&!(best.trainLoss<initialLoss))throw Error('training did not reduce loss');
  return best;
}
module.exports={fit,predict,rng,sample};
