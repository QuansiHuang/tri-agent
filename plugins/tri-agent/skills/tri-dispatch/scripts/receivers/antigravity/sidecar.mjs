// Windows Antigravity App sidecar. Resolve the official agentapi wrapper without a shell.
import {start} from "./receiver.mjs";
import path from "node:path";
import fs from "node:fs";
import {isUtf8} from "node:buffer";
import {execFile} from "node:child_process";
import {promisify} from "node:util";
const run=promisify(execFile);
// Resolve only ordinary files beneath each profile root. Never execute the wrapper.
function localFile(root,file){
  const st=fs.lstatSync(file,{bigint:true});
  if(!st.isFile() || st.nlink!==1n || !st.size)throw Error("not_available");
  const expected=path.join(fs.realpathSync.native(root),path.relative(root,file));
  if(path.relative(expected,fs.realpathSync.native(file)))throw Error("not_available");
  return st;
}
function wrapperLine(file){
  const st=localFile(process.env.USERPROFILE,file);
  if(st.size>64000)throw Error("not_available");
  const fd=fs.openSync(file,"r");
  try{
    const opened=fs.fstatSync(fd,{bigint:true});
    if(opened.dev!==st.dev || opened.ino!==st.ino || opened.nlink!==1n)throw Error("not_available");
    const data=Buffer.alloc(Number(st.size)+1);
    const n=fs.readSync(fd,data);
    if(n!==Number(st.size) || !isUtf8(data.subarray(0,n)))throw Error("not_available");
    return data.toString("utf8",0,n).trim().split(/\r?\n/).pop().trim();
  }finally{fs.closeSync(fd);}
}
function helper(){
  if(!process.env.ANTIGRAVITY_EXECUTABLE_DATA_DIR)return null;
  const wrapper=path.join(process.env.USERPROFILE,".gemini","antigravity","bin","agentapi.bat");
  const bin=path.join(process.env.LOCALAPPDATA,"Programs","antigravity","resources","bin","language_server.exe");
  let line;
  try{
    localFile(process.env.LOCALAPPDATA,bin);
    line=wrapperLine(wrapper);
  }catch{return null;}
  if(line.toLowerCase()!=='"'+bin.toLowerCase()+'" agentapi %*')return null;
  return bin;
}
const stop=await start("agy",async(id,text)=>{
  const file=helper();
  if(!file)throw Error("not_available");
  await run(file,["agentapi","send-message",id,text],{windowsHide:true,shell:false,timeout:30000});
},()=>!!helper());
process.once("SIGTERM",stop);
process.once("SIGINT",stop);
