"use strict";
const $ = id => document.getElementById(id);
function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
const shapes = {
  layers:"M12 3 2 8l10 5 10-5z M2 12l10 5 10-5 M2 16l10 5 10-5",
  clock:"M3 12a9 9 0 1 0 2-6L3 8 M3 3v5h5 M12 7v5l3 2",
  settings:"M4 6h9m4 0h3M4 12h3m4 0h9M4 18h9m4 0h3 M13 4h4v4h-4zM7 10h4v4H7zM13 16h4v4h-4z",
  down:"m6 9 6 6 6-6", book:"M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14",
  scan:"M3 8V5q0-2 2-2h3m8 0h3q2 0 2 2v3m0 8v3q0 2-2 2h-3m-8 0H5q-2 0-2-2v-3m4-4 3 3 7-7",
  edit:"M12 4H5q-2 0-2 2v13q0 2 2 2h13q2 0 2-2v-7 M9 15l1-4 9-9 3 3-9 9z",
  pencil:"m4 16 13-13 4 4-13 13-5 1z M14 6l4 4", copy:"M9 9h12v12H9z M15 5V3H3v12h2",
  file:"M5 2h9l5 5v15H5z M13 2v6h6 M9 12h6m-6 4h6",
  refresh:"M3 10a9 9 0 0 1 15-5l3 3 M21 3v5h-5 M21 14a9 9 0 0 1-15 5l-3-3 M3 21v-5h5",
  close:"M6 6l12 12M18 6 6 18", feedback:"M4 4h16v13H9l-5 4z M8 9h8m-8 4h5",
  good:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M7 12l3 3 7-7",
  bad:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M9 9l6 6m0-6-6 6",
  warn:"M12 3 2 21h20z M12 10v4m0 3v.2", info:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M12 11v6m0-10v.1",
  neutral:"M12 3v4m0 10v4m-9-9h4m10 0h4", arrow:"M6 18 18 6M7 6h11v11"
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
  for (const [k,v] of Object.entries({width:18,height:18,viewBox:"0 0 24 24",fill:"none",stroke:"currentColor","stroke-width":1.8,"stroke-linecap":"round","stroke-linejoin":"round","aria-hidden":true})) svg.setAttribute(k,v);
  const path = document.createElementNS(svg.namespaceURI,"path");
  path.setAttribute("d",shapes[name]); svg.append(path); return svg;
}
document.querySelectorAll("[data-icon]").forEach(n=>n.append(icon(n.dataset.icon)));
const samples = {
  mixed:"The return window is 30 days from delivery. Return shipping costs $10. We offer free doorstep pickup.",
  good:"The return window is 30 days from delivery. A receipt is required for returns.",
  missing:"The return window is 30 days from delivery.",
  review:"If unopened, returns and exchanges are allowed. We offer free doorstep pickup.",
  empty:"Thanks for asking!"
};
const verdicts = {supported:["Supported","good"],contradicted:["Contradicted","bad"],not_supported:["Not supported","warn"],needs_review:["Needs review","info"],missing:["Missing fact","warn"]};
const reasons = {correct:["Evidence matches the finding."],incorrect:["The verdict misses a condition.","The wrong passage was cited.","The claim was split incorrectly.","A required fact was misclassified."],unclear:["The policy needs clarification.","The draft needs more context."]};
let agent="", reviewer="", policy="returns", context=null, current=null, serial=0, editing=true, timer, target;
const answer=$("answer"), list=$("checklist");
function notify(message) {
  $("notice").textContent=message; $("notice").hidden=false;
  clearTimeout(timer); timer=setTimeout(()=>$("notice").hidden=true,3000);
}
function historyEvent(message,id) {
  const item=el("li",new Date().toLocaleTimeString()+" · "+message);
  item.append(el("small",id)); $("log").prepend(item);
}
async function post(route,fields={},token=agent) {
  const response=await fetch("/v1/"+route,{method:"POST",headers:{"Content-Type":"application/json",Authorization:"Bearer "+token},body:JSON.stringify({policy_id:policy,...fields}),signal:AbortSignal.timeout(4500)});
  const data=await response.json();
  if (!response.ok) throw new Error(data.code);
  return data;
}
function state(name,color,summary) {
  $("state").className=color; $("state").replaceChildren(icon(color),name);
  $("summary").textContent=summary;
  $("check").lastElementChild.textContent=name==="Unavailable"?"Retry check":"Check draft";
}
function mode(edit) {
  editing=edit; answer.hidden=!edit; $("preview").hidden=edit;
  $("edit").hidden=edit;
  $("count").textContent=Array.from(answer.value).length+" / 5,000 characters";
}
function invalidate(message="Draft changed. Check again to update the findings.", name="Out of date") {
  serial++; current=null; mode(true);
  $("export").hidden=true;
  $("results").replaceChildren(el("div",message,"empty"));
  $("total").textContent="0"; $("runId").textContent="";
  $("check").disabled=false;
  document.querySelectorAll(".linked").forEach(n=>n.classList.remove("linked"));
  state(name,name==="Unavailable"?"bad":"neutral",message);
}
function unavailable(error) {
  if(error.message==="busy")return invalidate("Demo busy. Retry in a minute.","Unavailable");
  if(error.message==="manual_review_required") return invalidate("Checks paused. Review the draft manually with the policy owner.","Unavailable");
  if(error.message==="unauthorized" && !$("custom").hidden) return invalidate("Session expired. Copy your draft and refresh this tab to start again.","Unavailable");
  if(error.message==="stale_revision") return invalidate("Policy changed. Check again using the latest revision.");
  const msg=error.message==="unauthorized"||error.message==="forbidden"?"Access denied. Check connection settings or request manual review.":"Check unavailable. Retry or review the draft manually.";
  invalidate(msg,"Unavailable");
}
function showContext(info,requested) {
  context=info;
  $("policyName").textContent=policy[0].toUpperCase()+policy.slice(1).replaceAll("_"," ")+" policy";
  $("version").textContent="v"+info.activation_sequence;
  $("version").title=info.policy_revision;
  list.replaceChildren(new Option("No checklist",""));
  for(const key of Object.keys(info.checklists)) list.add(new Option(key+" checklist",key));
  list.value=requested;
  if(requested && list.value!==requested) {
    list.add(new Option(requested+" (unavailable)",requested)); list.value=requested;
  }
  $("listName").textContent=list.selectedOptions[0].text;
  $("passages").replaceChildren(...info.passages.map((p,i)=>{
    const line=el("li",p.text); line.id="line"+i; line.tabIndex=-1; line.dataset.line=String(i+1).padStart(2,"0"); return line;
  }));
}
function same(a,b){return a.policy_revision===b.policy_revision && a.activation_sequence===b.activation_sequence && a.service_epoch===b.service_epoch;}
function slice(text,span) {
  return Number.isInteger(span.start) && Number.isInteger(span.end) && span.start>=0 && span.end>span.start && span.end<=text.length && text.slice(span.start,span.end).join("")===span.text;
}
function validate(data,draft,revision,selected) {
  const r=data.result, text=Array.from(draft), ref=Array.from(context.reference);
  if(!data.check_id || data.draft_revision!==revision || data.policy_id!==policy || data.checklist_id!==(selected||null) || !same(data,context) || !Array.isArray(r.claims) || data.finding_ids.length!==r.claims.length || r.schema_version!==data.schema_version) throw Error();
  if(context.profile==="extended") {
    if(r.schema_version!=="2.0" || ![r.flags,r.ignored,r.missing_fact_ids].every(Array.isArray) || !r.fact_statuses) throw Error();
    for(const id of context.checklists[selected]||[]) {
      const value=r.fact_statuses[id];
      if(!["satisfied","contradicted","absent","ambiguous"].includes(value) ||
          (value==="absent")!==r.missing_fact_ids.includes(id) ||
          (value==="ambiguous")!==r.flags.includes("ambiguous_fact:"+id)) throw Error();
    }
    for(const id of r.missing_fact_ids) if(!data.missing_finding_ids[id] || !context.facts.some(f=>f.id===id)) throw Error();
  } else if(r.schema_version!=="1.0") throw Error();
  r.claims.forEach((c,i)=>{
    if(!slice(text,c) || !c.finding_id || c.finding_id!==data.finding_ids[i] || !Object.hasOwn(verdicts,c.verdict) || !c.reason.trim() || !Array.isArray(c.evidence) || c.evidence.some(q=>!slice(ref,q)) || (["supported","contradicted"].includes(c.verdict) && !c.evidence.length)) throw Error();
  });
  let end=0;
  for(const span of [...r.claims,...(r.ignored||[])].sort((a,b)=>a.start-b.start)){
    if(!slice(text,span) || span.start<end || !/^(?:\s*,?\s*and\s+|\s*)$/i.test(text.slice(end,span.start).join(""))) throw Error();
    end=span.end;
  }
  if(text.slice(end).join("").trim()) throw Error();
}
function highlight(...nodes) {
  document.querySelectorAll(".linked").forEach(n=>n.classList.remove("linked"));
  nodes.filter(Boolean).forEach(n=>n.classList.add("linked"));
  const node=nodes[0];
  if(node){node.focus({preventScroll:true});node.scrollIntoView({block:"nearest"});}
}
function filter(only) {
  $("all").setAttribute("aria-pressed",String(!only)); $("issues").setAttribute("aria-pressed",String(only));
  $("results").querySelectorAll("article.good").forEach(n=>n.hidden=only);
}
function finding(c,i,mark) {
  const [title,color]=verdicts[c.verdict], card=el("article",null,color), labels=el("div",null,"labels");
  const badge=el("span",null,"badge"); badge.append(icon(color),title);
  const feedback=el("button",null,"simple feedback"); feedback.append(icon("feedback"),"Feedback");
  feedback.setAttribute("aria-label","Feedback on finding "+(i+1));
  feedback.onclick=()=>openFeedback(c,feedback);
  labels.append(el("span",String(i+1).padStart(2,"0"),"index"),badge,feedback);
  const claim=el("button",c.text,"claim"); card.append(labels,claim,el("p",c.reason));
  const lines=[];
  for(const q of c.evidence) {
    const n=context.passages.findIndex(p=>p.start===q.start && p.end===q.end);
    if(n<0) throw Error();
    const line=$("line"+n); lines.push(line);
    const btn=el("button",null,"quote"), label=el("span","Policy · "+String(n+1).padStart(2,"0"));
    label.append(icon("arrow")); btn.append(label,q.text); btn.onclick=()=>highlight(line,card,mark);
    card.append(btn);
  }
  claim.onclick=()=>highlight(mark||lines[0],card,...lines);
  if(mark) mark.onclick=()=>{filter(false);highlight(claim,card,mark,...lines);};
  $("results").append(card);
}
function render(data) {
  const r=data.result, missing=r.missing_fact_ids||[], flags=r.flags||[], chars=Array.from(answer.value);
  const review=!r.claims.length || flags.length || r.claims.some(c=>c.verdict==="needs_review");
  const issues=r.claims.filter(c=>c.verdict!=="supported").length+missing.length;
  const total=r.claims.length+missing.length;
  $("total").textContent=total;
  $("results").replaceChildren(); $("preview").replaceChildren();
  let end=0;
  r.claims.forEach((c,i)=>{
    const mark=el("button",c.text,verdicts[c.verdict][1]);
    mark.setAttribute("aria-label",verdicts[c.verdict][0]+": "+c.text);
    $("preview").append(chars.slice(end,c.start).join(""),mark); end=c.end;
    finding(c,i,mark);
  });
  $("preview").append(chars.slice(end).join(""));
  missing.forEach((id,i)=>{
    const fact=context.facts.find(f=>f.id===id);
    finding({verdict:"missing",text:"Missing disclosure: "+id,reason:"The selected checklist requires this policy statement.",evidence:[fact],finding_id:data.missing_finding_ids[id]},r.claims.length+i);
  });
  if(r.ignored?.length) $("results").append(el("p","Ignored greeting: "+r.ignored.map(s=>s.text).join(" "),"empty"));
  for(const flag of flags) $("results").prepend(el("div",flag==="no_claims"?"No factual claims found. Review this draft manually.":"Check ambiguous coverage of "+flag.split(":").pop()+".","empty"));
  filter(false); $("issues").disabled=!issues && !flags.length; mode(false);
  const status=review?"Review":issues?"Revise":"Checked";
  state(status,review?"info":issues?"warn":"good",review?"A reviewer needs to resolve this draft.":issues?
    issues+" of "+total+" findings "+(issues===1?"needs":"need")+" attention before sending.":"All claims match the selected policy.");
  $("runId").textContent="Check "+data.check_id.slice(0,8)+" · "+data.profile+" profile";
  $("runId").title=data.check_id;
  historyEvent(status+" · Policy v"+data.activation_sequence+" · "+total+" findings",data.check_id);
  current=data;
  $("export").hidden=false;
}
async function run() {
  if(!agent) return $("connect").showModal();
  const draft=answer.value, selected=list.value;
  if(!draft.trim() || Array.from(draft).length>5000) return invalidate("Enter a draft of 1 to 5,000 characters.");
  invalidate("Checking this draft…","Checking");
  const ticket=serial, revision=crypto.randomUUID();
  $("check").disabled=true;
  try {
    const info=await post("review/context");
    if(ticket!==serial) return;
    showContext(info,selected);
    if(selected && !info.checklists[selected]) return invalidate("Checklist unavailable. Choose an active checklist.");
    const data=await post("checks",{answer:draft,draft_revision:revision,policy_revision:info.policy_revision,checklist_id:selected||null});
    if(ticket!==serial) return;
    const head=await post("review/version");
    if(ticket!==serial) return;
    if(!same(data,head) || !same(info,head)) return invalidate("Policy changed. Check the latest policy.");
    validate(data,draft,revision,selected);
    render(data);
  } catch(error){if(ticket===serial) unavailable(error);}
  finally{if(ticket===serial) $("check").disabled=false;}
}
async function monitor(){
  const pin=current;
  if(!pin || document.hidden) return;
  try{
    const version=await post("review/version");
    if(pin===current && !same(version,pin)) invalidate("Policy changed. Check the latest policy.");
  } catch(error){if(pin===current) unavailable(error);}
}
function explanation(){
  $("explanation").replaceChildren(...reasons[$("label").value].map(s=>new Option(s,s)));
}
function openFeedback(c,button){
  if(!reviewer){notify("Connect a reviewer token in settings.");return;}
  target={check:current.check_id, finding:c.finding_id, button};
  $("subject").textContent=c.text; $("feedbackError").textContent="";
  $("label").value="correct"; explanation(); $("feedback").showModal();
}
$("label").onchange=explanation;
$("correction").onsubmit=async e=>{
  e.preventDefault();
  const pin=target, label=$("label").value; $("save").disabled=true;
  try{
    const saved=await post("checks/"+pin.check+"/feedback",{finding_id:pin.finding,label,explanation:$("explanation").value},reviewer);
    historyEvent("Feedback saved · "+label+" · Check "+pin.check.slice(0,8),saved.correction_id);
    if(target===pin){$("feedback").close();pin.button.textContent="Feedback saved";notify("Feedback saved for human review.");}
  }catch{$("feedbackError").textContent="Feedback was not saved. Check reviewer access and retry.";}
  finally{$("save").disabled=false;}
};
$("check").onclick=run;
$("edit").onclick=()=>{mode(true);answer.focus();};
answer.oninput=()=>invalidate();
answer.onkeydown=e=>{if(e.key==="Enter" && (e.metaKey||e.ctrlKey)){e.preventDefault();run();}};
$("copy").onclick=async()=>{try{await navigator.clipboard.writeText(answer.value);notify("Draft copied.");}catch{mode(true);answer.select();notify("Press Ctrl+C to copy.");}};
$("issues").onclick=()=>filter(true); $("all").onclick=()=>filter(false);
$("example").onchange=e=>{
  const value=e.target.value; if(!value)return;
  policy="returns"; answer.value=samples[value]; e.target.value="";
  list.replaceChildren(new Option("No checklist",""),new Option("returns checklist","returns"));
  list.value=value==="missing"?"returns":""; run();
};
list.onchange=()=>{$("listName").textContent=list.selectedOptions[0].text;invalidate("Checklist changed. Check the draft again.");};
$("refresh").onclick=async()=>{
  invalidate("Policy refreshed. Check the draft again.");
  const pin=serial;
  try{const info=await post("review/context"); if(pin===serial) showContext(info,list.value);}
  catch(error){if(pin===serial) unavailable(error);}
};
$("activity").onclick=()=>{$("history").showModal();};
$("settings").onclick=()=>$("connect").showModal();
$("review").onclick=()=>{if(editing)answer.focus();else $("edit").focus();};
$("export").onclick=async()=>{
  const saved=current;
  if(!saved)return;
  await monitor();
  if(current!==saved)return;
  const a=el("a");
  const url=URL.createObjectURL(new Blob([JSON.stringify(saved,null,2)],{type:"application/json"}));
  a.href=url;a.download="claimcheck-"+saved.check_id.slice(0,8)+".json";
  a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
};

