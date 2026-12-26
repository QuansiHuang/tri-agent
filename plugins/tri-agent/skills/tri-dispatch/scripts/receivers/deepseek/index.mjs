import {start} from "./receiver.mjs";
import {randomUUID} from "node:crypto";

export const name="tri-agent-desktop";
export const inject=["agents","sessions","sessionController"];
export async function apply(ctx){
  await ctx.effect(async()=>{
    const send=async(sessionId,text)=>{
      // Desktop resolves both active and persisted sessions as {agent} or {error}.
      const resolved=await ctx.sessionController.resolveAgent(sessionId);
      if(resolved?.error){
        const code=resolved.error.code;
        throw Error(code==="session/writer-held" || code==="session/agent-busy" ? "busy" : "not_loaded");
      }
      const agent=resolved?.agent;
      if(!agent)throw Error("not_loaded");
      if(agent.id!==sessionId)throw Error("wrong_id");
      if(agent.status!=="idle")throw Error("busy");
      const msg={id:randomUUID(),role:"user",content:[{type:"text",text}],source:{kind:"tri-agent-desktop"}};
      agent.followup(msg);
      if(!await ctx.sessions.flush(agent.session))throw Error("no_ack");
    };
    return await start("dsh",send,()=>!!ctx.agents && !!ctx.sessions && !!ctx.sessionController);
  },"tri-agent-desktop");
}
