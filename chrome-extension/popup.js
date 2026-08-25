const $ = (selector) => document.querySelector(selector);
let currentState = null;
let lastFollowedSequence = null;
let metadataTimer = null;

function send(message){return chrome.runtime.sendMessage(message)}
function escapeHtml(value){return String(value||"").replace(/[&<>'"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;",'"':"&quot;"})[c])}
function actionLabel(action){return({click:"点击",input:"输入",change:"修改",check:"勾选",keydown:"按键","file-select":"选择文件",scroll:"滚动",business:"业务节点"})[action]||action}
function intentLabel(intent){return({always:"总是执行","ensure-selected":"已满足则跳过","conditional-choice":"整个选择流程按条件跳过","wait-until-enabled":"等待可用后执行",optional:"可选，找不到则跳过","manual-confirm":"需要人工确认","upload-file":"上传文件变量","variable-input":"配置变量输入","loop-start":"循环开始","loop-end":"循环结束",checkpoint:"阶段检查点","wait-condition":"等待业务条件","navigation-scroll":"仅用于页面导航"})[intent]||intent}
function contractSummary(contract){if(!contract?.businessIntent)return"导出时自动生成状态信息";return`${contract.businessIntent} → ${contract.successState?.description||"待补目标状态"}`}

const INTENTS=[
  ["always","总是执行"],["ensure-selected","已满足则跳过"],["conditional-choice","整个下拉流程按条件跳过"],
  ["wait-until-enabled","等待可用后执行"],["optional","可选，找不到则跳过"],["manual-confirm","需要人工确认"],
  ["upload-file","上传文件变量"],["variable-input","配置变量输入"],["loop-start","循环开始"],["loop-end","循环结束"],
  ["checkpoint","阶段检查点"],["wait-condition","等待业务条件"],["navigation-scroll","仅用于页面导航"]
];

function scheduleMetadata(){
  clearTimeout(metadataTimer);
  metadataTimer=setTimeout(()=>send({type:"UPDATE_METADATA",patch:{flowName:$("#flowName").value.trim(),stageNote:$("#stageNote").value.trim()}}),350);
}

function render(state){
  currentState=state;
  const statusMap={idle:"未开始",recording:"正在采集",paused:"已暂停",stopped:"已结束"};
  $("#statusText").textContent=statusMap[state.status]||state.status;
  $("#statusDot").className=`dot ${state.status}`;
  $("#rawCount").textContent=state.rawSteps?.length||state.cleanup?.rawCount||state.steps.length;
  $("#count").textContent=state.steps.length;
  $("#removedCount").textContent=state.cleanup?.removed?.length||0;
  $("#logCount").textContent=(state.logs||[]).length;
  if(document.activeElement!==$("#flowName")) $("#flowName").value=state.metadata?.flowName||"";
  if(document.activeElement!==$("#stageNote")) $("#stageNote").value=state.metadata?.stageNote||"";
  $("#start").disabled=state.status==="recording";
  $("#pause").disabled=state.status!=="recording";
  $("#resume").disabled=state.status!=="paused";
  $("#stop").disabled=!["recording","paused"].includes(state.status);
  $("#export").disabled=!state.steps.length;
  $("#preview").disabled=!state.steps.length||state.status==="recording";
  $("#run").disabled=!state.steps.length||state.status==="recording";

  const container=$("#steps"); container.innerHTML="";
  [...state.steps].reverse().slice(0,150).forEach(step=>{
    const row=document.createElement("div");
    const confidence=step.capture?.confidence||"high";
    row.className=`step ${confidence} ${step.action==="business"?"business":""}`;
    row.dataset.sequence=step.sequence;
    row.dataset.id=step.id;
    const target=step.element?.name||step.element?.text||step.element?.tag||"未知元素";
    const detail=step.details?.shortcut??step.details?.value??step.url??"";
    const options=INTENTS.map(([value,label])=>`<option value="${value}">${label}</option>`).join("");
    row.innerHTML=`<span class="step-index">${step.sequence}</span><div><div class="step-title">${actionLabel(step.action)} · ${escapeHtml(target)}<span class="quality">${confidence==="high"?"可靠":confidence==="medium"?"需检查":"疑似噪声"}</span></div><div class="step-meta">${escapeHtml(detail)}</div><div class="contract-summary">${escapeHtml(contractSummary(step.stateContract))}</div><select class="intent">${options}</select><input class="note" placeholder="可选：用业务语言补充说明" value="${escapeHtml(step.note||"")}"></div><div class="step-buttons"><button class="up" title="提前">↑</button><button class="down" title="后移">↓</button><button class="delete" title="删除">删除</button></div>`;
    const intent=row.querySelector(".intent"); intent.value=step.intent||"always";
    intent.addEventListener("change",async()=>render((await send({type:"UPDATE_STEP",id:step.id,patch:{intent:intent.value}})).state));
    const note=row.querySelector(".note"); let noteTimer;
    note.addEventListener("input",()=>{clearTimeout(noteTimer);noteTimer=setTimeout(()=>send({type:"UPDATE_STEP",id:step.id,patch:{note:note.value.trim()}}),350)});note.addEventListener("change",()=>send({type:"UPDATE_STEP",id:step.id,patch:{note:note.value.trim()}}));
    row.querySelector(".up").addEventListener("click",async()=>render((await send({type:"MOVE_STEP",id:step.id,direction:1})).state));
    row.querySelector(".down").addEventListener("click",async()=>render((await send({type:"MOVE_STEP",id:step.id,direction:-1})).state));
    row.querySelector(".delete").addEventListener("click",async()=>render((await send({type:"DELETE_STEP",id:step.id})).state));
    container.appendChild(row);
  });
  renderLogs(state.logs||[]); renderReplay(state.replay||{status:"idle"});
}

function renderReplay(replay){
  const panel=$("#replayProgress"); panel.className=`replay-progress ${replay.status||"idle"}`;
  $("#progressTitle").textContent=replay.status==="idle"?"尚未回放":`${replay.phase||replay.status} · ${replay.currentIndex||0}/${replay.total||0}`;
  $("#progressElapsed").textContent=replay.waitedMs?`已等待 ${(replay.waitedMs/1000).toFixed(1)}秒`:"";
  $("#progressTarget").textContent=replay.target?`${actionLabel(replay.action)} · ${replay.target}`:"—";
  $("#progressReason").textContent=replay.reason||"—";
  document.querySelectorAll(".step").forEach(row=>row.classList.remove("current-step"));
  if(replay.sequence){const current=document.querySelector(`.step[data-sequence="${replay.sequence}"]`);current?.classList.add("current-step");if($("#autoFollow")?.checked&&replay.sequence!==lastFollowedSequence){current?.scrollIntoView({block:"nearest"});lastFollowedSequence=replay.sequence}}
}
function logText(logs){return logs.map(log=>`[${log.time}] [${log.level}] [${log.source}] ${log.message}${log.details?` | ${typeof log.details==="string"?log.details:JSON.stringify(log.details)}`:""}`).join("\n")}
function renderLogs(logs){$("#logs").textContent=logText(logs.slice(-120))}

const PRIVATE_QUERY_KEYS=new Set(["act","business_id","selected_campaign_ids","selected_adset_ids","selected_ad_ids","campaign_id","adset_id","ad_id","account_id","date","insights_date"]);
function safeUrl(value){
  try{
    const parsed=new URL(value);const removed=[];
    for(const key of [...parsed.searchParams.keys()]){
      if(PRIVATE_QUERY_KEYS.has(key.toLowerCase())||/(?:account|business|campaign|adset|ad)_?ids?$/i.test(key)){parsed.searchParams.delete(key);removed.push(key)}
    }
    parsed.hash="";
    return{value:parsed.toString(),removed:[...new Set(removed)]};
  }catch(_){return{value:String(value||"").split("#")[0],removed:[]}}
}
function safeExportStep(step,index){
  const page=safeUrl(step.url);const frame=safeUrl(step.frameUrl);
  const locator=step.locatorEvidence||{};const observation=step.observation||{};
  const uniqueMutations=[];const seenMutations=new Set();
  for(const mutation of observation.mutations||[]){const key=JSON.stringify(mutation);if(seenMutations.has(key))continue;seenMutations.add(key);uniqueMutations.push(mutation);if(uniqueMutations.length>=20)break}
  const compactLocator={...locator,rejected:(locator.rejected||[]).slice(0,8),scopedStrategies:(locator.scopedStrategies||[]).filter(item=>item.accepted).slice(0,4),scopeChain:(locator.scopeChain||[]).slice(0,4)};
  return{...step,url:page.value,frameUrl:frame.value,locatorEvidence:compactLocator,observation:{...observation,mutations:uniqueMutations},urlPrivacy:{redacted:page.removed.length+frame.removed.length>0,redactedQueryKeys:[...new Set([...page.removed,...frame.removed])]},order:index+1};
}
function inferredMetadata(state,steps){
  const supplied=state.metadata||{};const meaningful=steps.filter(step=>step.action!=="scroll");
  const first=meaningful[0]?.element?.name||meaningful[0]?.element?.text||"开始页面";
  const terminal=[...steps].reverse().find(step=>{const role=step.element?.role;const name=step.element?.name||step.element?.text;return name&&(step.action!=="scroll"||["main","region","heading"].includes(role))})||meaningful.at(-1);
  const last=terminal?.element?.name||terminal?.element?.text||"录制终点";
  const host=(()=>{try{return new URL(meaningful[0]?.url||"").hostname}catch(_){return"网页"}})();
  return{
    ...supplied,
    flowName:supplied.flowName?.trim()||`${host}：从“${String(first).slice(0,48)}”到“${String(last).slice(0,48)}”`,
    stageNote:supplied.stageNote?.trim()||`根据录制事实自动推导：起点为“${String(first).slice(0,80)}”，终点为“${String(last).slice(0,80)}”；业务规则仍由 AI 向用户确认。`,
    inferred:{flowName:!supplied.flowName?.trim(),stageNote:!supplied.stageNote?.trim()}
  };
}
function sameJson(left,right){return JSON.stringify(left??null)===JSON.stringify(right??null)}
function compactControls(items){return(items||[]).slice(0,20).map(item=>({role:item.role||null,name:String(item.name||"").slice(0,100),checked:item.checked??null,expanded:item.expanded??null,enabled:item.enabled??null}))}
function deriveControlTransitions(step){
  const before=compactControls(step.observation?.before?.component?.controls);const after=compactControls(step.observation?.after?.component?.controls);
  const key=item=>`${item.role||""}\u0000${item.name||""}`;const beforeMap=new Map(before.map(item=>[key(item),item]));const afterMap=new Map(after.map(item=>[key(item),item]));const transitions=[];
  for(const [id,item] of afterMap){const previous=beforeMap.get(id);if(!previous)transitions.push({kind:"appeared",control:item});else if(!sameJson(previous,item))transitions.push({kind:"state-changed",control:{role:item.role,name:item.name},before:{checked:previous.checked,expanded:previous.expanded,enabled:previous.enabled},after:{checked:item.checked,expanded:item.expanded,enabled:item.enabled}})}
  for(const [id,item] of beforeMap)if(!afterMap.has(id))transitions.push({kind:"disappeared",control:item});
  const beforeFields=compactControls(step.observation?.before?.component?.conditionalFields);const afterFields=compactControls(step.observation?.after?.component?.conditionalFields);const beforeFieldKeys=new Set(beforeFields.map(key));const afterFieldKeys=new Set(afterFields.map(key));
  for(const item of afterFields)if(!beforeFieldKeys.has(key(item)))transitions.push({kind:"conditional-field-appeared",control:item});
  for(const item of beforeFields)if(!afterFieldKeys.has(key(item)))transitions.push({kind:"conditional-field-disappeared",control:item});
  const trigger={role:step.element?.role||null,name:String(step.element?.name||step.element?.text||"").slice(0,120),action:step.action};
  return transitions.slice(0,30).map(item=>({...item,trigger}));
}
function deriveCollectionEvidence(step){
  const before=step.observation?.before?.component?.selectedCollectionEvidence||[];const after=step.observation?.after?.component?.selectedCollectionEvidence||[];
  const mutationBefore=[];const mutationAfter=[];const customCandidates=[];const removalNames=new Map();
  const rememberRemoval=(name,role="button")=>{if(!/^(?:移除|删除|Remove|Delete)\s*/i.test(name||""))return;const quoted=String(name).match(/[“"']([^”"']+)[”"']/)?.[1];const value=normalizedExportValue(quoted||String(name).replace(/^(?:移除|删除|Remove|Delete)\s*/i,""));if(value)removalNames.set(value,{role,name})};
  rememberRemoval(step.element?.ariaLabel||step.element?.name,step.element?.role||"button");
  for(const mutation of step.observation?.mutations||[]){
    const parent=mutation.parent||{};const parentLabel=parent.attributes?.["aria-label"]||null;
    for(const [side,nodes] of [["after",mutation.added||[]],["before",mutation.removed||[]]]){
      for(const node of nodes){
        const tag=String(node.tag||"").toLowerCase();if(!parentLabel||!tag.includes("-"))continue;
        const value=normalizedExportValue(node.accessibleName||node.text);if(!value)continue;
        customCandidates.push({side,value,tag,name:node.accessibleName||node.text,scope:{role:parent.role||parent.tag,name:parentLabel}});
      }
    }
    const target=mutation.target||{};const removeName=target.attributes?.["aria-label"]||"";
    if(mutation.attribute==="aria-label")rememberRemoval(removeName,target.role||"button");
  }
  const groups=new Map();for(const item of customCandidates){const key=`${item.scope.role}|${item.scope.name}|${item.tag}`;const group=groups.get(key)||[];group.push(item);groups.set(key,group)}
  for(const group of groups.values()){
    const values=new Set(group.map(item=>item.value));const removable=[...values].filter(value=>removalNames.has(value));
    if(values.size<2||removable.length<1)continue;
    for(const candidate of group){const item={value:candidate.value,category:"unclassified",item:{role:"listitem",name:candidate.name,normalizedFrom:candidate.tag,normalizationEvidence:"labelled-repeated-custom-members-with-remove-transition"},removeControl:removalNames.get(candidate.value)||null,scope:candidate.scope,evidenceSource:`mutation-${candidate.side}-labelled-custom-collection`};(candidate.side==="before"?mutationBefore:mutationAfter).push(item)}
  }
  const merge=items=>items.filter((item,index,list)=>list.findIndex(other=>`${other.scope?.role}|${other.scope?.name}|${other.category}|${other.value}`===`${item.scope?.role}|${item.scope?.name}|${item.category}|${item.value}`)===index).slice(0,30);
  const mergedBefore=merge([...before,...mutationBefore]);const mergedAfter=merge([...after,...mutationAfter]);
  return{before:mergedBefore,after:mergedAfter,changed:!sameJson(mergedBefore,mergedAfter),source:(mutationBefore.length||mutationAfter.length)?"recorded remove-control association + normalized mutation collection evidence":"recorded remove-control association"};
}
function normalizedExportValue(value){return String(value||"").replace(/\b(?:check_box|check_box_outline_blank|cancel|close)\b/gi," ").replace(/\s+/g," ").trim().slice(0,120)}
function collectionIdentity(step){
  const collection=step.selectedCollectionEvidence||{};const item=[...(collection.before||[]),...(collection.after||[])].find(value=>value.scope?.name);
  if(item)return`${item.scope.role||"scope"}\u0000${item.scope.name}`;
  const scope=(step.element?.context?.scope||[]).find(value=>value.name||value.heading);
  return scope?`${scope.role||"scope"}\u0000${scope.name||scope.heading}`:`step\u0000${step.sequence}`;
}
function collectCollectionConfirmations(steps){
  const confirmations=[];const groups=new Map();
  for(const step of steps){
    for(const question of step.stateContract?.evidenceModel?.businessQuestions||[]){
      if(question.topic!=="collection-semantics")continue;
      const collection=step.selectedCollectionEvidence||{};
      if(step.action!=="input"&&!collection.before?.length&&!collection.after?.length)continue;
      const identity=collectionIdentity(step);const key=`${question.topic}\u0000${identity}`;
      const target=identity.split("\u0000").at(-1);const existing=groups.get(key)||{topic:question.topic,target,options:question.options||[],stepSequences:[]};
      existing.stepSequences.push(step.sequence);groups.set(key,existing);
    }
  }
  for(const group of groups.values()){
      const options=group.options;
      const answer=prompt(`请确认集合规则：${String(group.target).slice(0,100)}\n\n${options.map((value,index)=>`${index+1}. ${value}`).join("\n")}\n\n输入编号；取消或留空表示暂不确认。`,"");
      if(answer===null||!String(answer).trim())continue;
      const index=Number(answer)-1;if(!Number.isInteger(index)||!options[index]){alert("输入无效，该规则将保持未确认。");continue}
      confirmations.push({topic:group.topic,target:group.target,answer:options[index],stepSequences:[...new Set(group.stepSequences)],source:"user-option-at-export"});
  }
  return confirmations;
}
function applyBusinessConfirmations(steps,confirmations){
  return steps.map(step=>{
    const answers=confirmations.filter(item=>item.stepSequences.includes(step.sequence));
    if(!answers.length)return step;
    const stateContract=structuredClone(step.stateContract);
    stateContract.evidenceModel.businessQuestions=stateContract.evidenceModel.businessQuestions.map(question=>{
      const match=answers.find(item=>item.topic===question.topic);if(match)return{...question,userAnswer:match.answer};
      const exact=answers.find(item=>item.topic==="collection-semantics"&&item.answer==="replace-exactly");
      if(question.topic==="removal-policy"&&exact)return{...question,userAnswer:"match-recorded-result",derivedFrom:"collection-semantics=replace-exactly"};
      return question;
    });
    stateContract.evidenceModel.confirmationStatus=stateContract.evidenceModel.businessQuestions.every(question=>question.userAnswer)?"user-confirmed":"unconfirmed";
    return{...step,stateContract};
  });
}
function inferRisk(step,target){
  const text=`${target} ${step.note||""}`;
  if(/发布|提交|付款|支付|删除|移除|授权|验证码|publish|submit|pay|delete/i.test(text))return{level:"high-risk",safeToRetry:false,requiresHumanConfirmation:true};
  if(/创建|保存|复制|上传|create|save|upload/i.test(text))return{level:"side-effect",safeToRetry:false,requiresHumanConfirmation:false};
  return{level:"reversible",safeToRetry:true,requiresHumanConfirmation:false};
}
function businessAmbiguity(step,target){
  const text=`${target} ${step.note||""}`;
  const questions=[];
  const collection=step.selectedCollectionEvidence||{};
  const beforeMembers=collection.before||[];const afterMembers=collection.after||[];
  const collectionChanged=collection.changed===true&&!sameJson(beforeMembers,afterMembers);
  if(collectionChanged)questions.push({topic:"collection-semantics",reason:"录制结构证明成员集合发生变化，但不能证明今后应追加还是严格替换",options:["append","replace-exactly","stop-on-existing"]});
  if(collectionChanged&&beforeMembers.length>afterMembers.length)questions.push({topic:"removal-policy",reason:"录制结构证明集合成员被移除，但不能证明今后遇到其他成员时是否也应移除",options:["remove-recorded-only","match-recorded-result","stop-and-review"]});
  if(/创建|保存|提交|发布|付款|create|save|submit|publish|pay/i.test(text))questions.push({topic:"side-effect-boundary",reason:"该动作可能产生业务副作用，需要确认允许范围和人工检查点",options:["stop-before-action","confirm-each-run","allow-with-verified-preconditions"]});
  return questions;
}
function inferStateContract(step){
  if(step.stateContract?.businessIntent)return step.stateContract;
  const target=step.element?.name||step.element?.text||step.element?.ariaLabel||step.element?.tag||"当前控件";
  const before=step.observation?.before||{};const after=step.observation?.after||{};
  const evidence=[];const observedFacts=[];const inferences=[];const preconditions=[];const variants=[];
  if(before.wizard?.currentStep)preconditions.push(`wizard.currentStep=${before.wizard.currentStep}`);
  if(before.dialogDepth!==undefined)preconditions.push(`dialogDepth=${before.dialogDepth}`);
  if(!sameJson(before.component?.selected,after.component?.selected))observedFacts.push(`after.component.selected=${JSON.stringify(after.component?.selected||[])}`);
  if(!sameJson(before.component?.controls,after.component?.controls))observedFacts.push(`component.controls changed: before=${JSON.stringify(compactControls(before.component?.controls))}; after=${JSON.stringify(compactControls(after.component?.controls))}`);
  if(!sameJson(before.component?.conditionalFields,after.component?.conditionalFields))observedFacts.push(`component.conditionalFields changed: before=${JSON.stringify(compactControls(before.component?.conditionalFields))}; after=${JSON.stringify(compactControls(after.component?.conditionalFields))}`);
  if(before.component?.expanded!==after.component?.expanded&&after.component?.expanded!==undefined)observedFacts.push(`after.component.expanded=${after.component.expanded}`);
  if(before.component?.checked!==after.component?.checked&&after.component?.checked!==undefined)observedFacts.push(`after.component.checked=${after.component.checked}`);
  if(before.component?.overlayOpen!==after.component?.overlayOpen&&after.component?.overlayOpen!==undefined)observedFacts.push(`after.component.overlayOpen=${after.component.overlayOpen}`);
  if(before.wizard?.currentStep!==after.wizard?.currentStep&&after.wizard?.currentStep)observedFacts.push(`after.wizard.currentStep=${after.wizard.currentStep}`);
  if(before.dialogDepth!==after.dialogDepth&&after.dialogDepth!==undefined)observedFacts.push(`after.dialogDepth=${after.dialogDepth}`);
  if(before.assetSelectionCount!==after.assetSelectionCount&&after.assetSelectionCount!==undefined&&after.assetSelectionCount!==null)observedFacts.push(`after.assetSelectionCount=${after.assetSelectionCount}`);
  const mutations=step.observation?.mutations||[];if(mutations.length){const types=[...new Set(mutations.map(item=>item.type))];observedFacts.push(`observation.mutations: count=${mutations.length}; types=${types.join(",")}; full evidence is stored in observation.mutations`)}
  if(step.observation?.stability)observedFacts.push(`observation.stability=${JSON.stringify(step.observation.stability)}`);
  evidence.push(...observedFacts);
  if(!evidence.length){const inference=`运行时应重新读取 ${step.element?.role||step.element?.tag||"control"}“${target}”的可见、启用及当前值状态`;evidence.push(inference);inferences.push(inference)}
  const matchingBefore=(before.fields||[]).find(item=>item.accessibleName===target||item.ariaLabel===target);
  const matchingAfter=(after.fields||[]).find(item=>item.accessibleName===target||item.ariaLabel===target);
  if(matchingBefore?.enabled===false&&matchingAfter?.enabled===true)variants.push("控件可能在页面重渲染期间短暂禁用，需等待重新启用");
  if(before.component?.overlayOpen||after.component?.overlayOpen)variants.push("候选层或菜单可能异步出现或关闭");
  const intent=step.note?.trim()||`${actionLabel(step.action)}“${target}”`;
  const businessQuestions=businessAmbiguity(step,target);
  return{schemaVersion:1,businessIntent:intent,preconditions,successState:{description:`完成“${target}”后读取权威组件状态`,authoritativeEvidence:evidence},acceptableVariants:[...new Set(variants)],risk:inferRisk(step,target),eventRange:{start:step.sequence,end:step.sequence},evidenceModel:{observedFacts,inferences,businessQuestions,confirmationStatus:businessQuestions.length?"unconfirmed":"not-required"},generated:{source:"recorder-observation",confidence:step.observation?.after?(observedFacts.length?"high":"medium"):"low",requiresBusinessConfirmation:businessQuestions.length>0}};
}
async function sha256(text){const bytes=new TextEncoder().encode(text);const hash=await crypto.subtle.digest("SHA-256",bytes);return[...new Uint8Array(hash)].map(value=>value.toString(16).padStart(2,"0")).join("")}
function asJsonDataUrl(text){
  const bytes=new TextEncoder().encode(text);let binary="";const chunkSize=0x8000;
  for(let offset=0;offset<bytes.length;offset+=chunkSize)binary+=String.fromCharCode(...bytes.subarray(offset,offset+chunkSize));
  return `data:application/json;charset=utf-8;base64,${btoa(binary)}`;
}
async function confirmedDownload(url,filename){
  const downloadId=await chrome.downloads.download({url,filename,saveAs:false,conflictAction:"uniquify"});
  if(!downloadId)throw new Error("Chrome没有创建下载任务");
  const matches=await chrome.downloads.search({id:downloadId});const item=matches[0];
  if(!item?.filename?.toLowerCase().endsWith(".json"))throw new Error(`Chrome创建了下载，但文件名异常：${item?.filename||"未知"}`);
  return item.filename;
}
function validateAgainstSchema(value,schema,path="$",errors=[]){
  if(schema.const!==undefined&&value!==schema.const)errors.push(`${path} 必须等于 ${JSON.stringify(schema.const)}`);
  if(schema.enum&&!schema.enum.includes(value))errors.push(`${path} 不在允许值中`);
  if(schema.type==="object"){
    if(!value||typeof value!=="object"||Array.isArray(value)){errors.push(`${path} 必须是对象`);return errors}
    (schema.required||[]).forEach(key=>{if(value[key]===undefined)errors.push(`${path}.${key} 缺失`)});
    Object.entries(schema.properties||{}).forEach(([key,child])=>{if(value[key]!==undefined)validateAgainstSchema(value[key],child,`${path}.${key}`,errors)});
  }else if(schema.type==="array"){
    if(!Array.isArray(value)){errors.push(`${path} 必须是数组`);return errors}
    if(schema.minItems&&value.length<schema.minItems)errors.push(`${path} 至少需要 ${schema.minItems} 项`);
    value.forEach((item,index)=>validateAgainstSchema(item,schema.items||{},`${path}[${index}]`,errors));
  }else if(schema.type==="string"&&(typeof value!=="string"||(schema.minLength&&value.length<schema.minLength)))errors.push(`${path} 必须是非空字符串`);
  else if(schema.type==="integer"&&(!Number.isInteger(value)||(schema.minimum!==undefined&&value<schema.minimum)))errors.push(`${path} 必须是有效整数`);
  else if(schema.type==="boolean"&&typeof value!=="boolean")errors.push(`${path} 必须是布尔值`);
  return errors;
}
async function validatePayload(payload){
  const errors=[];
  try{
    const response=await fetch(chrome.runtime.getURL("flow-schema-v4.json"));if(!response.ok)throw new Error(`HTTP ${response.status}`);
    validateAgainstSchema(payload,await response.json(),"$",errors);
  }catch(error){errors.push(`无法加载或执行 JSON Schema：${error.message}`)}
  try{JSON.parse(JSON.stringify(payload))}catch(error){errors.push(`导出内容无法重新解析：${error.message}`)}
  return errors;
}
function qualityWarnings(state,steps){
  const warnings=[];
  if(!state.metadata?.flowName?.trim())warnings.push({code:"inferred-flow-name",severity:"info",message:"流程名称为空，导出时将根据首尾业务步骤自动推导"});
  if(!state.metadata?.stageNote?.trim())warnings.push({code:"inferred-stage-note",severity:"info",message:"阶段说明为空，导出时将根据首尾业务步骤自动推导"});
  const generic=steps.filter(step=>step.capture?.flags?.includes("generic-click")).map(step=>step.sequence);
  if(generic.length)warnings.push({code:"generic-clicks",severity:"warning",message:"存在缺少稳定语义的点击",sequences:generic});
  const missingOutcome=steps.filter(step=>step.action!=="business"&&!step.observation?.after).map(step=>step.sequence);
  if(missingOutcome.length)warnings.push({code:"missing-after-state",severity:"warning",message:"部分步骤缺少动作后状态；可能是页面很快关闭或旧版采集数据",sequences:missingOutcome});
  const uploadWithoutFiles=steps.filter(step=>step.action==="file-select"&&!step.details?.files?.length).map(step=>step.sequence);
  if(uploadWithoutFiles.length)warnings.push({code:"upload-without-files",severity:"error",message:"文件选择步骤没有安全文件名",sequences:uploadWithoutFiles});
  const nextWithoutTransition=steps.filter(step=>{
    const target=step.element?.name||step.element?.text||"";
    if(step.action!=="click"||!target.includes("下一页")||!step.observation?.after)return false;
    const before=step.observation.before||{},after=step.observation.after||{};
    return before.dialogDepth===after.dialogDepth&&before.wizard?.currentStep===after.wizard?.currentStep;
  }).map(step=>step.sequence);
  if(nextWithoutTransition.length)warnings.push({code:"next-without-observed-transition",severity:"warning",message:"点击下一页后未观察到弹窗层级或向导阶段变化",sequences:nextWithoutTransition});
  const redacted=steps.filter(step=>step.urlPrivacy?.redacted).map(step=>step.sequence);
  if(redacted.length)warnings.push({code:"private-url-parameters-redacted",severity:"info",message:"已自动移除账号或业务专属 URL 参数",sequences:redacted});
  const weakContract=steps.filter(step=>step.stateContract?.generated?.confidence==="low").map(step=>step.sequence);
  if(weakContract.length)warnings.push({code:"low-confidence-auto-contract",severity:"warning",message:"部分步骤只能生成低置信度状态信息，AI 应判断是否需要业务确认",sequences:weakContract});
  const needsConfirmation=steps.filter(step=>step.stateContract?.evidenceModel?.confirmationStatus==="unconfirmed").map(step=>step.sequence);
  if(needsConfirmation.length)warnings.push({code:"business-confirmation-required",severity:"info",message:"录制中存在不能由页面事实决定的业务规则；AI 必须使用选项向用户确认",sequences:needsConfirmation});
  const missingVerifiedLocator=steps.filter(step=>step.action!=="business"&&step.action!=="scroll"&&!step.locatorEvidence?.hasUniqueVerifiedLocator&&!step.locatorEvidence?.scopedStrategies?.some(item=>item.accepted)).map(step=>step.sequence);
  if(missingVerifiedLocator.length)warnings.push({code:"missing-unique-recording-locator",severity:"warning",message:"部分关键步骤在录制现场没有得到唯一定位器；AI必须使用作用域链或生成安全停止",sequences:missingVerifiedLocator});
  const scopeRequired=steps.filter(step=>step.locatorEvidence?.requiresScope).map(step=>step.sequence);
  if(scopeRequired.length)warnings.push({code:"recording-locator-requires-scope",severity:"info",message:"部分目标在全页同名，生成代码必须使用录制的 row/group/dialog/listbox 作用域链",sequences:scopeRequired});
  const unsettled=steps.filter(step=>step.observation?.stability?.timedOut).map(step=>step.sequence);
  if(unsettled.length)warnings.push({code:"page-did-not-settle",severity:"warning",message:"部分动作后页面在采集上限内仍持续变化；AI 必须生成权威状态等待，不能依赖固定延时",sequences:unsettled});
  return warnings;
}

$("#flowName").addEventListener("input",scheduleMetadata); $("#stageNote").addEventListener("input",scheduleMetadata);
$("#start").addEventListener("click",async()=>render((await send({type:"START_RECORDING"})).state));
$("#pause").addEventListener("click",async()=>render((await send({type:"SET_STATUS",status:"paused"})).state));
$("#resume").addEventListener("click",async()=>render((await send({type:"SET_STATUS",status:"recording"})).state));
$("#stop").addEventListener("click",async()=>render((await send({type:"SET_STATUS",status:"stopped"})).state));
$("#clean").addEventListener("click",async()=>{const response=await send({type:"CLEAN_RECORDING"});render(response.state);$("#collectorResult").textContent=`整理完成：原始 ${response.cleanup.rawCount}，有效 ${response.cleanup.cleanCount}，清理 ${response.cleanup.removed.length}`});
$("#addBusiness").addEventListener("click",async()=>{const kinds="loop-start 循环开始\nloop-end 循环结束\ncheckpoint 阶段检查点\nwait-condition 等待条件\nmanual-confirm 人工确认";const intent=prompt(`输入节点类型：\n${kinds}`,"checkpoint");if(!intent)return;const note=prompt("写明业务含义、循环对象或等待条件：","")||"";render((await send({type:"ADD_BUSINESS_STEP",intent: intent.trim(),note:note.trim()})).state)});
$("#preview").addEventListener("click",async()=>{try{const response=await send({type:"PREVIEW_RECORDING",delay:900});if(!response.ok)throw new Error(response.error);$("#previewResult").textContent=`验证：找到 ${response.result.found}/${response.result.total} 步`}catch(error){$("#previewResult").textContent=`验证失败：${error.message}`}});
$("#run").addEventListener("click",async()=>{if(!confirm("辅助回放会真实操作网页，仅用于诊断。确认继续吗？"))return;try{const response=await send({type:"RUN_RECORDING",delay:Number($("#replaySpeed").value||800)});if(!response.ok)throw new Error(response.error);$("#previewResult").textContent=response.result.aborted?"已停止":"辅助回放完成"}catch(error){$("#previewResult").textContent=`回放失败：${error.message}`}});
$("#stopReplay").addEventListener("click",()=>send({type:"STOP_REPLAY"}));
$("#clear").addEventListener("click",async()=>{if(confirm("确定清空当前采集吗？"))render((await send({type:"CLEAR_RECORDING"})).state)});
$("#refreshLogs").addEventListener("click",async()=>render((await send({type:"GET_STATE"})).state));
$("#copyLogs").addEventListener("click",async()=>{const state=(await send({type:"GET_STATE"})).state;await navigator.clipboard.writeText(logText(state.logs||[]));$("#collectorResult").textContent="日志已复制"});
$("#export").addEventListener("click",async()=>{
  const exportButton=$("#export");
  const exportResult=$("#exportResult");
  const stamp=new Date().toISOString().replace(/[:.]/g,"-");
  const filename=`业务流程采集-v4-${stamp}.json`;
  exportButton.disabled=true;
  exportResult.textContent="正在整理并检查导出内容…";
  try{
  const metadataResponse=await send({type:"UPDATE_METADATA",patch:{flowName:$("#flowName").value.trim(),stageNote:$("#stageNote").value.trim()}});
  if(!metadataResponse?.ok)throw new Error(metadataResponse?.error||"无法保存流程信息");
  for(const row of document.querySelectorAll(".step[data-id]")){const note=row.querySelector(".note");if(note)await send({type:"UPDATE_STEP",id:row.dataset.id,patch:{note:note.value.trim()}})}
  const stateResponse=await send({type:"GET_STATE"});if(!stateResponse?.ok||!stateResponse.state)throw new Error(stateResponse?.error||"无法读取录制数据");
  const state=stateResponse.state;
  let steps=state.steps.map(safeExportStep).map(step=>({...step,controlTransitions:deriveControlTransitions(step),selectedCollectionEvidence:deriveCollectionEvidence(step)}));
  steps=steps.map(step=>({...step,stateContract:inferStateContract(step)}));
  const businessConfirmations=collectCollectionConfirmations(steps);steps=applyBusinessConfirmations(steps,businessConfirmations);const warnings=qualityWarnings(state,steps);
  const blocking=warnings.filter(item=>item.severity==="error");
  if(blocking.length)throw new Error(`导出已阻止：${blocking.map(item=>item.message).join("；")}`);
  if(warnings.length&&!confirm(`导出质量检查发现 ${warnings.length} 项提示。\n\n${warnings.map(item=>`• ${item.message}${item.sequences?.length?`（步骤 ${item.sequences.join(", ")}）`:""}`).join("\n")}\n\n仍要导出吗？`)){exportResult.textContent="已取消导出；录制数据仍保留。";return}
  const metadata=inferredMetadata(state,steps);const payload={$schema:"urn:business-web-flow-capture:schema:v4",format:"business-web-flow-capture",version:4,encoding:"utf-8",exportedAt:new Date().toISOString(),metadata,businessConfirmations,session:{id:state.sessionId,startedAt:state.startedAt,status:state.status},quality:{rawStepCount:state.rawSteps.length,cleanStepCount:state.steps.length,removed:state.cleanup.removed,warnings},privacy:{urlQueryRedaction:true,fullLocalFilePaths:false,evidenceCompaction:{deduplicatedMutations:true,maxMutationsPerStep:20,acceptedScopedStrategiesOnly:true}},steps};
  const validationErrors=await validatePayload(payload);if(validationErrors.length)throw new Error(`结构校验失败：${validationErrors.join("；")}`);
  const canonical=JSON.stringify(payload);payload.integrity={algorithm:"SHA-256",contentSha256:await sha256(canonical),covers:"UTF-8 JSON without integrity field"};
  const serialized=JSON.stringify(payload,null,2);const reparsed=JSON.parse(serialized);if(reparsed.integrity?.contentSha256!==payload.integrity.contentSha256)throw new Error("导出后自检失败：完整性字段丢失");
  exportResult.textContent=`检查通过，正在保存到 Chrome 默认下载目录…`;
  await chrome.storage.local.set({pendingJsonExport:{filename,serialized,createdAt:new Date().toISOString()}});
  await chrome.tabs.create({url:chrome.runtime.getURL("export.html")});
  exportResult.textContent="JSON 已准备好，请在新打开的导出页面中保存。";
  }catch(error){
    const message=error instanceof Error?error.message:String(error);
    exportResult.textContent=`导出失败：${message}`;
    console.error("高质量 JSON 导出失败",error);
    try{await send({type:"CLIENT_LOG",level:"error",message:"高质量 JSON 导出失败",details:message})}catch(_){}
  }finally{exportButton.disabled=false}
});
$("#autoFollow").addEventListener("change",()=>{if($("#autoFollow").checked)lastFollowedSequence=null});
send({type:"GET_STATE"}).then(response=>render(response.state));
setInterval(async()=>{try{const response=await send({type:"GET_STATE"});renderReplay(response.state?.replay||{status:"idle"})}catch(_){}},700);