const ref=$("referenceText"), draft=$("draftText"), profile=$("profile");
let choicesVersion=0;
function resetChoices(){
  choicesVersion++;
  $("choices").replaceChildren();$("choices").hidden=true;
  $("chooseFacts").setAttribute("aria-expanded","false");
  $("trialError").textContent="";
}
function setProfile(){
  resetChoices();
  $("chooseFacts").hidden=profile.value==="core";
  $("modeHint").textContent=profile.value==="core"?
    "Core matches whole statements after whitespace and final-period normalization. No checklist.":
    "Extended checks exact wording and recognizes some English conflicts. Paraphrases may need review.";
}
profile.onchange=setProfile;
ref.oninput=resetChoices;
function inputError(){
  if(!ref.value.trim() || ref.value.includes("\0")) return "Enter a plain-text policy.";
  if($("hosted") && Array.from(ref.value).length>12000)return "Demo policies can contain up to 12,000 characters.";
  if(Array.from(ref.value).length>100000) return "Policy exceeds 100,000 characters.";
  return "";
}
async function chooseFacts(selected=[]){
  const error=inputError();
  if(error){$("trialError").textContent=error;return;}
  resetChoices();
  const pin=choicesVersion;
  try{
    const {statements}=await post("trial/preview",{reference:ref.value});
    if(pin!==choicesVersion) return;
    const frag=document.createDocumentFragment();
    for(const item of statements){
      const row=el("label"), box=el("input");
      box.type="checkbox";box.value=item.id;box.checked=selected.includes(item.id);
      row.append(box,el("span",item.text));frag.append(row);
    }
    $("choices").replaceChildren(frag);$("choices").hidden=false;
    $("chooseFacts").setAttribute("aria-expanded","true");
  }catch{$("trialError").textContent="Could not list statements. Check the policy and try again.";}
}
$("chooseFacts").onclick=()=>$("choices").hidden?chooseFacts():resetChoices();
$("custom").onclick=()=>{
  if(policy==="custom" && context){
    ref.value=context.reference;draft.value=answer.value;profile.value=context.profile;
    setProfile();
    if(list.value && context.checklists[list.value]) chooseFacts(context.checklists[list.value]);
  } else if(!ref.value) {profile.value="extended";setProfile();}
  $("trialError").textContent="";$("trial").showModal();ref.focus();
};
$("clearInputs").onclick=()=>{ref.value="";draft.value="";resetChoices();ref.focus();};
function loadFile(button,field,control,max){
  $(button).onclick=()=>$(field).click();
  $(field).onchange=async e=>{
    const file=e.target.files[0]; if(!file)return;
    e.target.value="";
    try{
      if(file.size>4*max+3) throw Error();
      const text=new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer());
      if(!text.trim() || text.includes("\0") || Array.from(text).length>max)throw Error();
      control.value=text;
      if(control===ref)resetChoices();
      $("trialError").textContent="";
    }catch{$("trialError").textContent="Choose a nonempty UTF-8 text file up to "+max.toLocaleString()+" characters.";}
  };
}
loadFile("loadPolicy","policyFile",ref,100000);
loadFile("loadDraft","draftFile",draft,5000);
$("trialForm").onsubmit=async e=>{
  e.preventDefault();
  const ids=Array.from($("choices").querySelectorAll("input")).filter(c=>c.checked).map(c=>c.value);
  const error=inputError() || ((!draft.value.trim() || draft.value.includes("\0") || Array.from(draft.value).length>5000)?"Enter a draft of 1 to 5,000 characters.":"") || (ids.length>50?"Choose at most 50 required statements.":"");
  if(error){$("trialError").textContent=error;return;}
  $("applyPolicy").disabled=true;
  const pendingDraft=draft.value;
  try{
    const info=await post("trial/policy",{reference:ref.value,profile:profile.value,required_ids:ids});
    policy="custom";answer.value=pendingDraft;
    showContext(info,ids.length?"required":"");
    $("trial").close();
    await run();
  }catch(error){$("trialError").textContent=error.message==="unauthorized"?"Session expired. Refresh and retry.":"Could not use this policy. Check the text and retry.";}
  finally{$("applyPolicy").disabled=false;}
};
document.querySelectorAll("[data-close]").forEach(b=>b.onclick=()=>b.closest("dialog").close());
$("login").onsubmit=async e=>{
  e.preventDefault(); $("connect").close();
  agent=$("agent").value; reviewer=$("reviewer").value; policy=$("policy").value;
  answer.value=""; $("workspace").textContent="Local workspace"; $("sampleBox").hidden=true;
  $("agent").value=$("reviewer").value="";
  $("log").replaceChildren(); $("passages").replaceChildren(); $("policyName").textContent=$("version").textContent="";
  list.replaceChildren(); $("listName").textContent="No checklist"; context=null;
  invalidate("Enter a draft to check.");
  const pin=serial;
  try{const info=await post("review/context"); if(pin===serial) showContext(info,"");}
  catch(error){if(pin===serial) unavailable(error);}
};
async function start(){
  const hosted=Boolean($("hosted"));
  if(hosted){$("settings").hidden=true;$("check").disabled=true;}
  try{
    const r=await fetch("/demo-session",{method:"POST",headers:{"X-ClaimCheck-Demo":"1"}});
    if(!r.ok) throw Error();
    const session=await r.json();
    agent=reviewer=session.token; $("check").disabled=false;
    $("custom").hidden=!session.custom;
    $("settings").hidden=Boolean(session.custom);
    $("workspace").textContent=hosted?"Public demo":"Local trial"; $("sampleBox").hidden=false;
    answer.value=samples.mixed;
    await run();
  }catch{if(hosted)return invalidate("Demo busy or offline. Refresh in a minute.","Unavailable");invalidate("Connect to your local workspace.");$("connect").showModal();}
  setInterval(monitor,5000);
  document.addEventListener("visibilitychange",monitor);
}
start();
