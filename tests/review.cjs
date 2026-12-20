// Run against the disposable review_demo server. DOM checks do not test browser layout.
const {parseHTML} = require("linkedom");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const http = require("node:http");
const base = "http://127.0.0.1:"+(process.env.CLAIMCHECK_TRIAL_PORT||"8766");
// Use one connection. Windows may exhaust its ephemeral port range in busy test sessions.
const agent=new http.Agent({keepAlive:true,maxSockets:1});
let port=process.platform==="win32" ? 30000+Math.floor(Math.random()*10000) : undefined;
function request(url,opts){
  return new Promise((resolve,reject)=>{
    const req=http.request(base+url,{method:opts.method,headers:opts.headers,signal:opts.signal,
      agent,localAddress:"127.0.0.1",localPort:port},response=>{
      let body="";
      response.setEncoding("utf8");
      response.on("data",chunk=>body+=chunk);
      response.on("end",()=>resolve(new Response(body,{status:response.statusCode})));
    });
    req.on("error",reject);
    req.end(opts.body);
  });
}
const {document, HTMLElement, HTMLSelectElement} = parseHTML(fs.readFileSync("ui/index.html","utf8"));
const get = id=>document.getElementById(id);
Object.defineProperties(HTMLSelectElement.prototype,{
  value:{get(){return this._value ?? this.options[0]?.value ?? ""},set(v){this._value=Array.from(this.options).some(o=>o.value===v)?v:""}},
  selectedOptions:{get(){return Array.from(this.options).filter(o=>o.value===this.value)}}
});
HTMLSelectElement.prototype.add=function(o){this.append(o)};
HTMLElement.prototype.showModal=function(){this.open=true};
HTMLElement.prototype.close=function(){this.open=false};
HTMLElement.prototype.scrollIntoView=function(){};
function Option(text,value=text){
  const node=document.createElement("option");node.textContent=text;node.text=text;node.value=value;return node;
}
let fault="", release, poll;
async function transport(url,opts){
  if(url==="/v1/checks"){
    if(fault==="timeout") throw Error("deadline_exceeded");
    if(fault==="denied") return Response.json({code:"forbidden"},{status:403});
    if(fault==="pause") await new Promise(r=>release=r);
  }
  let r;
  try {r=await request(url,opts);}
  catch(error){
    if(error.code!=="EADDRINUSE") throw error;
    port=30000+Math.floor(Math.random()*10000);
    r=await request(url,opts);
  }
  if(url==="/v1/review/version" && fault==="new"){
    const d=await r.json();d.activation_sequence++;return Response.json(d);
  }
  if(url==="/v1/checks" && fault==="partial"){
    const d=await r.json();d.result.claims=[];return Response.json(d);
  }
  return r;
}
const scope=vm.createContext({document,Option,fetch:transport,AbortSignal,crypto,TextDecoder,
  setInterval(fn){poll=fn},setTimeout(){},clearTimeout(){},console});
async function test(){
  await vm.runInContext(fs.readFileSync("ui/review.js","utf8"),scope);
  function status(name){assert.equal(get("state").textContent,name,get("summary").textContent)}
  async function example(name){get("example").value=name;get("example").onchange({target:get("example")});
    for(let i=0;i<150 && get("check").disabled;i++) await new Promise(r=>setTimeout(r,20));}
  status("Revise");
  assert.equal(get("results").querySelectorAll("article").length,3);
  get("results").querySelector(".quote").click();
  assert.ok(get("line0").classList.contains("linked"));
  get("issues").click();assert.ok(get("results").querySelector(".good").hidden);
  get("preview").querySelector(".bad").click();assert.ok(!get("results").querySelector(".good").hidden);
  get("results").querySelector(".feedback").click();
  await get("correction").onsubmit({preventDefault(){}});
  assert.match(get("log").textContent,/Feedback saved/);
  await example("missing");status("Revise");assert.match(get("results").textContent,/Missing disclosure/);
  await example("empty");status("Review");
  await example("review");status("Review");
  await example("good");status("Checked");
  assert.equal(get("custom").hidden,false);
  get("custom").click();
  async function load(id,text){
    const file=new Blob([text]);
    await get(id).onchange({target:{files:[file]}});
  }
  await load("policyFile","Studio access costs $18. A badge is required.");
  await load("draftFile","Studio access costs $18.");
  assert.equal(get("draftText").value,"Studio access costs $18.");
  assert.equal(get("referenceText").value,"Studio access costs $18. A badge is required.");
  await get("chooseFacts").onclick();
  const choices=get("choices").querySelectorAll("input");
  assert.equal(choices.length,2);
  choices[1].checked=true;
  await get("trialForm").onsubmit({preventDefault(){}});
  status("Revise");
  assert.match(get("results").textContent,/Missing disclosure/);
  get("custom").click();
  get("referenceText").value="Studio access costs $28.";
  get("referenceText").oninput();
  get("profile").value="core";get("profile").onchange();
  await get("trialForm").onsubmit({preventDefault(){}});
  status("Revise");
  assert.match(get("results").textContent,/Not supported/);
  get("answer").value="Studio access costs $28.";get("answer").oninput();
  await get("check").onclick();status("Checked");
  await example("good");status("Checked");
  console.log("PASS: custom policy, user-selected required fact, changed policy, core, edit and return to sample");
  fault="new";await poll();status("Out of date");
  fault="";await get("check").onclick();status("Checked");
  for(const mode of ["timeout","partial","denied"]){
    fault=mode;await get("check").onclick();status("Unavailable");
  }
  fault="pause";const pending=get("check").onclick();
  for(let i=0;i<150 && !release;i++) await new Promise(r=>setTimeout(r,15));
  assert.ok(release);
  get("answer").value="🚀 Pickup. Gift cards cannot be returned.";get("answer").oninput();
  release();await pending;status("Out of date");assert.equal(get("results").querySelectorAll("article").length,0);
  fault="";await get("check").onclick();status("Revise");
  assert.equal(get("preview").textContent,get("answer").value);
  await example("good");status("Checked");
  console.log("PASS: five states, mixed precedence, feedback, filters, policy links, omissions, denied access, timeout, incomplete response, stale policy, late reply, Unicode and retry");
}
test().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>agent.destroy());
