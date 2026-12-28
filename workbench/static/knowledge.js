"use strict";
const $ = id => document.getElementById("k-"+id);
let data, selected = null, original = null, mode = "active", busy = false, changed = false;
let recorder = null, voiceTimer;
let draftInfo = null, pendingSource = false, editingFields = false;
const pictures = [];
const MB = 1024*1024;
function element(tag,text="",cls="") {
  const node = document.createElement(tag);
  node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function action(text, fn, cls="link") {
  const button = element("button",text,cls);
  button.type = "button";
  button.onclick = fn;
  return button;
}
function status(text="", bad=false) {
  $("state").textContent = text;
  $("state").hidden = !text;
  $("state").classList.toggle("bad",bad);
  if (bad) $("state").scrollIntoView({block:"nearest"});
}
async function api(method, value) {
  const audio = value instanceof Blob;
  const res = await fetch(audio ? "/api/schedule/voice" : "/api/knowledge/"+method, {
    method:"POST",headers:{"Content-Type":audio ? value.type : "application/json", "X-Workbench":"local"},
    body:audio ? value : JSON.stringify(value),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.error || "操作失败，请重试。");
  return result;
}
function setBusy(value) {
  busy = value;
  for (const id of ["fields","date","today","refresh","query","category","add"]) $(id).disabled = value;
  $("add").disabled = value || !data;
  $("list").inert = $("display").inert = document.querySelector(".k-tabs").inert = value;
}
async function run(work) {
  if (busy) return;
  setBusy(true);
  status();
  try { await work(); }
  catch(e) { status(e instanceof TypeError ? "请检查本机工作台是否已启动。" : e.message,true); }
  finally { setBusy(false); }
}
function leave() {
  if (busy || recorder) return false;
  if (changed && !confirm("有尚未发布的资料。放弃本次编辑吗？")) return false;
  changed = false;
  clearPictures();
  $("form").hidden = true;
  $("display").hidden = false;
  original = null;
  status();
  return true;
}
function current(row) {
  return data.active.some(x=>x.id===row.id && x.version===row.version);
}
function label(row) {
  if (row.start > data.date) return row.retired ? "待停用" : "待生效";
  if (current(row)) return row.updated ? "生效中" : "初始参考";
  if (row.retired) return "已停用";
  if (row.end && row.end<data.date) return "已到期";
  return "历史版本";
}
function period(row) {
  if (row.start_defaulted) return row.start+" 起收录"+(row.end ? "，截至 "+row.end : "");
  return (row.start || "未确认生效日") + (row.end ? " 至 "+row.end : row.start && !row.retired ? " 起" : "");
}
function badge(row) {
  return element("span",label(row),"badge" + (current(row) && row.updated ? " ready" : row.start > data.date ? " warn" : ""));
}
function renderList() {
  const rows = mode==="active" ? data.active : data.entries;
  const q = $("query").value.trim().toLowerCase();
  const results = rows.filter(row=>(!$("category").value || row.category===$("category").value) &&
    [row.title,row.category,row.body,...row.offers.map(x=>x.label+x.amount)].join(" ").toLowerCase().includes(q));
  const list = $("list");
  list.replaceChildren();
  for (const row of results) {
    const b = action("",()=>{
      if (leave()) {
        display(row);
        if (innerWidth<801) $("main").scrollIntoView({block:"start"});
      }
    },"k-line");
    b.dataset.id = row.id;
    const heading = element("span","","k-head");
    heading.append(element("small",row.category+"　v"+row.version),badge(row));
    b.append(heading,element("strong",row.title));
    list.append(b);
  }
  if (!results.length) list.append(element("p","没有匹配资料，可切换到全部资料或更改日期。","k-muted"));
  markList();
}
function markList() {
  for (const b of $("list").querySelectorAll("button")) b.setAttribute("aria-current",String(b.dataset.id===selected?.id));
}
function description(row) {
  const item = element("div","","k-description");
  item.append(element("p",row.body));
  if (row.offers.length) {
    const prices = element("div","","k-amounts");
    for (const offer of row.offers) {
      const entry = element("div");
      entry.append(element("span",offer.label),element("strong","¥ "+Number(offer.amount).toLocaleString("zh-CN")));
      prices.append(entry);
    }
    item.append(prices);
  }
  return item;
}
function display(row) {
  selected = row;
  markList();
  const pane = $("display");
  if (!row) {
    pane.replaceChildren(element("p","请选择一份资料。","k-muted"));
    return;
  }
  const versions = data.versions.filter(x=>x.id===row.id).reverse();
  const heading = element("div","","k-head");
  const tags = element("div","","k-actions");
  tags.append(element("strong",row.category,"k-label"),badge(row));
  const edit = action("更新版本",()=>begin(row),"soft");
  edit.id = "k-update";
  heading.append(tags,edit);
  pane.replaceChildren(heading,element("h2",row.title),element("p","版本 "+row.version+"　·　"+period(row),"k-muted"),description(row));
  const active = data.active.find(x=>x.id===row.id);
  if (!current(row)) {
    const note = element("div",data.date + " 未使用此版本。"+(active ? "该日使用 v"+active.version+"。" : "该日无生效版本。"),"k-effect");
    pane.append(note);
  } else if (!row.updated) {
    pane.append(element("div","这份资料是示例。请用「更新版本」填写实际内容和生效日。","k-effect"));
  }
  const history = element("div","","k-versions");
  history.append(element("h3","版本记录"));
  for (const item of versions) {
    const b = action("",()=>display(item),"k-version");
    b.setAttribute("aria-current",String(item.version===row.version));
    b.append(element("strong","v"+item.version), element("span",period(item)),badge(item),element("small",item.version===row.version ?"正在查看":"查看 ›"));
    history.append(b);
  }
  pane.append(history);
}
function switchMode(next) {
  mode = next;
  for (const b of document.querySelectorAll("[data-mode]")) b.setAttribute("aria-pressed",String(mode===b.dataset.mode));
  renderList();
}
async function load(at, id, latest=false) {
  data = await api("list",{date: at || ""});
  $("date").value = data.date;
  $("count").textContent = "当日生效 "+data.active.length+" 条　·　共 "+data.entries.length+" 条资料";
  $("category").replaceChildren(new Option("全部分类",""),...data.categories.map(x=>new Option(x,x)));
  $("kind").replaceChildren(...data.categories.map(x=>new Option(x,x)));
  $("query").value = "";
  switchMode(latest ? "all" : mode);
  const rows = mode==="active" ? data.active : data.entries;
  display(rows.find(x=>x.id===id) || rows.find(x=>x.id==="rates") || rows[0]);
}
function reload(at) {
  if (leave()) run(()=>load(at,selected?.id));
  else if (data) $("date").value = data.date;
}
$("date").onchange = ()=>reload($("date").value);
$("today").onclick = ()=>reload("");
$("refresh").onclick = ()=>reload($("date").value);
$("category").onchange = $("query").oninput = renderList;
for (const b of document.querySelectorAll("[data-mode]")) b.onclick = ()=>{
  if (!leave()) return;
  switchMode(b.dataset.mode);
  const rows = mode==="active" ? data.active : data.entries;
  display(rows.find(r=>r.id===selected?.id)||rows[0]);
};

function edited() {
  changed = true;
  editingFields = true;
  effect();
  updateControls();
}
function progress(text="",failed=false) {
  $("progress").hidden = !text;
  $("progress").textContent = text;
  $("progress").classList.toggle("bad",failed);
}
function hasSource() {
  return !!(pictures.length || $("notice").value.trim());
}
function updateControls() {
  const hasInput = hasSource();
  const show = !!draftInfo && !pendingSource && !editingFields && !$("edit").open;
  $("suggest").disabled = !data.available || !!recorder || !hasInput;
  $("suggest").textContent = draftInfo ? "已脱敏，重新整理" : "已脱敏，开始整理";
  $("source-title").textContent = draftInfo ? "补充说明或重新整理" : "交给智能助手整理";
  $("source-hint").textContent = pictures.length ? "已添加 "+pictures.length+" 张" : "只传图片就可以";
  $("edit-label").textContent = draftInfo ? "修改整理结果" : original ? "直接修改原资料" : "手动填写";
  $("result").hidden = !show;
  $("submit").hidden = !show;
  $("save").disabled = !show || !!recorder || datesToCheck().length>0 || !!matchingTitle();
  $("done").disabled = pendingSource && !editingFields;
  $("alerts").hidden = !draftInfo || pendingSource || !$("alerts").childElementCount;
}
function sourceChanged() {
  changed = true;
  pendingSource = !!draftInfo;
  progress(!data.available ? "当前助手不可用，仍可手动填写。" :
    pendingSource ? "材料有变化，请重新整理后再发布。" : "");
  updateControls();
}
function datesToCheck() {
  if ($("retire").checked) return [];
  return (draftInfo?.uncertain_dates || []).filter(key=>!$(key).value);
}
function matchingTitle() {
  if (original || !draftInfo) return null;
  return data.entries.find(item=>item.title===$("title").value.trim());
}
function offerRow(offer={label:"",amount:""}) {
  const row = element("div","","k-offer");
  const label = element("input");
  label.placeholder = "人数、时长、适用条件";
  label.setAttribute("aria-label","适用条件");
  label.value = offer.label;
  label.required = true;
  label.maxLength = 80;
  const amount = element("input");
  amount.inputMode = "numeric";
  amount.placeholder = "总价（元）";
  amount.pattern = "[1-9][0-9]{0,6}";
  amount.setAttribute("aria-label","总价（元）");
  amount.required = true;
  amount.value = offer.amount;
  row.append(label,amount,action("移除",()=>{ row.remove(); edited(); }));
  $("offers").append(row);
}
function effect() {
  const start = $("start").value;
  const end = $("end").value;
  const retired = $("retire").checked;
  $("end").disabled = retired;
  $("save").textContent = retired ? "确认停用" : "确认发布";
  const future = original && data.versions.filter(x=>x.id===original.id && x.start>start).sort((a,b)=>a.start.localeCompare(b.start))[0];
  const lines = [];
  if (original) {
    lines.push((start || "生效日")+" 起"+(retired ? "停用此条资料。" : "替代之前的版本。"));
    if (end && !retired) lines.push("到期后旧版不会恢复。短期活动建议单独新增。");
    if (future) lines.push("已有后续版本将于 "+future.start+" 接替。");
  } else {
    lines.push("发布后按生效日期用于直播话术与复盘。更改已有价格请在原资料上更新版本。");
  }
  if (start && start<data.today) lines.push("生效日早于今天，会影响重新生成的历史复盘，已保存的正文保持原样。");
  $("effect").textContent = lines.join("");
}
function fill(row) {
  $("title").value = row.title || "";
  $("body").value = row.body || "";
  $("kind").value = row.category || "营销活动";
  $("start").value = row.start || "";
  $("end").value = row.end || "";
  $("offers").replaceChildren();
  (row.offers || []).forEach(offerRow);
  $("retire").checked = false;
  effect();
}
function formValues() {
  const retired = $("retire").checked;
  return {title:$("title").value.trim(),category:$("kind").value,body:$("body").value.trim(),
    start_defaulted:!!draftInfo?.start_defaulted && $("start").value===data.today,
    start:$("start").value,end:retired ? "" : $("end").value,retired,
    offers:[...$("offers").children].map(row=>({label:row.children[0].value.trim(),amount:row.children[1].value}))};
}
function preview() {
  const row = formValues();
  const result = $("result"), dates = datesToCheck();
  const header = element("div","","k-head");
  header.append(element("span",row.category,"badge ready"),element("small",original ?
    "待更新 · "+original.title : "待发布","k-muted"));
  let time = row.retired ? row.start+" 起停用" : period(row);
  if (draftInfo.start_defaulted && row.start===data.today && !row.retired)
    time = "原资料未注明生效日，从今天起供工作台使用"+(row.end ? "，截至 "+row.end : "。");
  if (dates.length) time = "适用日期还需核对";
  result.replaceChildren(header,element("h3",row.title),element("p",time,"k-muted"));
  if (!row.retired) {
    const summary=element("p",row.body,"k-summary");
    result.append(summary);
    if (row.body.length>320) {
      summary.classList.add("short");
      const more=action("展开正文",()=>{
        more.textContent=summary.classList.toggle("short") ? "展开正文" : "收起正文";
      });
      result.append(more);
    }
    if (row.offers.length) {
      const section=element("details","","k-pricelist");
      section.open = row.offers.length<=6;
      section.append(element("summary","可口播的套餐总价 · "+row.offers.length+" 项"));
      const prices=element("div","","k-amounts");
      for (const price of row.offers) {
        const pair=element("div");
        pair.append(element("span",price.label),element("strong","¥ "+Number(price.amount).toLocaleString("zh-CN")));
        prices.append(pair);
      }
      section.append(prices);
      result.append(section);
    } else if (row.category==="价格政策") {
      result.append(element("p","这份资料只作参考，未加入可口播报价。","k-muted"));
    }
  }
  const alerts = $("alerts");
  alerts.replaceChildren();
  const match = matchingTitle();
  if (match) {
    alerts.append(element("p","已有同名资料「"+match.title+"」。可以沿用当前草稿更新原资料，或修改标题。"),
      action("用此草稿更新原资料",()=>{
        setOrigin(match);
        effect();
        preview();
        $("before").open=true;
      }));
  }
  if (dates.length) {
    const name = dates.map(k=>k==="start"?"生效日":"截止日").join("和");
    alerts.append(element("p",name+"有冲突或看不清。可以在原图上方补一句日期，再让助手整理。"),
      action("补充说明",()=>{ $("import").open=true; $("notice").focus(); }));
  }
  for (const warning of draftInfo.warnings || []) alerts.append(element("p",warning));
  $("review-note").textContent = match ? "请先选择是否更新原资料。" : dates.length ? "先确认日期再发布" : row.retired ? "停用后不会再引用这条资料。" :
    original ? "发布后替换原版本，历史记录保留。" : "请核对内容、日期和报价。";
  pendingSource = editingFields = false;
  $("edit").open = false;
  updateControls();
  result.scrollIntoView({block:"nearest"});
}
function setOrigin(row) {
  original = row;
  $("heading").textContent = row ? "更新资料 · 基于 v"+row.version : "新增资料";
  $("retire-wrap").hidden = $("before").hidden = !row;
  $("before").open = false;
  $("origin").replaceChildren();
  if (row) $("origin").append(element("strong",row.title+" · "+period(row)),description(row));
}
function begin(row) {
  if (!leave()) return;
  draftInfo = null;
  pendingSource = editingFields = false;
  $("form").reset();
  $("display").hidden = true;
  $("form").hidden = false;
  setOrigin(row);
  $("import").open = !!data.available;
  $("edit").open = !data.available;
  $("result").replaceChildren();
  $("alerts").replaceChildren();
  $("file-status").textContent = "";
  $("voice").disabled = !data.voice || !window.MediaRecorder || !navigator.mediaDevices;
  $("voice").textContent = $("voice").disabled ? "语音不可用" : "语音输入";
  progress(data.available ? "" : "当前助手不可用，仍可手动填写。");
  fill({...row,start:row && row.start>data.today ? row.start : data.today,end:row && row.end>=data.today ? row.end : ""});
  updateControls();
  $("main").scrollIntoView({block:"nearest"});
}
$("add").onclick = ()=>begin(null);
$("cancel").onclick = ()=>leave();
$("offer").onclick = ()=>{offerRow(); edited();};
$("edit").ontoggle = ()=>{ if (!$("form").hidden) updateControls(); };
$("form").oninput = e=>{
  if (e.target === $("notice")) sourceChanged();
  if (draftInfo && e.target === $("start")) draftInfo.start_defaulted=false;
  if ($("edit").contains(e.target)) edited();
};
$("form").onsubmit = e=>e.preventDefault();
$("done").onclick = ()=>{
  if (!$("form").reportValidity()) return;
  if (!draftInfo) draftInfo={};
  effect();
  preview();
};
$("save").onclick = ()=>{
  if ($("save").disabled || busy || !draftInfo || recorder || pendingSource || editingFields) return;
  if (!$("form").checkValidity()) {
    $("edit").open = true;
    $("form").reportValidity();
    return;
  }
  const base = original && data.entries.find(x=>x.id===original.id);
  const values = {...formValues(),confirmed:true};
  if (base) Object.assign(values,{id:base.id,version:base.version});
  run(async()=>{
    const {item} = await api("save",values);
    clearPictures();
    changed = false;
    original = null;
    $("form").hidden = true;
    $("display").hidden = false;
    await load(data.date,item.id,true);
    status("已保存「"+item.title+"」v"+item.version+"，"+item.start+" 起"+(item.retired ? "停用。" : item.start_defaulted ? "供工作台使用。" : "生效。"));
  });
};
function renderPictures() {
  const count = pictures.length;
  $("photo").hidden = count===0;
  $("clear").hidden = count<2;
  $("image-count").textContent = "已添加 "+count+" 张 · 点击放大，可继续添加";
  $("images").replaceChildren(...pictures.map(({url,file},i)=>{
    const title = "图 "+(i+1);
    const card = element("div","","k-shot");
    const open = action("",()=>{
      $("viewer-title").textContent = title+" · "+file.name;
      $("large").src = url;
      $("viewer").showModal();
      $("large").parentElement.scrollTop = 0;
    },"k-shot-open");
    open.title = "放大"+title+" · "+file.name;
    open.setAttribute("aria-label",open.title);
    const image = element("img");
    if (i===0) image.id = "k-preview";
    image.alt = title;
    image.src = url;
    open.append(image);
    const row = element("div","","k-head");
    const remove = action("移除",()=>{
      URL.revokeObjectURL(pictures.splice(i,1)[0].url);
      picturesChanged();
    });
    remove.setAttribute("aria-label","移除"+title);
    row.append(element("span",title),remove);
    card.append(open,row);
    return card;
  }));
}
function clearPictures() {
  for (const item of pictures.splice(0)) URL.revokeObjectURL(item.url);
  $("large").removeAttribute("src");
  $("viewer-title").textContent = "";
  $("images").replaceChildren();
  $("photo").hidden = true;
}
function picturesChanged() {
  status();
  renderPictures();
  sourceChanged();
}
$("clear").onclick = ()=>{clearPictures(); picturesChanged();};
$("close-viewer").onclick = ()=>$("viewer").close();
$("viewer").onclose = ()=>$("large").removeAttribute("src");
function addPictures(files) {
  if (!files.length || busy || $("form").hidden) return;
  const fail = msg=>status(msg+" 本次未添加图片。",true);
  if (pictures.length+files.length>10) return fail("最多添加 10 张，已选 "+pictures.length+" 张。");
  let total = pictures.reduce((size,item)=>size+item.file.size,0);
  for (const file of files) {
    if (!["image/png","image/webp","image/jpeg"].includes(file.type) || !file.size)
      return fail("请选择有效的 PNG、JPEG 或 WebP 图片。");
    if (file.size>12*MB) return fail("「"+file.name+"」超过了 12 MB。");
    total += file.size;
  }
  if (total>36*MB) return fail("所有图片合计不能超过 36 MB。");
  for (const file of files) pictures.push({file,url:URL.createObjectURL(file)});
  $("import").open = true;
  picturesChanged();
}
$("img").onchange = ()=>{
  const files = Array.from($("img").files);
  $("img").value = "";
  addPictures(files);
};
$("import").onpaste = e=>{
  const files = Array.from(e.clipboardData?.files || []).filter(f=>f.type.startsWith("image/"));
  if (files.length) { e.preventDefault(); addPictures(files); }
};
$("import").ondragover = e=>{
  if (!Array.from(e.dataTransfer.types).includes("Files")) return;
  e.preventDefault();
  if (!busy) $("import").classList.add("k-over");
};
$("import").ondragleave = e=>{
  if (!$("import").contains(e.relatedTarget)) $("import").classList.remove("k-over");
};
$("import").ondrop = e=>{
  $("import").classList.remove("k-over");
  if (!e.dataTransfer.files.length) return;
  e.preventDefault();
  addPictures(Array.from(e.dataTransfer.files));
};
function encodedPicture({file}, index) {
  return new Promise((resolve,reject)=>{
    const reader = new FileReader();
    reader.onload = ()=>resolve(reader.result.split(",")[1]);
    reader.onerror = reader.onabort = ()=>reject(new Error("图 "+(index+1)+" 未能读取，请移除后重新添加。"));
    reader.readAsDataURL(file);
  });
}
function appendNotice(text) {
  $("notice").value = [$("notice").value,text].filter(Boolean).join("\n");
  $("notice").dispatchEvent(new Event("input",{bubbles:true}));
}
$("file").onchange = ()=>{
  const file = $("file").files[0];
  $("file").value = "";
  if (!file) return;
  run(async()=>{
    if (file.size>240003 || !/\.(md|txt)$/i.test(file.name)) throw new Error("请选择 6 万字以内的 TXT 或 MD。");
    const bytes = await file.arrayBuffer();
    let value;
    try { value = new TextDecoder("utf-8",{fatal:true}).decode(bytes); }
    catch { value = new TextDecoder("gb18030",{fatal:true}).decode(bytes); }
    appendNotice(value);
    $("file-status").textContent = file.name;
  });
};
$("suggest").onclick = ()=>run(async()=>{
  if (!hasSource() || recorder || !data.available) return;
  progress(pictures.length ? "正在核对 "+pictures.length+" 张图片里的内容、日期和报价…" : "正在整理通知…");
  try {
    const images = await Promise.all(pictures.map(encodedPicture));
    const {draft} = await api("suggest",{privacy_checked:true, images,
      text:$("notice").value,date:data.today,editing:original?.title || ""});
    draftInfo = draft;
    changed = true;
    fill(draft);
    progress();
    $("import").open = false;
    $("before").open = false;
    preview();
  } catch (e) {
    progress((e instanceof TypeError ? "连接中断，请检查工作台是否已启动。" : e.message)+" 原材料已保留，可以直接重试。",true);
  }
});
$("voice").onclick = async()=>{
  if (recorder) { if (recorder.state==="recording") recorder.stop(); return; }
  let stream;
  try {
    $("voice").disabled = true;
    stream = await navigator.mediaDevices.getUserMedia({audio:true});
    if ($("form").hidden) { stream.getTracks().forEach(t=>t.stop()); return; }
    const chunks = [];
    const audio = recorder = new MediaRecorder(stream);
    audio.ondataavailable = e=>chunks.push(e.data);
    audio.onstop = ()=>{
      clearTimeout(voiceTimer);
      stream.getTracks().forEach(t=>t.stop());
      recorder = null;
      $("voice").textContent = "语音输入";
      updateControls();
      run(async()=>{
        $("file-status").textContent = "本机转写中…";
        try {
          const result = await api("voice",new Blob(chunks,{type:audio.mimeType}));
          appendNotice(result.text);
        } finally { $("file-status").textContent = ""; }
      });
    };
    audio.start();
    $("voice").textContent = "停止录音";
    $("file-status").textContent = "录音中，最长 44 秒";
    updateControls();
    voiceTimer = setTimeout(()=>{if (audio.state==="recording") audio.stop();},44000);
  } catch {
    stream?.getTracks().forEach(t=>t.stop());
    recorder = null;
    status("录音未能开始，请检查麦克风权限。",true);
  } finally { $("voice").disabled = false; }
};
window.addEventListener("beforeunload",e=>{
  if (changed || recorder) {e.preventDefault(); e.returnValue="";}
});
run(()=>load(new URLSearchParams(location.search).get("date")));
