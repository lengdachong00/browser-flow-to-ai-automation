const filenameElement=document.querySelector("#filename");
const saveButton=document.querySelector("#save");
const statusElement=document.querySelector("#status");
let pending=null;

function setStatus(text,kind=""){
  statusElement.textContent=text;
  statusElement.className=kind;
}

async function loadPending(){
  const stored=await chrome.storage.local.get("pendingJsonExport");
  pending=stored.pendingJsonExport||null;
  if(!pending?.filename||typeof pending.serialized!=="string"){
    filenameElement.textContent="没有找到待导出的 JSON，请回到插件重新点击导出。";
    setStatus("录制数据仍保留在插件中。","error");
    return;
  }
  filenameElement.textContent=pending.filename;
  saveButton.disabled=false;
}

saveButton.addEventListener("click",async()=>{
  if(!pending)return;
  saveButton.disabled=true;
  try{
    if(!("showSaveFilePicker" in window))throw new Error("当前浏览器不支持直接保存文件，请使用普通 Chrome 窗口打开插件。");
    const fileHandle=await window.showSaveFilePicker({suggestedName:pending.filename,types:[{description:"JSON 文件",accept:{"application/json":[".json"]}}]});
    const writable=await fileHandle.createWritable();
    try{await writable.write(new Blob([pending.serialized],{type:"application/json;charset=utf-8"}));await writable.close()}
    catch(error){try{await writable.abort()}catch(_){}throw error}
    const file=await fileHandle.getFile();
    if(file.size<=0)throw new Error("保存后的文件仍是 0 字节");
    await chrome.storage.local.remove("pendingJsonExport");
    setStatus(`保存成功：${file.name}（${file.size.toLocaleString()} 字节）`,"success");
  }catch(error){
    if(error?.name==="AbortError")setStatus("已取消保存；JSON 仍保留，可再次点击保存。","");
    else setStatus(`保存失败：${error instanceof Error?error.message:String(error)}`,"error");
  }finally{saveButton.disabled=false}
});

loadPending().catch(error=>setStatus(`读取失败：${error instanceof Error?error.message:String(error)}`,"error"));
