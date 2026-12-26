#!/usr/bin/env node
'use strict';
// Run from a dedicated project workspace, outside the plugin.
const fs=require('node:fs'), path=require('node:path'), crypto=require('node:crypto');
const {spawnSync}=require('node:child_process');
const {check,init}=require('./engine.cjs');
const workflow=require('./workflow.cjs');
const relay=require('./session-relay.cjs');
const root=fs.realpathSync('.');
const [command,id,arg]=process.argv.slice(2);
const python=process.env.TRI_PYTHON||'python';
const auto=path.resolve(__dirname,'../tri-dispatch/scripts/autodispatch.py');
const parse=file=>JSON.parse(fs.readFileSync(file,'utf8').replace(/^\uFEFF/,''));
const encode=x=>JSON.stringify(x,null,2)+'\n';
const digest=x=>crypto.createHash('sha256').update(x).digest('hex');
function safe(name){
  const file=path.resolve(root,name);
  const rel=path.relative(root,file);
  check(rel&&!rel.startsWith('..')&&!path.isAbsolute(rel),'路径超出项目范围');
  let current=root;
  for(const part of rel.split(path.sep)){
    current=path.join(current,part);
    const st=fs.lstatSync(current,{throwIfNoEntry:false});
    if(st)check(!st.isSymbolicLink()&&(st.isDirectory()||(st.isFile()&&st.nlink===1)),'拒绝链接或特殊文件');
  }
  return file;
}
function hash(name){
  const f=safe(name),h=crypto.createHash('sha256'),buf=Buffer.alloc(1024*1024);
  check(fs.statSync(f).size>0,'空文件 '+name);
  const fd=fs.openSync(f,'r');
  try{
    let n;
    while((n=fs.readSync(fd,buf))>0)h.update(buf.subarray(0,n));
  }finally{fs.closeSync(fd);}
  return h.digest('hex');
}
function write(name,value){fs.writeFileSync(safe(name),value,{flag:'wx',mode:0o600});}
function json(name,value){write(name,encode(value));}
function newRound(name){
  const dir=safe(name);
  fs.mkdirSync(path.dirname(dir),{recursive:true});
  fs.mkdirSync(dir);
}
function runAuto(args) {
  check(process.platform==='win32','桌面通道仅支持 Windows');
  check(fs.existsSync(auto)&&fs.statSync(auto).isFile(),'找不到桌面派发脚本 '+auto);
  const result=spawnSync(python,['-I','-B','-X','utf8',auto,...args],
    {encoding:'utf8',windowsHide:true,shell:false,timeout:60000});
  if(result.error)throw result.error;
  let record;
  try{record=JSON.parse(result.stdout);}catch{throw Error('接收器调用失败，核实本地队列和会话，禁止盲目重投');}
  return record;
}
function train(folder,q) {
  const run='runs/'+q.id+'/';
  const fd=fs.openSync(safe(folder+run+'train.log'),'wx',0o600);
  try{
    const result=spawnSync(python,['-I','-B','-X','utf8','train.py','--request',run+'request.json'],{
      cwd:safe(folder),shell:false,windowsHide:true,stdio:['ignore',fd,fd],
      env:{...process.env,CUDA_VISIBLE_DEVICES:q.gpu==='cpu'?'':q.gpu,PYTHONUTF8:'1'}});
    if(result.error)throw result.error;
    return {code:result.status};
  }finally{fs.closeSync(fd);}
}
function main(){
  if(command==='help'||!command){
    console.log('node research.cjs init ID brief.md | show ID | send ID PROJECT | poll ID | decide ID decision.json | run ID REQUEST_ID | collect ID | relay-export ID | relay-import ID REPLY.json | relay-status ID [RELAY_ID]');
    return;
  }
  init(id,'check');
  const store='.tri-agent/research/'+id+'/';
  fs.mkdirSync(safe(store),{recursive:true});
  const lock=safe(store+'lock');
  if(command!=='show')fs.writeFileSync(lock,String(process.pid),{flag:'wx'});
  try{
    const name=store+'state.json';
    const save=s=>{
      const temp=store+'new-'+crypto.randomUUID()+'.json';
      json(temp,s);
      fs.renameSync(safe(temp),safe(name));
    };
    const wf=workflow({read:f=>fs.readFileSync(safe(f),'utf8').replace(/^\uFEFF/,''),
      write,json,hash,digest,newRound,train,
      sameRoot:p=>path.relative(root,fs.realpathSync(p))==='',
      preflight(project,spec){
        const file=store+'preview-'+crypto.randomUUID()+'.json';
        json(file,spec);
        const result=runAuto(['--plan',safe(file),'--check','--project',project]);
        check(result.ok,'桌面接收器未就绪，请检查绑定和 --health');
        return result.targets[Object.keys(spec)[0]];
      },
      send(spec){
        const file=store+'outbox-'+crypto.randomUUID()+'.json';
        json(file,spec);
        // A crash after this point must not silently enqueue the same task twice.
        json(store+'sending.json',{file});
        const receipt=runAuto(['--plan',safe(file),'--ttl','900']);
        check(receipt.published,'未确认派发，核实本地队列后处理 sending.json');
        json(store+'sent-'+receipt.id+'.json',{job:receipt.id});
        return receipt;
      },
      status:job=>runAuto(['--status',job])
    });
    let s;
    if(command==='init'){
      check(!fs.existsSync(safe(name)),'项目编号已存在');
      const brief=fs.readFileSync(arg,'utf8').replace(/^\uFEFF/,'');
      s=wf.create(id,brief.trim().split(/\r?\n/)[0],brief);
    }else{
      s=parse(safe(name));
      check(s.id===id,'项目编号不符');
      if(['relay-export','relay-import','relay-status'].includes(command)){
        const box=relay.service({...wf.inspect(s),stateDigest:digest(JSON.stringify(s))},safe);
        const result=command==='relay-export'?box.exportRequest():
          command==='relay-import'?box.importReply(safe(arg)):box.status(arg);
        console.log(encode(result));
        return;
      }else if(command==='send'){
        check(!fs.existsSync(safe(store+'sending.json')),'上次投递状态未知，先核查记录');
        s=wf.dispatch(s,arg);
      }else if(command==='poll')s=wf.receive(s);
      else if(command==='decide')s=wf.decide(s,parse(arg));
      else if(command==='run')s=wf.launch(s,arg,save);
      else if(command==='collect')s=wf.collect(s);
      else check(command==='show','未知命令，使用 help');
    }
    if(!['show','relay-export','relay-import','relay-status'].includes(command))save(s);
    if(command==='send')fs.unlinkSync(safe(store+'sending.json'));
    console.log(encode(wf.inspect(s)));
  }finally{if(command!=='show')fs.unlinkSync(lock);}
}
try{main();}catch(err){console.error(err.message);process.exitCode=1;}
