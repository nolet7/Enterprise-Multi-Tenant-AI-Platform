"use strict";
const $=id=>document.getElementById(id);
const val=id=>$(id).value;
const text=(id,value)=>{$(id).textContent=String(value??"");};
const el=(tag,value,cls)=>{const e=document.createElement(tag);if(value!==undefined)e.textContent=String(value);if(cls)e.className=cls;return e;};
let token="", me=null, generation=0, apps=[], agents=[], detail=null, models=[], currentPage="overview", busy=false;
let editing=false, passwordSession=false;
const isManager=()=>me&&me.role!=="viewer";
const isAdmin=()=>me&&me.role==="tenant_admin";
const appPath=()=>{if(!val("appSelect"))throw Error("Create or select an application first.");return "/v1/apps/"+encodeURIComponent(val("appSelect"));};
const agentPath=()=>{if(!val("agentSelect"))throw Error("Select an agent first.");return appPath()+"/agents/"+encodeURIComponent(val("agentSelect"));};
const timeDisplay=t=>new Date(t*1000).toLocaleString();
const money=v=>v==null?"Not set":(v/1000000).toLocaleString("en-US",{style:"currency",currency:"USD",maximumFractionDigits:6});
function options(id,items,selected="",placeholder=""){const s=$(id);s.replaceChildren();if(placeholder)s.add(new Option(placeholder,""));for(const item of items)s.add(new Option(item.label,String(item.value)));if([...s.options].some(o=>o.value===String(selected)))s.value=String(selected);}
function status(message,error=false){const target=me?"status":"loginStatus";text(target,message);$(target).classList.toggle("error",error);}
async function api(path,method="GET",body){
  if(!token)throw Error("Connect first.");
  const session=generation;
  const response=await fetch(path,{method,headers:{Authorization:"Bearer "+token,"Content-Type":"application/json"},body:body===undefined?undefined:JSON.stringify(body),cache:"no-store"});
  if(session!==generation)throw Error("Session changed.");
  const result=await response.json().catch(()=>({detail:"Unexpected server response"}));
  if(!response.ok)throw Error(typeof result.detail==="string"?result.detail:JSON.stringify(result.detail));
  return result;
}
async function task(fn,message="Done."){if(busy)return;busy=true;document.body.setAttribute("aria-busy","true");status("Working…");const selected=[...document.querySelectorAll("button:not(:disabled)")];for(const b of selected)if(b.id!=="disconnect")b.disabled=true;try{await fn();status(message);}catch(e){status(e.message,true);}finally{busy=false;document.body.removeAttribute("aria-busy");for(const b of selected)b.disabled=false;}}
function page(id){if((["builder","deployments"].includes(id)&&!isManager())||(id==="governance"&&!isAdmin()))id="overview";currentPage=id;if(id!=="governance"){$("credential").hidden=true;text("credential","");}for(const p of document.querySelectorAll(".page"))p.hidden=p.id!==id;for(const b of document.querySelectorAll("nav button"))b.classList.toggle("active",b.dataset.page===id);text("pageTitle",({overview:"Overview",builder:"Agent builder",deployments:"Deployments",playground:"Playground",catalog:"Published agents",knowledge:"Knowledge base",governance:"Governance & cost"})[id]);}
function roles(){for(const e of document.querySelectorAll(".manage"))e.hidden=!isManager();for(const e of document.querySelectorAll(".admin"))e.hidden=!isAdmin();for(const o of $("runEnv").options)o.disabled=!isManager()&&o.value!=="production";if(!isManager())$("runEnv").value="production";}
function clearSensitive(){passwordSession=false;$("passwordForm").reset();token="";me=null;generation++;apps=[];agents=[];detail=null;models=[];editing=false;$("loginForm").reset();for(const form of document.querySelectorAll("#shell form"))form.reset();for(const id of ["appSelect","agentSelect","versionSelect","releaseVersion","identitySelect","model"])$(id).replaceChildren();for(const id of ["registry","catalogList","pipeline","releases","runs","docs","answer","evalResult","previewResult","costSummary","grants","actions","credential","auditResult","jobResult","testCases","status","loginStatus"])$(id).replaceChildren();$("credential").hidden=true;$("jobResult").hidden=true;$("shell").hidden=true;$("login").hidden=false;$("disconnect").hidden=true;text("roleBadge","Disconnected");}
$("disconnect").addEventListener("click",async()=>{try{if(passwordSession&&token)await api("/v1/studio/password-logout","POST");}catch(e){/* clear local credentials even if remote revocation fails */}finally{clearSensitive();}});
async function connectCredential(value){
  token=value;generation++;
  try{me=await api("/v1/me");models=await api("/v1/models");$("login").hidden=true;$("shell").hidden=false;$("disconnect").hidden=false;text("roleBadge",me.role.replaceAll("_"," "));roles();options("model",models.map(m=>({label:m.id,value:m.id})), "local-evidence");await refreshApps();page("overview");}catch(e){clearSensitive();throw e;}
}
$("loginForm").addEventListener("submit",event=>{event.preventDefault();const value=val("token").trim();$("token").value="";task(()=>connectCredential(value),"Connected.");});
async function refreshApps(selected=val("appSelect")){apps=await api("/v1/apps");options("appSelect",apps.map(a=>({label:a.name,value:a.id})),selected,"Choose an application");if(!val("appSelect")&&apps.length)$("appSelect").value=apps[0].id;await refreshAgents();}
async function refreshAgents(selected=val("agentSelect")){const a=apps.find(x=>x.id===val("appSelect"));text("workspaceLabel",a?a.name:"No application selected");agents=a?await api(appPath()+"/agents"):[];options("agentSelect",agents.map(x=>({label:x.name,value:x.id})),selected,"Choose an agent");if(!val("agentSelect")&&agents.length)$("agentSelect").value=agents[0].id;await refreshDetail();renderRegistry();}
async function refreshDetail(){detail=null;if(val("agentSelect")&&isManager())detail=await api(agentPath());editing=!!detail;const selected=val("versionSelect");options("versionSelect",detail?detail.versions.map(v=>({label:"v"+v.version,value:v.version})):[],selected);options("releaseVersion",detail?detail.versions.map(v=>({label:"v"+v.version,value:v.version})):[],selected);if(detail&&val("versionSelect"))await loadVersion();else resetBuilder();renderDeployment();text("versionCount",detail?detail.versions.length:"—");text("answer","Run a deployed version to see its response and evidence.");}
function renderRegistry(){text("agentCount",agents.length);text("prodCount",agents.filter(a=>a.deployments.some(d=>d.environment==="production")).length);text("registryNote",isManager()?"All accessible agents":"Published production agents");const container=$("registry");container.replaceChildren();if(!agents.length){container.append(el("p","No agents in this workspace yet.","empty"));return;}for(const a of agents){const c=el("article",undefined,"agent-card");c.append(el("strong",a.name),el("span",a.deployments.length?a.deployments.map(d=>d.environment+" v"+d.version).join(" • "):"Not deployed","muted"));const b=el("button",isManager()?"Manage agent":"Open agent","secondary");b.addEventListener("click",()=>task(async()=>{$("agentSelect").value=a.id;await refreshDetail();page(isManager()?"builder":"playground");}));c.append(b);container.append(c);}}
function resetBuilder(){editing=false;$("agentForm").reset();$("agentName").disabled=false;text("saveVersion","Create agent & version 1");$("testCases").replaceChildren();addCase({expect_sources:true});addCase({expect_sources:false});drawWorkflow();}
function addCase(config={}){if($("testCases").children.length>=20)throw Error("Maximum twenty cases. Use queued evaluation for more than five.");const box=el("div",undefined,"case");const question=el("input");question.required=true;question.maxLength=2000;question.value=config.question||"";question.placeholder="Evaluation question";question.setAttribute("aria-label","Evaluation question");const lab=el("label","Question");lab.append(question);const fields=el("div",undefined,"fields");const expect=el("select");expect.add(new Option("Expect evidence","true"));expect.add(new Option("Expect no evidence","false"));expect.value=String(config.expect_sources!==false);expect.setAttribute("aria-label","Expected evidence");const phrase=el("input");phrase.maxLength=200;phrase.placeholder="Expected answer phrase";phrase.value=config.answer_contains||"";phrase.setAttribute("aria-label","Expected answer phrase");fields.append(expect,phrase);const b=el("button","Remove case","secondary");b.type="button";b.addEventListener("click",()=>{if($("testCases").children.length>2)box.remove();else status("At least two cases are required.",true);});box.append(lab,fields,b);$("testCases").append(box);}
function specFromForm(){return {description:val("description"),instructions:val("instructions"),model:val("model"),max_tokens:Number(val("maxTokens")),workflow:val("workflow"),tests:[...$("testCases").children].map(c=>({question:c.querySelector("input").value,expect_sources:c.querySelector("select").value==="true",answer_contains:c.querySelectorAll("input")[1].value}))};}
function drawWorkflow(){text("workflowView",val("workflow")==="grounded_qa"?"Retrieve authorized evidence → Grounded answer → Return":"Retrieve authorized evidence → Grounded answer → Human-approved ticket → Transactional outbox");}
async function loadVersion(){const v=await api(agentPath()+"/versions/"+encodeURIComponent(val("versionSelect")));editing=true;$("agentName").value=detail.name;$("agentName").disabled=true;for(const [id,key] of [["description","description"],["instructions","instructions"],["model","model"],["maxTokens","max_tokens"],["workflow","workflow"]])$(id).value=v.spec[key];$("testCases").replaceChildren();v.spec.tests.forEach(addCase);text("saveVersion","Save as new immutable version");drawWorkflow();renderEval(v.evaluation);text("previewResult","No preview yet.");}
function renderEval(e){const box=$("evalResult");box.replaceChildren();if(!e){box.append(el("p","Not evaluated yet."));return;}box.append(el("strong",e.state.toUpperCase(),e.state==="passed"?"good":"bad"),el("p","Knowledge revision "+e.knowledge_revision+(detail&&detail.knowledge_revision!==e.knowledge_revision?" (stale)":"")));for(const r of e.results)box.append(el("p","Case "+r.case+": "+(r.passed?"PASS":"FAIL")+(r.error?" — "+r.error:""),r.passed?"good":"bad"));}
function renderDeployment(){const pipe=$("pipeline");pipe.replaceChildren();const history=$("releases"),runs=$("runs");history.replaceChildren();runs.replaceChildren();for(const env of ["development","staging","production"]){const d=detail?.deployments.find(x=>x.environment===env);const stage=el("div",undefined,"stage");stage.append(el("strong",env[0].toUpperCase()+env.slice(1)),el("span",d?"v"+d.version+" · release "+d.revision+(d.knowledge_revision!==detail.knowledge_revision?" · stale knowledge":" · knowledge "+d.knowledge_revision):"Not deployed","muted"));pipe.append(stage);}for(const r of detail?.releases||[]){const tr=el("tr");for(const x of [r.environment,"v"+r.version,r.operation,r.state])tr.append(el("td",x));const td=el("td");if(isAdmin()&&r.state==="pending"&&r.requester!==me.id){for(const decision of ["approve","reject"]){const b=el("button",decision==="approve"?"Approve":"Reject",decision==="reject"?"secondary":"");b.addEventListener("click",()=>task(async()=>{await api(agentPath()+"/releases/"+encodeURIComponent(r.id)+"/review","POST",{decision});await refreshAgents();},"Release reviewed."));td.append(b);}}else td.textContent=r.state==="pending"?"Independent admin required":"—";tr.append(td);history.append(tr);}for(const r of detail?.runs||[]){const tr=el("tr");for(const x of [r.environment,"v"+r.version,r.status,r.latency_ms+" ms",timeDisplay(r.created)])tr.append(el("td",x));runs.append(tr);}}
function renderAnswer(response,target="answer"){const box=$(target);box.replaceChildren();box.append(el("strong","Version "+response.version+" · "+response.environment));const raw=response.result, data=raw.result||raw;box.append(el("p",data.answer||raw.state||"Run completed."));for(const s of data.sources||[]){const item=el("div",undefined,"source");item.append(el("strong",s.title||"Evidence"),el("p",s.text));box.append(item);}if(data.approval)box.append(el("p","Approval request: "+data.approval.id+" — "+data.approval.state));}
async function refreshDocs(){const box=$("docs");box.replaceChildren();if(!val("appSelect"))return;const docs=await api(appPath()+"/documents");for(const d of docs){const item=el("div",undefined,"list-item");item.append(el("span",d.title));if(isManager()){const b=el("button","Delete","secondary");b.addEventListener("click",()=>{if(confirm("Delete this document from the application?"))task(async()=>{await api(appPath()+"/documents/"+encodeURIComponent(d.id),"DELETE");await refreshDocs();},"Document deleted.");});item.append(b);}box.append(item);}if(!docs.length)box.append(el("p","No documents yet.","empty"));}
async function refreshGovernance(){if(!isAdmin())return;const identities=await api("/v1/identities");options("identitySelect",identities.filter(i=>i.active).map(i=>({label:i.role+" — "+i.id.slice(0,10),value:i.id})),val("identitySelect"));if(val("appSelect")){const grants=await api(appPath()+"/grants");text("grants",grants.length?grants.map(g=>g.identity).join("\n"):"No explicit grants.");}await refreshCosts();}
async function refreshCosts(){const d=await api("/v1/finops/summary");const t=d.totals;text("costSummary",["Month: "+d.month,"Estimated: "+money(t.estimated),"Reconciled: "+money(t.reconciled),"Held: "+money(t.held),"Exposure: "+money(t.exposure_micros),"Monthly budget: "+money(t.monthly_budget_micros),"Unresolved charges: "+t.unresolved,"",...d.by_application.map(a=>a.name+" — "+money(a.estimated+a.held+a.reconciled)+" / "+money(a.monthly_budget_micros))].join("\n"));}
async function refreshActions(){const list=await api("/v1/actions");const box=$("actions");box.replaceChildren();for(const a of list.filter(a=>!val("appSelect")||a.app===val("appSelect"))){const item=el("div",undefined,"list-item");const info=el("div");info.append(el("strong",a.payload),el("p",a.state+" · "+a.id,"muted"));item.append(info);if(a.state==="pending"&&a.requester!==me.id){for(const decision of ["approve","reject"]){const b=el("button",decision,"secondary");b.addEventListener("click",()=>task(async()=>{await api("/v1/actions/"+encodeURIComponent(a.id)+"/"+decision,"POST");await refreshActions();}));item.append(b);}}box.append(item);}if(!box.children.length)box.append(el("p","No action proposals.","empty"));}
for(const b of document.querySelectorAll("nav button"))b.addEventListener("click",()=>task(async()=>{page(b.dataset.page);if(currentPage==="knowledge")await refreshDocs();if(currentPage==="catalog")await refreshCatalog();if(currentPage==="governance"){await refreshGovernance();await refreshActions();}}));
$("refresh").addEventListener("click",()=>task(refreshApps));
$("appSelect").addEventListener("change",()=>task(async()=>{await refreshAgents("");if(currentPage==="knowledge")await refreshDocs();if(currentPage==="catalog")await refreshCatalog();if(currentPage==="governance"){await refreshGovernance();await refreshActions();}}));
$("agentSelect").addEventListener("change",()=>task(refreshDetail));
$("appForm").addEventListener("submit",e=>{e.preventDefault();task(async()=>{const a=await api("/v1/apps","POST",{name:val("appName")});$("appName").value="";await refreshApps(a.id);},"Application created.");});
$("newAgent").addEventListener("click",()=>{resetBuilder();page("builder");});
$("resetBuilder").addEventListener("click",resetBuilder);
$("addCase").addEventListener("click",()=>{try{addCase();}catch(e){status(e.message,true);}});
$("workflow").addEventListener("change",drawWorkflow);
$("loadVersion").addEventListener("click",()=>task(loadVersion));
$("versionSelect").addEventListener("change",()=>task(loadVersion));
$("agentForm").addEventListener("submit",e=>{e.preventDefault();task(async()=>{const spec=specFromForm();let result;if(editing)result=await api(agentPath()+"/versions","POST",spec);else result=await api(appPath()+"/agents","POST",{name:val("agentName"),spec});await refreshAgents(result.id||val("agentSelect"));$("versionSelect").value=String(result.version);await loadVersion();page("builder");},"Immutable version saved.");});
$("previewForm").addEventListener("submit",e=>{e.preventDefault();task(async()=>{const response=await api(agentPath()+"/versions/"+encodeURIComponent(val("versionSelect"))+"/preview","POST",{question:val("previewQuestion")});renderAnswer(response,"previewResult");},"Preview completed.");});
$("evaluate").addEventListener("click",()=>task(async()=>{const e=await api(agentPath()+"/versions/"+encodeURIComponent(val("versionSelect"))+"/evaluate","POST");renderEval(e);if(e.state!=="passed")throw Error("Evaluation did not pass.");},"Evaluation passed."));
$("releaseForm").addEventListener("submit",e=>{e.preventDefault();task(async()=>{const environment=val("releaseEnv");const revision=detail?.deployments.find(d=>d.environment===environment)?.revision||0;const r=await api(agentPath()+"/releases","POST",{version:Number(val("releaseVersion")),environment,expected_revision:revision,operation:val("releaseOp")});await refreshAgents();status(r.state);}, "Release submitted. Review pipeline status.");});
$("runForm").addEventListener("submit",e=>{e.preventDefault();task(async()=>{const response=await api(agentPath()+"/run","POST",{environment:val("runEnv"),question:val("question"),ticket_title:isManager()?val("ticketTitle"):"",idempotency_key:isManager()?val("runKey"):""});renderAnswer(response);},"Agent run completed.");});
$("docForm").addEventListener("submit",e=>{e.preventDefault();task(async()=>{await api(appPath()+"/documents","POST",{title:val("docTitle"),text:val("docText")});$("docForm").reset();await refreshDocs();},"Document ingested.");});
$("queueDoc").addEventListener("click",()=>{if(!$("docForm").reportValidity())return;task(async()=>{await api(appPath()+"/ingestion-jobs","POST",{title:val("docTitle"),text:val("docText")});$("docForm").reset();},"Ingestion queued.");});
$("jobs").addEventListener("click",()=>task(async()=>{$("jobResult").hidden=false;text("jobResult",JSON.stringify(await api("/v1/ingestion-jobs"),null,2));}));
$("cost").addEventListener("click",()=>task(refreshCosts));
$("identityForm").addEventListener("submit",e=>{e.preventDefault();task(async()=>{const r=await api("/v1/identities","POST",{role:val("newRole")});$("credential").hidden=false;text("credential","Copy securely now — this token is shown only once:\n"+r.token+"\nIdentity: "+r.identity_id);await refreshGovernance();},"Credential created.");});
$("grant").addEventListener("click",()=>task(async()=>{await api(appPath()+"/grants/"+encodeURIComponent(val("identitySelect")),"PUT");await refreshGovernance();},"Application access granted."));
$("revokeGrant").addEventListener("click",()=>task(async()=>{await api(appPath()+"/grants/"+encodeURIComponent(val("identitySelect")),"DELETE");await refreshGovernance();},"Application access removed."));
$("actionRefresh").addEventListener("click",()=>task(refreshActions));
$("audit").addEventListener("click",()=>task(async()=>text("auditResult",JSON.stringify(await api("/v1/audit"),null,2))));

