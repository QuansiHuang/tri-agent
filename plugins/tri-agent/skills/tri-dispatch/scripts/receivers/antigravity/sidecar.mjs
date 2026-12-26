// Windows Antigravity App sidecar. Resolve the official agentapi wrapper without a shell.
import {start} from "./receiver.mjs";
import path from "node:path";
import fs from "node:fs";
import {execFile} from "node:child_process";
import {promisify} from "node:util";
const run=promisify(execFile);
function helper(){
  if(!process.env.ANTIGRAVITY_EXECUTABLE_DATA_DIR)return null;
  const wrapper=path.join(process.env.USERPROFILE,".gemini","antigravity","bin","agentapi.bat");
  const bin=path.join(process.env.LOCALAPPDATA,"Programs","antigravity","resources","bin","language_server.exe");
  if(!fs.existsSync(wrapper)||!fs.existsSync(bin))return null;
  const line=fs.readFileSync(wrapper,"utf8").trim().split(/\r?\n/).pop().trim();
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
