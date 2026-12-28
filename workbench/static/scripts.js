"use strict";

const $ = id => document.getElementById(id);
const title = $("scripts-title");
const body = $("scripts-text");
const list = $("scripts-list");
const replacement = $("scripts-replace");
const timeFormat = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

let available = false;
let items = [];
let busy = "";
let hasDraft = false;
let saved = null;
let pendingReplacement = null;

// 在本机识别明确的写稿要求。步行、接站等业务描述中的分钟数不作为口播时长。
const briefInput = $("scripts-brief");
const formatSelect = $("scripts-format");
const durationSelect = $("scripts-duration");
const formatCues = {
  opening: /开场(?:白|话术|口播|稿)?|开播话术/,
  product: /卖点讲解|讲解卖点|产品讲解|讲解产品|卖点话术/,
  objection: /异议(?:回应|处理|回答|话术)|回应异议|处理异议|回答异议/,
  loop: /循环(?:话术|口播|稿|讲解)|轮播话术|(?:分钟|秒)的?循环$/,
  custom: /自定义(?:话术|口播|稿)/,
};
const durationCues = {
  "30": ["30秒", "三十秒", "半分钟"],
  "60": ["1分钟", "一分钟", "60秒", "六十秒"],
  "180": ["3分钟", "三分钟", "180秒"],
  "300": ["5分钟", "五分钟", "300秒"],
};
const manualFields = new Set();
const automaticFields = new Map();
function briefOptions() {
  const text = briefInput.value.normalize("NFKC").replace(/\s+/g,"");
  const formats = Object.keys(formatCues).filter(key => formatCues[key].test(text));
  const durations = new Set();
  for (const match of text.matchAll(/[0-9零一二三四五六七八九十百两半.]+(?:分钟|秒)/g)) {
    const before = text.slice(0,match.index);
    const after = text.slice(match.index+match[0].length);
    if (/(?:步行|车程|开车|走路|只需|最多走|等候|接站)(?:约|大约)?$/.test(before)
        || /(?:不要|不用|不写|改掉|不是|别用|别写)[^,。]{0,5}$/.test(before)) continue;
    if (/(?:[\d一二三四五六七八九十]|分钟|秒)(?:到|至|或|或者|[-~–—]|分)$/.test(before)
        || /^(?:到|至|或|或者|[-~–—])[\d一二三四五六七八九十]/.test(after)) continue;
    if (!/(?:时长|口播|话术|开场|循环|卖点讲解|讲解卖点|异议回应|回应异议|控制在|写|来|生成|做)(?:一段|一篇|一份|一个|段|个|为|约|:|,)?$/.test(before)
        && !/^(?:左右)?的?(?:开场|循环|卖点|异议|回应异议|回答异议|讲解卖点|口播|话术|直播稿|讲稿)/.test(after)) continue;
    durations.add(Object.keys(durationCues).find(key => durationCues[key].includes(match[0])));
  }
  const format = formats.length === 1 && !/(?:不要|不写|不用|不是|别写).{0,5}(?:开场|循环|卖点|异议|自定义)/.test(text) ? formats[0] : null;
  const duration = durations.size === 1 ? [...durations][0] : null;
  const detected = [];
  for (const [field,value] of [[formatSelect,format],[durationSelect,duration]]) {
    if (manualFields.has(field)) continue;
    if (value) {
      if (!automaticFields.has(field)) automaticFields.set(field,field.value);
      field.value = value;
      detected.push(field.selectedOptions[0].textContent);
    } else if (automaticFields.has(field)) {
      field.value = automaticFields.get(field);
      automaticFields.delete(field);
    }
  }
  const hint = detected.length ? "已按要求选好"+detected.join("、")+"，可手动调整。" : "";
  $("scripts-detected").textContent = hint + (durations.size && !duration && !manualFields.has(durationSelect)
    ? "时长未能唯一匹配，请核对参考时长。" : "");
}
briefInput.addEventListener("input", event => {
  if (event.isComposing) return;
  if (!briefInput.value.trim()) manualFields.clear();
  briefOptions();
});
briefInput.addEventListener("compositionend", briefOptions);
for (const field of [formatSelect,durationSelect]) {
  field.addEventListener("change", () => {
    manualFields.add(field);
    automaticFields.delete(field);
    briefOptions();
  });
}

