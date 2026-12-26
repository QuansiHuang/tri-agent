'use strict';
// Two bounded provider calls. No model text, executable paths, commands, model
// URLs or secrets flow into the training process. One API key per runner step.
const fs=require('node:fs'), crypto=require('node:crypto');
const sha=s=>crypto.createHash('sha256').update(s).digest('hex');
const env=process.env;
function ensure(ok,why){ if(!ok)throw Error(why); }
function modelName(s){
  ensure(typeof s==='string'&&/^[A-Za-z0-9_.-]{1,80}$/.test(s),'invalid model');
  return s;
}
async function post(url,header,payload){
  const response=await fetch(url,{method:'POST',redirect:'error',
    headers:{'Content-Type':'application/json',...header},body:JSON.stringify(payload),
    signal:AbortSignal.timeout(60000)});
  ensure(response.ok,'HTTP '+response.status);
  return response.json();
}
function parse(body,fields){
  const result=JSON.parse(body);
  ensure(result && Object.keys(result).sort().join(',')===fields.sort().join(','),'invalid fields');
  return result;
}
function write(file,value){
  fs.writeFileSync(file,JSON.stringify(value),{flag:'wx',mode:0o600});
}
async function run(){
  const step=process.argv[2];
  if(step==='gemini'){
    ensure(env.GEMINI_API_KEY,'missing Gemini credential');
    const nonce=crypto.randomBytes(10).toString('hex');
    const model=modelName(env.GEMINI_MODEL||'gemini-3.5-flash');
    const prompt='Plan an experiment for synthetic XOR labels: positive iff x*y plus small noise is positive. '+
      'Select linear or product features for a logistic classifier. Respond JSON only, '+
      'fields nonce (copy '+nonce+'), feature (linear or product), hypothesis (one short sentence), '+
      'ablation (one short falsification test).';
    const result=await post('https://generativelanguage.googleapis.com/v1beta/models/'+model+':generateContent',
      {'x-goog-api-key':env.GEMINI_API_KEY},{contents:[{role:'user',parts:[{text:prompt}]}],
        generationConfig:{responseMimeType:'application/json',maxOutputTokens:1024}});
    const candidate=result.candidates?.[0];
    ensure(candidate?.finishReason==='STOP'&&result.responseId,'incomplete Gemini response');
    const reply=parse(candidate.content.parts.filter(x=>!x.thought).map(x=>x.text).join(''),
      ['nonce','feature','hypothesis','ablation']);
    ensure(reply.nonce===nonce&&['product','linear'].includes(reply.feature),'Gemini challenge failed');
    for(const k of ['hypothesis','ablation'])ensure(typeof reply[k]==='string'&&reply[k].trim()&&reply[k].length<=600,'invalid proposal');
    const binding=sha(JSON.stringify(reply));
    const audit={provider:'gemini',model:modelName(result.modelVersion||model),
      responseDigest:sha(result.responseId),binding,feature:reply.feature};
    write('plan.json',audit);
    console.log('PLAN '+JSON.stringify(audit));
  }else{
    ensure(step==='deepseek'&&env.DEEPSEEK_API_KEY,'missing DeepSeek credential');
    const plan=JSON.parse(fs.readFileSync('plan.json','utf8'));
    ensure(['linear','product'].includes(plan.feature)&&/^[a-f0-9]{64}$/.test(plan.binding),'invalid plan');
    const model=modelName(env.DEEPSEEK_MODEL||'deepseek-flash');
    const prompt='Implement the approved logistic training configuration for a 512-row XOR fixture, using SGD. '+
      'JSON only with exactly four fields: binding (copy '+plan.binding+'), feature (copy '+plan.feature+
      '), learningRate (number 0.01, 0.03 or 0.05), epochs (number 12, 24 or 36).';
    const result=await post('https://api.deepseek.com/chat/completions',
      {Authorization:'Bearer '+env.DEEPSEEK_API_KEY},{model,stream:false,max_tokens:512,
        thinking:{type:'disabled'},response_format:{type:'json_object'},messages:[{role:'user',content:prompt}]});
    const answer=result.choices?.[0];
    ensure(answer?.finish_reason==='stop'&&result.id,'incomplete DeepSeek response');
    const config=parse(answer.message.content,['binding','feature','learningRate','epochs']);
    ensure(config.binding===plan.binding&&config.feature===plan.feature&&
      [0.01,0.03,0.05].includes(config.learningRate)&&[12,24,36].includes(config.epochs),'DeepSeek challenge failed');
    const audit={provider:'deepseek',model:modelName(result.model||model),responseDigest:sha(result.id),...config};
    write('config.json',config);
    console.log('BUILD '+JSON.stringify(audit));
  }
}
run().catch(err=>{
  // Do not emit request details, headers, responses or arbitrary error strings.
  const msg=/^(HTTP \d{3}|missing (Gemini|DeepSeek) credential|invalid (plan|proposal|fields|model)|(Gemini|DeepSeek) challenge failed|incomplete (Gemini|DeepSeek) response)$/.test(err.message)
    ?err.message:'transport or response validation failed';
  console.error(msg);process.exitCode=1;
});