$("revokeIdentity").addEventListener("click",()=>{if(val("identitySelect")&&confirm("Revoke this credential across the department?"))task(async()=>{await api("/v1/identities/"+encodeURIComponent(val("identitySelect")),"DELETE");await refreshGovernance();},"Credential revoked.");});

async function refreshCatalog(){
  const box=$("catalogList");box.replaceChildren();
  const agents=await api("/v1/studio/catalog");
  for(const a of agents){const card=el("article",undefined,"agent-card");card.append(el("strong",a.name),el("p",a.application+" · production v"+a.version,"muted"),el("p",a.ready?"Ready":"Knowledge stale",a.ready?"good":"bad"));const b=el("button","Open in playground");b.disabled=!a.ready;b.addEventListener("click",()=>task(async()=>{$("appSelect").value=a.app;await refreshAgents(a.id);$("runEnv").value="production";page("playground");}));card.append(b);box.append(card);}
  if(!agents.length)box.append(el("p","No published agents in authorized applications.","empty"));
}
$("refreshCatalog").addEventListener("click",()=>task(refreshCatalog));
$("queueEvaluation").addEventListener("click",()=>task(async()=>{const e=await api(agentPath()+"/versions/"+encodeURIComponent(val("versionSelect"))+"/evaluation-jobs","POST");renderEval({...e,results:[]});},"Evaluation queued. A dedicated worker processes cases."));
$("refreshEvaluation").addEventListener("click",()=>task(loadVersion));
const b64url=bytes=>btoa(String.fromCharCode(...bytes)).replaceAll("+","-").replaceAll("/","_").replaceAll("=","");
async function configureSSO(){
  try{
    const config=await fetch("/v1/studio/sso-config",{cache:"no-store"}).then(r=>r.json());
    if(!config.enabled)return;
    $("enterpriseSSO").hidden=false;
    $("enterpriseSSO").addEventListener("click",()=>task(async()=>{
      const verifier=b64url(crypto.getRandomValues(new Uint8Array(32)));
      const state=b64url(crypto.getRandomValues(new Uint8Array(32)));
      const challenge=b64url(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(verifier))));
      sessionStorage.setItem("lsk_oidc_transaction",JSON.stringify({verifier,state,created:Date.now(),issuer:config.issuer}));
      const url=new URL(config.authorization_endpoint);
      url.search=new URLSearchParams({response_type:"code",client_id:config.client_id,redirect_uri:config.redirect_uri,scope:config.scope,state,code_challenge:challenge,code_challenge_method:"S256"}).toString();
      location.assign(url.toString());
    }));
    const search=new URLSearchParams(location.search);
    if(!search.has("code")&&!search.has("error"))return;
    history.replaceState(null,"",location.pathname);
    const transaction=JSON.parse(sessionStorage.getItem("lsk_oidc_transaction")||"null");sessionStorage.removeItem("lsk_oidc_transaction");
    if(!transaction||Date.now()-transaction.created>300000||transaction.state!==search.get("state")||transaction.issuer!==config.issuer||(search.has("iss")&&search.get("iss")!==config.issuer)||search.has("error"))throw Error("Enterprise sign-in failed or expired. Try again.");
    const response=await fetch(config.token_endpoint,{method:"POST",headers:{"Content-Type":"application/x-www-form-urlencoded"},body:new URLSearchParams({grant_type:"authorization_code",client_id:config.client_id,redirect_uri:config.redirect_uri,code:search.get("code"),code_verifier:transaction.verifier}),cache:"no-store",redirect:"error"});
    if(!response.ok)throw Error("Identity provider token exchange failed.");
    const tokens=await response.json();
    if(!tokens.access_token||String(tokens.token_type).toLowerCase()!=="bearer")throw Error("Identity provider returned no bearer access token.");
    await task(()=>connectCredential(tokens.access_token),"Connected.");
  }catch(e){status("SSO: "+e.message,true);}
}
configureSSO();
async function configurePasswordLogin(){
  try {
    const config=await fetch("/v1/studio/password-config",{cache:"no-store"}).then(r=>r.json());
    if(!config.enabled)return;
    $("passwordForm").hidden=false;$("loginForm").hidden=true;$("tokenToggle").hidden=false;
    text("loginHint","Sign in with your departmental username and password.");
    $("tokenToggle").addEventListener("click",()=>{
      const showToken=$("loginForm").hidden;
      $("loginForm").hidden=!showToken;$("passwordForm").hidden=showToken;
      text("tokenToggle",showToken?"Use username and password instead":"Use access token instead");
    });
    $("passwordForm").addEventListener("submit",event=>{
      event.preventDefault();
      const username=val("username").trim(),password=val("password");
      $("password").value="";
      task(async()=>{
        const r=await fetch("/v1/studio/password-login",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({username,password}),cache:"no-store"});
        const result=await r.json();
        if(!r.ok)throw Error(typeof result.detail==="string"?result.detail:"Sign-in failed");
        await connectCredential(result.access_token);passwordSession=true;
      },"Connected.");
    });
  } catch(e){/* token and enterprise SSO are still available */}
}
configurePasswordLogin();