async function scriptsApi(action, payload) {
  let response;
  try {
    response = await fetch(`/api/scripts/${action}`, {
      method: "POST",
      headers: { "X-Workbench": "local", "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch {
    throw new Error("无法连接本机工作台。请确认工作台仍在运行后再试。");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.error || "操作未完成，请重试。");
  return data;
}

function dirty() {
  if (!hasDraft) return false;
  return title.value !== (saved?.title || "") || body.value !== (saved?.text || "");
}

function warnBeforeLeaving(event) {
  event.preventDefault();
  event.returnValue = "";
}

function updateControls() {
  const changed = dirty();
  const stage = $("scripts-draft-state");
  stage.hidden = !hasDraft;
  stage.textContent = changed || !saved ? "未保存" : "已保存";
  stage.classList.toggle("warn", changed || !saved);
  stage.classList.toggle("ready", !changed && Boolean(saved));
  $("scripts-generate-fields").disabled = busy === "generate";
  $("scripts-generate").disabled = !available || Boolean(busy);
  $("scripts-generate").textContent = busy === "generate" ? "正在生成…" : "生成话术";
  $("scripts-edit-fields").disabled = !hasDraft || Boolean(busy);
  $("scripts-save").disabled = Boolean(busy) || !changed || !title.value.trim() || !body.value.trim();
  $("scripts-save").textContent = busy === "save" ? "正在保存…" : "保存话术";
  $("scripts-copy").disabled = Boolean(busy) || !body.value.trim();
  for (const button of list.querySelectorAll("button")) {
    button.disabled = Boolean(busy);
    if (button.dataset.id === saved?.id) button.setAttribute("aria-current", "true");
    else button.removeAttribute("aria-current");
  }
  if (changed) window.addEventListener("beforeunload", warnBeforeLeaving);
  else window.removeEventListener("beforeunload", warnBeforeLeaving);
}

function renderList() {
  $("scripts-list-state").textContent = items.length ? "" : "还没有保存的话术。";
  list.replaceChildren(...items.map(item => {
    const entry = document.createElement("li");
    const button = document.createElement("button");
    const label = document.createElement("span");
    const time = document.createElement("small");
    const updated = new Date(item.updated);
    button.type = "button";
    button.dataset.id = item.id;
    button.title = item.path;
    label.textContent = item.title;
    time.textContent = Number.isNaN(updated.valueOf()) ? item.updated : timeFormat.format(updated);
    button.append(label, time);
    button.addEventListener("click", () => selectDraft(item.id));
    entry.append(button);
    return entry;
  }));
  updateControls();
}

async function loadList() {
  $("scripts-reload").hidden = true;
  $("scripts-list-state").textContent = "正在读取话术…";
  $("scripts-availability").textContent = "正在检查智能助手…";
  try {
    const data = await scriptsApi("list", {});
    items = data.items;
    available = data.available;
    $("scripts-availability").textContent = available ? "" : "智能助手暂不可用。请检查本机安装和登录状态后，重新打开此页。";
    renderList();
  } catch (error) {
    $("scripts-list-state").textContent = error.message;
    $("scripts-availability").textContent = "未能检查智能助手，请重新读取本机话术。";
    $("scripts-reload").hidden = false;
  }
}

function replaceDraft(data, stored) {
  title.value = data.title;
  body.value = data.text;
  hasDraft = true;
  saved = stored ? { id: data.id, title: title.value, text: body.value } : null;
}

function afterDraftCheck(actionLabel, work) {
  if (!dirty()) {
    work();
    return;
  }
  pendingReplacement = work;
  $("scripts-replace-message").textContent = `继续${actionLabel}会替换当前草稿。可先保存当前话术。`;
  $("scripts-replace-confirm").textContent = `继续${actionLabel}`;
  replacement.showModal();
}

function reportError(message = "") {
  const error = $("scripts-error");
  error.textContent = message;
  error.hidden = !message;
  if (message) error.focus();
}

async function run(action, work) {
  if (busy) return;
  busy = action;
  reportError();
  $("scripts-status").textContent = "";
  updateControls();
  try {
    await work();
  } catch (error) {
    reportError(error.message);
    return;
  } finally {
    busy = "";
    updateControls();
  }
  if (action !== "save") title.focus();
}

function selectDraft(id) {
  if (id === saved?.id && !dirty()) return;
  afterDraftCheck("打开", () => run("open", async () => {
    const { item } = await scriptsApi("open", { id });
    replaceDraft(item, true);
    $("scripts-status").textContent = "已打开本机话术。";
  }));
}

$("scripts-generate-form").addEventListener("submit", event => {
  event.preventDefault();
  if (!available || busy) return;
  const payload = {
    format: formatSelect.value,
    duration: Number(durationSelect.value),
    brief: briefInput.value.trim(),
  };
  if (!payload.brief) {
    reportError("请填写本场要求。");
    return;
  }
  afterDraftCheck("生成", () => run("generate", async () => {
    const data = await scriptsApi("generate", payload);
    replaceDraft(data, false);
    $("scripts-status").textContent = "已生成草稿。请核对口径后保存。";
  }));
});

$("scripts-edit-form").addEventListener("input", updateControls);
$("scripts-edit-form").addEventListener("submit", event => {
  event.preventDefault();
  const payload = { title: title.value.trim(), text: body.value.trim() };
  if (!dirty() || !payload.title || !payload.text) return;
  run("save", async () => {
    const { item } = await scriptsApi("save", payload);
    replaceDraft({ ...item, text: payload.text }, true);
    items = [item, ...items.filter(entry => entry.id !== item.id)];
    renderList();
    $("scripts-status").textContent = "话术已保存到本机。";
  });
});

$("scripts-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(body.value);
    $("scripts-status").textContent = "正文已复制。";
  } catch {
    body.focus();
    body.select();
    $("scripts-status").textContent = "已选中正文，可使用复制快捷键。";
  }
});

$("scripts-replace-cancel").addEventListener("click", () => {
  pendingReplacement = null;
  replacement.close();
});
replacement.addEventListener("cancel", () => { pendingReplacement = null; });
$("scripts-replace-confirm").addEventListener("click", () => {
  const work = pendingReplacement;
  pendingReplacement = null;
  replacement.close();
  if (work) work();
});
$("scripts-reload").addEventListener("click", loadList);
loadList();
