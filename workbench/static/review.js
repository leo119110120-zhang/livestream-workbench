"use strict";

const $ = id => document.getElementById(id);
const date = $("review-date");
const host = $("review-host");
const sessionSelect = $("review-session");
const sessionState = $("review-session-state");
const screenshot = $("review-screenshot");
const screenshotLink = $("review-screenshot-link");
const screenshotImage = $("review-session-image");
const screenshotState = $("review-screenshot-state");
const sourceType = $("review-source-type");
const sourceText = $("review-source-text");
const transcriptFile = $("review-transcript-file");
const transcriptState = $("review-transcript-state");
const comparison = $("review-comparison");
const privacy = $("review-privacy");
const generate = $("review-generate");
const markdown = $("review-markdown");
const save = $("review-save");
const coachImage = $("coach-image");
const list = $("review-list");
const replacement = $("review-replace");
const sourceLabels = { transcript: "直播逐字稿", notes: "场次说明" };

let available = null, busy = "", items = [];
let coachImagePending = false;
let card = null, activeId = null, savedText = null, pendingReplacement = null;
let sessions = new Map(), selectedSession = null, requestedSession = "", manualMeta = null, linkedActual = null;
let imageReview = false, screenshotRequest = null, screenshotUrl = null, transcriptImport = null;
let leadBatch = "", leadRequest = null, leadSite = "", recentLeads = null;
let liveCards = [], currentLeadAudit = null;
let leadBinding = {state:"off"}, leadUpdated = "", leadOptOut = false, autoPickPending = false;
let suggestedHosts = null;
let previousTrial = null, archiveView = "";
let exportRequest = null, exportInfo = null;
let firstLibrary = true, showingData = true, previewTab = "";
const usedExports = new Set(), pickedExports = new Set(), skippedExports = new Set(), csvAccounts = new Map();

async function reviewsApi(action, payload, { signal, image = false } = {}) {
  const options = { headers: { "X-Workbench": "local" }, signal };
  if (image) options.cache = "no-store";
  if (payload !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(payload);
  }
  let response;
  try {
    response = await fetch("/api/reviews/" + action, options);
  } catch {
    throw new Error("无法连接本机工作台，请确认工作台正在运行。");
  }
  if (response.ok && image) {
    const blob = await response.blob();
    if (blob.type !== "image/png" || !blob.size) {
      throw new Error(action==="coach-image" ? "生成的图片无效，请重试。" : "无法读取这场登记截图。");
    }
    return blob;
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.error || "操作未完成，请重试。");
  return data;
}

function dirty() {
  return Boolean(card && markdown.value !== savedText);
}

function warnBeforeLeaving(event) {
  event.preventDefault();
  event.returnValue = "";
}

function belongsToSelection(item) {
  if (!selectedSession || !item) return false;
  if (item.session_id) return item.session_id === selectedSession.id;
  return Boolean(item.actual_key && (item.actual_key === selectedSession.actual_key ||
    item.actual_key === selectedSession.linked_key));
}

function resultPane() {
  const running = !$("review-running").hidden;
  const report = card && !showingData && !running;
  $("review-context").hidden = Boolean(report || running);
  $("review-editor-form").hidden = $("review-editor-meta").hidden = $("review-chat").hidden = !report;
  $("result-title").textContent = running ? "正在复盘" : report ? "复盘结果" : "本场数据";
  $("result-toggle").hidden = !card || running || !belongsToSelection(card);
  $("result-toggle").textContent = report ? "查看数据" : "返回报告";
  $("result-toggle").disabled = Boolean(busy);
  $("preview-duration").hidden = Boolean(card || running || !selectedSession?.duration);
  $("preview-duration").textContent = selectedSession?.duration ? "实播 " + selectedSession.duration : "";
  const saved = !card && !running && items.find(belongsToSelection);
  $("session-report").hidden = !saved;
  $("session-report").disabled = Boolean(busy || leadRequest);
  $("session-report").onclick = saved ? () => openReview(saved.id) : null;
}

$("result-toggle").onclick = () => {
  showingData = !showingData;
  resultPane();
};

function clearReport() {
  card = activeId = savedText = null;
  showingData = true;
  markdown.value = "";
  coachImage.hidden = true;
  $("teaching-tab").hidden = true;
  $("report-view").replaceChildren();
  $("review-status").textContent = "";
  clearChat();
}

function controls() {
  const changed = dirty();
  const editing = $("review-draft-state");
  editing.hidden = !card;
  editing.textContent = changed ? "未保存" : "已保存";
  editing.classList.toggle("warn", changed);
  editing.classList.toggle("ready", Boolean(card && !changed));
  $("review-source-fields").disabled = Boolean(busy);
  sessionSelect.disabled = !sessions.size || Boolean(leadRequest);
  $("export-refresh").disabled = $("export-panel").hidden || Boolean(exportRequest);
  $("lead-refresh").disabled = !selectedSession || Boolean(leadRequest || autoPickPending);
  $("review-reload").disabled = $("history-refresh").disabled = Boolean(busy || leadRequest);
  generate.disabled = !available || Boolean(busy || transcriptImport || leadRequest || autoPickPending || exportRequest) ||
    !date.value || !host.value.trim() || !sourceText.value.trim() || sourceText.value.length > 1000000 || !privacy.checked;
  generate.textContent = busy === "generate" ? "正在生成…" : "生成复盘";
  markdown.disabled = !card || Boolean(busy);
  save.disabled = Boolean(busy) || !changed || !markdown.value.trim();
  coachImage.disabled = Boolean(busy || coachImagePending);
  save.textContent = busy === "save" ? "正在保存…" : "保存复盘";
  for (const button of list.querySelectorAll("button")) {
    button.disabled = Boolean(busy);
    if (button.dataset.id === activeId) button.setAttribute("aria-current", "true");
    else button.removeAttribute("aria-current");
  }
  $("review-history-open").disabled = $("session-toggle").disabled = Boolean(busy || leadRequest);
  resultPane();
  chatControls();
  if (changed) window.addEventListener("beforeunload", warnBeforeLeaving);
  else window.removeEventListener("beforeunload", warnBeforeLeaving);
}

function showError(message = "") {
  const notice = $("review-error");
  notice.textContent = message;
  notice.hidden = !message;
  if (message) notice.focus();
}

function reviewDetails(item, version) {
  const linked = sessions.get(item.session_id || "actual-" + item.actual_key);
  return [item.date, linked?.start || item.actual_start, linked?.platform || (item.actual_key ? "飞书实播" : ""), linked?.account, item.host,
    sourceLabels[item.source_type], version ? "v" + version : ""].filter(Boolean).join(" · ");
}

function clearScreenshot() {
  screenshotRequest?.abort();
  screenshotRequest = null;
  screenshotLink.hidden = true;
  screenshotLink.removeAttribute("href");
  screenshotImage.removeAttribute("src");
  if (screenshotUrl) URL.revokeObjectURL(screenshotUrl);
  screenshotUrl = null;
}

async function loadScreenshot(session) {
  clearScreenshot();
  screenshotState.textContent = "";
  if (!session) return;
  if (!session.has_screenshot) {
    screenshotState.textContent = "这场回执未留存截图，可以继续使用文字素材复盘。";
    return;
  }
  const request = new AbortController();
  screenshotRequest = request;
  screenshotState.textContent = "正在读取本机截图…";
  try {
    const blob = await reviewsApi("screenshot/" + encodeURIComponent(session.id), undefined, {
      signal: request.signal, image: true,
    });
    if (screenshotRequest !== request) return;
    screenshotUrl = URL.createObjectURL(blob);
    screenshotImage.src = screenshotUrl;
    await screenshotImage.decode();
    if (screenshotRequest !== request) return;
    screenshotLink.href = screenshotUrl;
    screenshotLink.hidden = false;
    screenshotState.textContent = "";
  } catch {
    if (screenshotRequest !== request) return;
    clearScreenshot();
    screenshotState.textContent = "无法读取这场登记截图，可刷新列表后重试。";
  } finally {
    if (screenshotRequest === request) screenshotRequest = null;
  }
}

function selectSession(refresh = false, resetSources = false) {
  const next = sessions.get(sessionSelect.value) ?? null;
  const changed = next?.id !== selectedSession?.id || next?.has_screenshot !== selectedSession?.has_screenshot;
  const reset = changed || resetSources || ["date","start","duration","host","account","platform","linked_key"]
    .some(k => next?.[k] !== selectedSession?.[k]);
  if (next) {
    if (!selectedSession) manualMeta = { date: date.value, host: host.value };
    date.value = next.date;
    host.value = next.host;
  } else if (selectedSession) {
    date.value = manualMeta.date;
    host.value = manualMeta.host;
    manualMeta = null;
  }
  selectedSession = next;
  date.readOnly = host.readOnly = Boolean(next);
  $("manual-meta").hidden = Boolean(next);
  const withReceipt = next && !next.actual_key;
  screenshot.hidden = !withReceipt || !next.has_screenshot;
  if (reset) {
    previewTab = "";
    $("export-panel").open = $("review-data").open = false;
    $("company-panel").open = false;
    $("review-history").replaceChildren();
    $("review-policies").replaceChildren();
    resetExports();
    resetLeads();
    privacy.checked = false;
  } else if (!leadBatch && !leadRequest && !$("lead-progress").textContent) {
    unselectLeads();
  }
  if (changed) {
    showTrial(null);
    resetPictures();
    for (const id of ["review-valid","review-leads"]) {
      $(id).value = "";
      $(id).readOnly = false;
      $(id).placeholder = "未登记";
    }
    $("review-zero").value = "";
  }
  if (changed || (refresh && !screenshotUrl && !screenshotRequest)) loadScreenshot(withReceipt ? next : null);
  const sources = imageReview && next?.has_screenshot ? "材料、登记截图" : "材料";
  $("review-privacy-hint").textContent = "生成时将" + sources + "、参考数据和所选汇总发给智能助手。";
  queueCheck();
  controls();
}

function renderSessions(entries, resetSources) {
  let id = requestedSession || sessionSelect.value;
  if (firstLibrary && !location.search && !sessionStorage.getItem("livestream.review-job") && !id && !hasMaterials()) {
    id = entries[0]?.id || "";
  }
  firstLibrary = false;
  if (linkedActual && !entries.some(x => x.id === linkedActual.id || x.linked_key === linkedActual.actual_key)) {
    entries = [linkedActual, ...entries];
  }
  const candidates = id.startsWith("actual-") ? entries.filter(x=>x.linked_key===id.slice(7) || x.id===id) : [];
  if (candidates.length===1) id = candidates[0].id;
  requestedSession = "";
  sessions = new Map(entries.map(session => [session.id, session]));
  const options = entries.map(session => new Option(sessionLabel(session), session.id));
  sessionSelect.replaceChildren(new Option("手动填写场次", ""), ...options);
  const missing = candidates.length>1 || (id && !sessions.has(id));
  sessionSelect.value = missing ? "" : id;
  sessionSelect.disabled = !entries.length;
  $("session-toggle").hidden = entries.length < 12;
  $("session-toggle").textContent = "查找场次";
  $("session-toggle").setAttribute("aria-expanded","false");
  $("session-find").hidden = true;
  $("session-search").value = "";
  sessionState.textContent = candidates.length>1 ? "同一场实播关联了多条记录，请在列表中核对后选择。" :
    missing ? "找不到这场记录，请刷新实播或重新选择。" :
    entries.length ? "" : "暂无本机登记回执。";
  selectSession(true, resetSources);
}

function renderList() {
  $("review-list-state").textContent = items.length ? "" : "还没有保存的复盘。";
  const rows = items.map(item => {
    const entry = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.id = item.id;
    const title = document.createElement("span");
    title.textContent = item.title;
    const meta = document.createElement("small");
    meta.textContent = reviewDetails(item, item.version);
    button.append(title, meta);
    button.addEventListener("click", () => openReview(item.id));
    entry.append(button);
    return entry;
  });
  list.replaceChildren(...rows);
  controls();
}

function setEditor(next, stored = null) {
  card = next;
  activeId = stored?.id ?? null;
  markdown.value = next.markdown;
  savedText = stored ? markdown.value : null;
  clearChat();
  showingData = false;
  const details = $("review-editor-meta");
  details.textContent = reviewDetails(card, stored?.version);
  resultPane();
  $("report-tabs").hidden = $("review-copy").hidden = false;
  archiveView = "";
  const query = new URLSearchParams(location.search);
  const requestedView = query.get("view");
  showView(stored && stored.id===query.get("id") && ["bands","coach","teaching"].includes(requestedView) ? requestedView : "brief");
  if (stored) queueCheck();
}

async function run(action, work) {
  if (busy) return false;
  busy = action;
  showError();
  $("review-status").textContent = "";
  controls();
  try {
    await work();
    return true;
  } catch (error) {
    showError(error.message);
    return false;
  } finally {
    busy = "";
    controls();
  }
}

function checkBeforeReplace(action, work) {
  if (!dirty()) {
    work();
    return;
  }
  pendingReplacement = work;
  $("review-replace-message").textContent = action + "会替换当前正文。可以先保存当前复盘。";
  $("review-replace-confirm").textContent = "继续" + action;
  replacement.showModal();
}

function openReview(id, fromDashboard=false) {
  $("review-library").close();
  if (id === activeId && !dirty()) {
    showingData = false;
    resultPane();
    focusReport();
    return;
  }
  checkBeforeReplace("打开历史复盘", async () => {
    const ok = await run("open", async () => {
      const data = await reviewsApi("open", { id });
      if (fromDashboard && !belongsToSelection(data.card)) throw new Error("这份复盘的归属已变化，请重新核对。");
      if (!hasMaterials() || belongsToSelection(data.card)) {
        const key = data.card.session_id || (data.card.actual_key &&
          ([...sessions.values()].find(s=>s.linked_key===data.card.actual_key)?.id || "actual-"+data.card.actual_key));
        if (key && sessions.has(key)) {
          sessionSelect.value = key;
          selectSession(true);
        }
      }
      setEditor(data.card, data.item);
      $("review-status").textContent = fromDashboard ? "已打开本场上次保存的复盘。可导入材料，生成新版。" : "已打开本机复盘。";
    });
    if (ok && !fromDashboard) focusReport();
  });
}

async function loadLibrary(initialId, resetSources=false) {
  $("review-list-state").textContent = "正在读取本机复盘…";
  const ok = await run("list", async () => {
    const data = await reviewsApi("library");
    $("review-hosts").replaceChildren(...(data.hosts || []).map(name => new Option(name, name)));
    available = data.available;
    chatAvailable = Boolean(data.chat_available);
    items = data.items;
    const nextImageReview = Boolean(data.image_review);
    if (nextImageReview && !imageReview && selectedSession?.has_screenshot) privacy.checked = false;
    imageReview = nextImageReview;
    leadSite = data.lead_site || "";
    const previousBinding = leadBinding;
    leadBinding = data.lead_binding || {state:"off"};
    recentLeads = data.lead_recent || null;
    if (previousBinding.state === "ready" &&
        (leadBinding.state !== "ready" || leadBinding.notes !== previousBinding.notes)) {
      privacy.checked = false;
      resetLeads();
    }
    if (!leadBatch) liveCards = data.lead_cards || [];
    renderCardCounts(currentLeadAudit);
    $("lead-site").textContent = leadSite ? "公司线索表所在站点为 " + leadSite + "。" : "仅访问你填写的飞书视图。";
    $("lead-url-box").hidden = Boolean(leadSite);
    leadControls();
    $("history-sync").textContent = data.history_updated ? "更新于 " + data.history_updated : "尚未读取飞书历史";
    renderSessions(data.sessions || [], resetSources);
    $("review-availability").textContent = available ? "" : "智能助手当前不可用。已保存的复盘可继续编辑。";
    renderList();
  });
  if (!ok) {
    $("review-list-state").textContent = "未能读取本机复盘，请刷新列表。";
    if (available === null) $("review-availability").textContent = "请刷新列表，重新检查智能助手。";
  } else if (initialId) {
    if (items.some(item => item.id === initialId)) openReview(initialId);
    else showError("找不到这篇复盘，请在历史复盘中选择。");
  }
}

function prefill() {
  const parameters = new URLSearchParams(location.search);
  requestedSession = parameters.get("session") || "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(new Date());
  const fromDay = Object.fromEntries(parts.map(part => [part.type, part.value]));
  const today = [fromDay.year, fromDay.month, fromDay.day].join("-");
  date.max = today;
  const requestedDate = parameters.get("date");
  date.value = requestedDate || today;
  if (!date.validity.valid) date.value = today;
  host.value = (parameters.get("host") || "").trim().slice(0, host.maxLength);
  const actualKey = parameters.get("actual") || "";
  if (!requestedSession && parameters.get("view")==="latest" && /^[0-9a-f]{64}$/.test(actualKey)) {
    // 看板只转到本机实播快照里可唯一确认的场次，失效的链接不自行创建临时场次。
    requestedSession = "actual-"+actualKey;
  } else if (!requestedSession && /^[0-9a-f]{64}$/.test(actualKey) && requestedDate === date.value && host.value) {
    const start = parameters.get("start") || "";
    linkedActual = { id: "actual-" + actualKey, actual_key: actualKey, date: date.value,
      host: host.value, platform: "飞书实播", start: /^\d{2}:\d{2}(?::\d{2})?$/.test(start) ? start : "" };
    requestedSession = linkedActual.id;
  }
  return parameters.get("id");
}

function decodeTranscript(bytes) {
  const options = { fatal: true };
  if (bytes[0] === 0xff && bytes[1] === 0xfe) return new TextDecoder("utf-16le", options).decode(bytes);
  if (bytes[0] === 0xfe && bytes[1] === 0xff) return new TextDecoder("utf-16be", options).decode(bytes);
  try {
    return new TextDecoder("utf-8", options).decode(bytes);
  } catch {
    return new TextDecoder("gb18030", options).decode(bytes);
  }
}

async function importTranscript(inputFiles) {
  const files = [...inputFiles].sort((a,b) => a.name.localeCompare(b.name, "zh-CN", {numeric:true}));
  if (!files.length) return;
  transcriptFile.value = "";
  transcriptImport = files;
  privacy.checked = false;
  transcriptState.textContent = "正在读取本机文件…";
  controls();
  try {
    if (files.reduce((sum,f)=>sum+f.size,0) > 4000000 + 3*files.length) throw new Error("文件过大，请核对逐字稿，总计最多 100 万字。");
    const parts = [];
    for (const file of files) {
      if (!/\.(txt|md|srt|vtt)$/i.test(file.name)) throw new Error("请选择 TXT、MD、SRT 或 VTT 文本文件。");
      const bytes = new Uint8Array(await file.arrayBuffer());
      if (transcriptImport !== files) return;
      let text;
      try {
        text = decodeTranscript(bytes).replace(/\r\n?/g,"\n");
      } catch {
        throw new Error("无法读取文件编码，请将逐字稿另存为 UTF-8 文本后重试。");
      }
      if (!text.trim() || /[\x00-\x08\x0b-\x1f\x7f]/.test(text)) throw new Error(file.name + " 为空或含无效字符。");
      parts.push(text);
    }
    const text = parts.join("\n");
    if (text.length > 1000000) throw new Error("总计最多 100 万字。本次未导入。");
    sourceText.value = text;
    transcriptState.textContent = "已按顺序导入 " + files.map(x=>x.name).join(" → ");
    $("review-edited").checked = false;
    $("review-zero").value = "";
    queueCheck();
  } catch (error) {
    if (transcriptImport === files) transcriptState.textContent = error.message;
  } finally {
    if (transcriptImport === files) {
      transcriptImport = null;
      controls();
    }
  }
}

function hasMaterials() {
  return [sourceText,comparison,$("review-goal"),$("review-comments"),$("review-valid"),$("review-leads")].some(el=>el.value.trim()) ||
    [...pictureInputs.values()].some(x=>x.input.files.length);
}

function sessionLabel(s) {
  const at = s.start?.endsWith(":00") && s.start.length === 8 ? s.start.slice(0,5) : s.start;
  return [s.date, at, s.host, s.platform, s.account].filter(Boolean).join(" · ");
}

$("session-search").oninput = () => {
  const words = $("session-search").value.toLowerCase().trim().split(/\s+/);
  const options = [];
  let count = 0;
  for (const s of sessions.values()) {
    const label = sessionLabel(s);
    const search = label.toLowerCase() + " " + s.date.slice(5).replace("-","月")+"日 "+(s.has_screenshot?"有截图":"");
    const matches = words.every(w=>search.includes(w));
    if (matches) count++;
    if (matches || s.id === selectedSession?.id) options.push(new Option(label,s.id));
  }
  sessionSelect.replaceChildren(new Option("手动填写场次",""),...options);
  sessionSelect.value = selectedSession?.id || "";
  sessionState.textContent = "找到 "+count+" 场，请在列表中选择。";
};
sessionSelect.addEventListener("change", () => {
  if (sessionSelect.value === (selectedSession?.id || "")) return;
  if (dirty() || (selectedSession && (hasMaterials() || transcriptImport))) {
    const loss = dirty() ? "当前材料和未保存的复盘" : "当前逐字稿和补充材料";
    if (!confirm("切换场次会清空" + loss + "。仍要切换吗？")) {
      sessionSelect.value = selectedSession?.id || "";
      return;
    }
    for (const el of [sourceText,comparison,$("review-goal"),$("review-comments")]) el.value = "";
    transcriptImport = null;
    transcriptState.textContent = "";
  }
  clearReport();
  $("session-find").hidden = true;
  $("session-toggle").setAttribute("aria-expanded","false");
  $("session-toggle").textContent = "查找场次";
  if ($("session-search").value) {
    const selected = sessionSelect.value;
    $("session-search").value = "";
    $("session-search").oninput();
    sessionSelect.value = selected;
  }
  sessionState.textContent = "";
  selectSession();
});
window.addEventListener("pagehide", clearScreenshot);
window.addEventListener("pageshow", event => {
  if (event.persisted) loadScreenshot(selectedSession);
});
$("review-source-form").addEventListener("input", event => {
  if ([sessionSelect, $("session-search")].includes(event.target)) return;
  if (event.target !== privacy) privacy.checked = false;
  if ([date, host, sourceText, sourceType, $("review-edited"), $("review-zero"), $("review-offset"), $("review-leads"), $("review-valid")].includes(event.target)) queueCheck();
  if (event.target === sourceText) {
    transcriptImport = null;
    transcriptState.textContent = "";
  }
  controls();
});
sourceType.addEventListener("change", () => {
  const label = sourceLabels[sourceType.value];
  $("review-source-label").textContent = label;
  sourceText.placeholder = sourceType.value === "transcript" ? "粘贴逐字稿或拖入 TXT、MD、SRT、VTT 文件。" : "说明这场讲了什么、遇到什么问题。";
  $("review-transcript-import").hidden = sourceType.value !== "transcript";
  transcriptImport = null;
  transcriptState.textContent = "";
  privacy.checked = false;
  controls();
});
transcriptFile.addEventListener("change", () => importTranscript(transcriptFile.files));
const dropZone = $("transcript-box");
dropZone.ondragover = event => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  if (!busy && sourceType.value === "transcript") dropZone.classList.add("dragging");
};
dropZone.ondragleave = event => {
  if (!dropZone.contains(event.relatedTarget)) dropZone.classList.remove("dragging");
};
dropZone.ondrop = event => {
  if (!event.dataTransfer.files.length) return;
  event.preventDefault();
  dropZone.classList.remove("dragging");
  if (busy || sourceType.value !== "transcript") return;
  if (sourceText.value.trim() && !confirm("导入会替换当前逐字稿，仍要导入吗？")) return;
  importTranscript(event.dataTransfer.files);
};

$("review-source-form").addEventListener("submit", event => {
  event.preventDefault();
  if (generate.disabled) return;
  const payload = {
    date: date.value, host: host.value.trim(), source_type: sourceType.value,
    text: sourceText.value.trim(), privacy_checked: privacy.checked,
  };
  if (selectedSession?.actual_key) {
    payload.actual_key = selectedSession.actual_key;
    payload.actual_start = selectedSession.start;
  } else if (selectedSession) {
    payload.session_id = selectedSession.id;
  }
  if (comparison.value.trim()) payload.comparison = comparison.value.trim();
  payload.comments = $("review-comments").value;
  payload.goal = $("review-goal").value;
  payload.offset = offset();
  payload.edited = sourceType.value === "transcript" && $("review-edited").checked;
  if (previousTrial) {
    payload.trial_ref = previousTrial.ref;
    payload.trial_status = $("trial-status").value;
  }
  Object.assign(payload, leadInputs());
  if (usedExports.size) payload.export_ids = [...usedExports];
  checkBeforeReplace("生成复盘", async () => {
    const ok = await run("generate", async () => {
      payload.pictures = await encodePictures();
      const {job} = await reviewsApi("start", payload);
      sessionStorage.setItem("livestream.review-job", job);
      await waitJob(job);
    });
    if (ok) focusReport();
  });
});

markdown.addEventListener("input", () => {
  archiveView = "";
  $("teaching-tab").hidden = !cardMarkdown(markdown.value,"原话带练");
  if (chatRequest || chatHistory.length) clearChat();
  controls();
});
$("review-editor-form").addEventListener("submit", event => {
  event.preventDefault();
  if (save.disabled) return;
  const payload = { date: card.date, host: card.host, source_type: card.source_type, markdown: markdown.value };
  if (card.session_id) payload.session_id = card.session_id;
  if (card.actual_key) {
    payload.actual_key = card.actual_key;
    payload.actual_start = card.actual_start;
  }
  run("save", async () => {
    const { item } = await reviewsApi("save", payload);
    activeId = item.id;
    savedText = markdown.value;
    $("review-editor-meta").textContent = reviewDetails(item, item.version);
    items = [item, ...items.filter(previous => previous.id !== item.id)];
    renderList();
    $("review-status").textContent = "复盘已保存到本机。";
    queueCheck();
  });
});

$("review-replace-cancel").addEventListener("click", () => {
  pendingReplacement = null;
  replacement.close();
});
replacement.addEventListener("cancel", () => { pendingReplacement = null; });
$("review-replace-confirm").addEventListener("click", () => {
  const work = pendingReplacement;
  pendingReplacement = null;
  replacement.close();
  if (work) work();
});
$("review-reload").addEventListener("click", () => loadLibrary());


function node(tag, text, cls) {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  return el;
}

function exportAccount() {
  return selectedSession?.account?.normalize("NFKC").trim() || "";
}

function toggleExport(item) {
  if (busy || exportRequest) return;
  if (usedExports.has(item.id)) {
    usedExports.delete(item.id);
    pickedExports.delete(item.id);
    skippedExports.add(item.id);
    csvAccounts.delete(item.file_id);
  } else {
    for (const other of exportInfo.items) {
      if (other.kind === item.kind) {
        usedExports.delete(other.id);
        pickedExports.delete(other.id);
        csvAccounts.delete(other.file_id);
      }
    }
    usedExports.add(item.id);
    pickedExports.add(item.id);
    skippedExports.delete(item.id);
    if (!item.named) csvAccounts.set(item.file_id,exportAccount());
  }
  privacy.checked = false;
  renderExports();
  queueCheck();
  controls();
}

function sampleChart(samples, minutes, comments) {
  const wrap=node("div","","sample-chart");
  const svg=(tag,props)=>{
    const el=document.createElementNS("http://www.w3.org/2000/svg",tag);
    for (const [key,value] of Object.entries(props)) el.setAttribute(key,value);
    return el;
  };
  const chart=svg("svg",{viewBox:"0 0 460 176",role:"img","aria-label":"在线快照、进房与离开趋势"});
  const peak=Math.max(...samples.map(row=>row[1]??-1));
  const index=Math.max(0,samples.findIndex(row=>row[1]===peak));
  const cap=Math.max(1,...samples.flatMap(r=>r.slice(1,4).map(n=>n??0)));
  const max=cap<5?cap:Math.ceil(cap/5)*5;
  const x=i=>samples.length===1?230:28+399*i/(samples.length-1);
  const y=v=>143-130*v/max;
  const legend=node("div","","sample-legend");
  ["在线快照","进房","离开"].forEach((name,j)=>legend.append(node("span",name,"sample-"+j)));
  for(const val of new Set([0,Math.round(max/2),max])){
    chart.append(svg("line",{x1:28,x2:427,y1:y(val),y2:y(val),stroke:"var(--line)"}));
    const label=svg("text",{x:24,y:y(val)+4,"text-anchor":"end"});
    label.textContent=val;
    chart.append(label);
  }
  const ticks=Math.min(4,samples.length-1);
  for(let j=0;j<=ticks;j++){
    const i=ticks?Math.round(j*(samples.length-1)/ticks):0;
    const label=svg("text",{x:x(i),y:166,"text-anchor":"middle"});
    label.textContent=samples[i][0].replace("次日","+1 ");
    chart.append(label);
  }
  const colors=["var(--ocean)","var(--amber)","var(--sample-blue,#647ba7)"];
  const ordinal=s=>Number(s.slice(-5,-3))*60+Number(s.slice(-2))+(s.startsWith("次日")?1440:0);
  for(const j of [2,1,0]){
    let d="",pen=false;
    samples.forEach((r,i)=>{
      if (r[j+1]==null) {pen=false; return;}
      const gap=i && ordinal(r[0])-ordinal(samples[i-1][0])!==minutes;
      d+=(pen && !gap?"L":"M")+x(i).toFixed(2)+" "+y(r[j+1]).toFixed(2);
      pen=true;
    });
    chart.append(svg("path",{d,fill:"none",stroke:colors[j],"stroke-width":j?1.6:2.3,"stroke-dasharray":j===2?"4 3":"none"}));
  }
  const cursor=svg("g",{});
  chart.append(cursor);
  const control=node("input","");
  control.type="range";
  control.min=0; control.max=samples.length-1; control.step=1;
  control.setAttribute("aria-label","选择直播时刻");
  const value=node("div","","sample-values");
  value.setAttribute("aria-live","polite");
  function choose(i){
    i=Math.max(0,Math.min(samples.length-1,i));
    const row=samples[i];
    cursor.replaceChildren(svg("line",{x1:x(i),x2:x(i),y1:6,y2:143,stroke:"var(--muted)","stroke-dasharray":"3 3"}));
    for(const j of [2,1,0]){
      if(row[j+1]!=null) cursor.append(svg("circle",{cx:x(i),cy:y(row[j+1]),r:4,stroke:"var(--paper,white)",fill:colors[j]}));
    }
    control.value=i; control.setAttribute("aria-valuetext",row[0]);
    const commentCount=minutes===1 && comments?comments[row[0]]:row[5];
    const readings=[row[0],row[1],row[2],row[3],row[4],commentCount];
    value.replaceChildren(...["时间","在线","进房","离开","评论人数","评论条数"].map((label,j)=>{
      const cell=node("div","");
      cell.append(node("small",label),node("strong",readings[j]??"—"));
      return cell;
    }));
  }
  chart.onpointerdown=e=>{
    const area=chart.getBoundingClientRect();
    if(area.width) choose(Math.round(((e.clientX-area.left)*460/area.width-28)/399*(samples.length-1)));
  };
  control.oninput=()=>choose(Number(control.value));
  choose(index);
  wrap.append(legend,chart,control,value,node("p","拖动滑块查看每 "+minutes+" 分钟的数据，缺失值显示为横线。"+
    (comments && minutes===1?"评论条数按汇总表的时间统计。":""),"review-hint"));
  return wrap;
}

function detailTable(headers, body) {
  const wrap=node("div","","detail-scroll");
  const table=node("table","","detail-table");
  const head=table.createTHead().insertRow();
  for(const label of headers) head.append(node("th",label));
  const rows=table.createTBody();
  for(const row of body){
    const tr=rows.insertRow();
    for(const value of row) tr.insertCell().textContent=value??"—";
  }
  wrap.append(table);
  return wrap;
}

// 本地数据预览不发起生成请求，和已生成的报告各自保留查看位置。
function previewMetrics(metrics = {}) {
  const panel = $("preview-metrics");
  const rest = $("preview-fallback");
  const numeric = key => metrics[key] !== undefined && metrics[key] !== null && metrics[key] !== "";
  const primary = ["场观","最高在线人数","人均观看时长","净增关注","新增关注","观看人次","评论人数"].filter(numeric).slice(0,4);
  const label = k => ({"最高在线人数":"最高在线","人均观看时长":"人均观看"})[k] || k;
  const format = k => typeof metrics[k] === "number" ? metrics[k].toLocaleString("zh-CN") : String(metrics[k]);
  panel.replaceChildren(...primary.map(k => {
    const cell = node("div","");
    const value = node("dd",format(k));
    if (k==="人均观看时长") value.append(node("small","秒"));
    cell.append(node("dt",label(k)),value);
    return cell;
  }));
  panel.hidden = !primary.length;
  const extra = ["直播曝光人数","直播曝光次数","直播有效进房率","平均在线人数","观看人次","评论人数","评论次数",
    "分享直播间人数","分享次数","毛线索","有效线索"].filter(k=>numeric(k) && !primary.includes(k));
  rest.replaceChildren(...extra.map(k=>{
    const line = node("div","");
    line.append(node("span",k),node("strong",format(k)));
    return line;
  }));
  rest.hidden = !extra.length || Boolean($("preview-sections").childElementCount);
  $("preview-empty").hidden = Boolean(primary.length || extra.length || $("preview-sections").childElementCount);
  $("empty-heading").textContent = selectedSession ? "暂无本场指标" : "手动复盘";
  $("empty-hint").textContent = selectedSession ? "可用逐字稿或场次说明生成复盘。" : "填写日期和主播，补充逐字稿或场次说明。";
}

function selectPreview(key) {
  previewTab = key;
  for (const b of $("preview-tabs").children) b.setAttribute("aria-pressed",String(b.dataset.detail===key));
  for (const section of $("preview-sections").children) section.hidden = section.dataset.detail!==key;
}

function addPreview(item, details, label) {
  const button = node("button",item.kind);
  button.type = "button";
  button.dataset.detail = item.key;
  button.onclick = () => selectPreview(item.key);
  const section = node("section","","preview-section");
  section.id = "preview-" + item.key;
  section.setAttribute("aria-label",item.kind);
  section.dataset.detail = item.key;
  button.setAttribute("aria-controls",section.id);
  const summary = details.querySelector("summary");
  const headline = node("div","","preview-headline");
  headline.append(node("strong",summary.textContent.replace("，查看曲线","")),node("span",label,"review-hint"));
  section.append(headline,...Array.from(details.children).slice(1));
  $("preview-tabs").append(button);
  $("preview-sections").append(section);
}

function resetPreview() {
  $("preview-tabs").replaceChildren();
  $("preview-tabs").hidden = true;
  $("preview-sections").replaceChildren();
  previewMetrics();
}

function renderDetail(item,active,box,top,use,selected) {
  const d=item.detail;
  const details=node("details","","review-more");
  const summary=node("summary","");
  details.append(summary);
  let count=d.rows+" 行";
  if(item.key==="trend"){
    count=d.used+" 个时间点";
    const available=active.filter(x=>x.discussion && x.discussion.timed);
    const points=available.length===1?available[0].comment_minutes:null;
    const peak=d.online_peak;
    summary.textContent=peak?peak.time+" 在线最高 "+peak.value+" 人，查看曲线":"查看分时曲线";
    details.append(sampleChart(item.preview,d.minutes,points));
    if(d.gaps) details.append(node("p","有缺失时段，横轴只显示已获取的采样点。","review-hint"));
  } else if(item.key==="videos"){
    count=d.rows+" 条";
    summary.textContent=d.visits?"引流 "+d.visits+" 人次，首位占 "+d.top[0].share:"未记录到引流人次";
    details.append(node("p",d.active+" 条有引流。占比只在本份短视频明细内计算。","review-hint"),
      detailTable(["短视频及发布日","曝光人次","引流人次","占比"],item.preview.map(x=>
        [(x.title.split("＃")[0].trim()||x.title)+" "+x.date.slice(0,10),x.exposure,x.visits,x.share])));
  } else {
    count=d.views+" 名观众";
    const age=d.groups["年龄段"]?.[0];
    const area = (d.groups["省市地域"] || d.groups["地域TOP榜"])?.[0];
    const top = [age, area].filter(Boolean).map(item => item.name + " " + item.share);
    summary.textContent=top.join("，")||"查看观众分布";
    const pick=node("select","","detail-dimension");
    pick.setAttribute("aria-label","查看画像维度");
    const pane=node("div","");
    for(const name of Object.keys(item.preview)) pick.append(new Option(name,name));
    pick.onchange=()=>pane.replaceChildren(detailTable([pick.value,"人数","占比"],
      item.preview[pick.value].map(x=>[x.name,x.count,x.share])));
    pick.onchange();
    details.append(pick,pane);
  }
  const version=(item.desktop?" · 混合导入":"")+(exportInfo.items.filter(x=>x.kind===item.kind).length>1?" · "+item.updated:"");
  top.append(node("strong",(selected?"":"未选 · ")+item.kind+" · "+count+version),use);
  if (d.notes.length) {
    const notes=node("details","","review-more detail-notes");
    notes.append(node("summary","数据说明"),...d.notes.map(note=>node("p",note,"review-hint")));
    details.append(notes);
  }
  box.append(top);
  if (selected) {
    addPreview(item, details, count);
    const caption = node("p",summary.textContent.replace("，查看曲线",""),"review-hint");
    box.append(caption);
  } else box.append(details);
}

function exportBadge(data) {
  if (!exportInfo) return;
  const {items,skipped,detail_error} = exportInfo;
  const badge = $("export-badge");
  const active = items.filter(x=>usedExports.has(x.id));
  const details = active.filter(x=>x.detail);
  const parts = [];
  if (active.some(x=>!x.detail)) parts.push("已用汇总");
  if (details.length) parts.push("明细 "+details.length+"/3");
  const review = items.filter(x=>!active.some(y=>y.kind===x.kind) && !skippedExports.has(x.id));
  let action = "";
  if (detail_error) action="场次待核对";
  else if (review.some(x=>review.filter(y=>x.kind===y.kind).length>1)) action="有多个版本";
  else if (review.some(x=>!x.named)) action="账号待确认";
  else if (data?.original_comments!==undefined) action="已核对评论次数";
  else if (data?.conflicts?.length) action="有数据差异";
  else if (skipped) action="有文件未识别";
  if (action) parts.push(action);
  badge.textContent = parts.join(" · ") || (items.length ? "未选用" : "未找到，可选填");
  badge.classList.toggle("needs-check", Boolean(action && action!=="已核对评论次数"));
  badge.classList.toggle("matched",Boolean(active.length));
}

function renderExports() {
  const {items,registered,skipped} = exportInfo;
  const list = $("export-matches"), status = $("export-status");
  list.replaceChildren();
  resetPreview();
  $("export-summary").replaceChildren();
  const active = items.filter(x=>usedExports.has(x.id));
  const alternatives = node("details","","review-more");
  alternatives.append(node("summary","查看同场的其他版本"));
  const unselected = items.filter(x=>!active.some(y=>y.kind===x.kind));
  let hint = items.length ? "" : "没找到这场的本机报表，仍可用登记资料复盘。";
  if (unselected.some(x=>!x.named)) {
    hint = "CSV 没有账号。请确认来自「" + selectedSession.account + "」。本页会记住这份表对应的账号。";
  }
  if (unselected.some(x=>unselected.filter(y=>y.kind===x.kind).length>1)) hint += " 同类报表有多个版本，请选一份。";
  if (skipped) hint += " 已跳过 " + skipped + " 份无法核对的文件。";
  if (exportInfo.detail_error) hint += " "+exportInfo.detail_error;
  status.textContent = hint;
  const order = {"CSV":0,"JSON":1,"分时趋势":2,"引流短视频":3,"观众画像":4};
  for (const item of [...items].sort((a,b)=>order[a.kind]-order[b.kind])) {
    const selected = usedExports.has(item.id);
    const box = node("div","","export-item" + (selected?" selected":""));
    const top = node("div","","lead-row");
    const title = [selected?"已使用":"",item.kind,item.named?"账号一致":"无账号",item.metrics["场观"]===undefined?"":"场观 "+item.metrics["场观"],item.duration];
    const use = node("button",selected?"不用这份":item.named?"使用这份":"确认使用", selected?"link":"soft");
    use.type="button";
    use.setAttribute("aria-pressed",String(selected));
    use.setAttribute("aria-label",use.textContent+" "+item.kind+(item.named?"":" 无账号"));
    use.onclick=()=>toggleExport(item);
    const otherVersion = !selected && active.some(x=>x.kind===item.kind);
    if (item.detail) {
      renderDetail(item,active,box,top,use,selected);
      (otherVersion ? alternatives : list).append(box);
      continue;
    }
    top.append(node("strong",title.filter(Boolean).join(" · ")), use);
    const details = node("details","","review-more");
    const summary = node("summary","");
    details.append(summary,node("p",(item.filename||(item.desktop?"混合导入":"本机文件"))+" · "+item.updated+(item.named?" · 账号一致":""),"review-hint"));
    if (item.excluded?.length) details.append(node("p",item.excluded.join(""),"review-hint limited"));
    if (item.discussion) {
      const {count,timed,topics} = item.discussion;
      const labels = Object.entries(topics).map(([name,n])=>name+" "+n+" 条");
      details.append(node("p","评论明细 "+count+" 条，能定位 "+timed+" 条。" +
        (labels.length ? labels.join("、")+"。一条评论可涉及多个主题。" : ""),"review-hint"));
    }
    let adds=0, diffs=0;
    for (const [key,value] of Object.entries(item.metrics)) {
      const unit = key==="人均观看时长"?" 秒":"";
      const base = registered[key];
      const another = active.find(x=>x.kind!==item.kind && x.metrics[key]!==undefined);
      const conflict = base!==undefined ? value!==base : another && another.metrics[key]!==value;
      const row = node("div","","metric"+(conflict?" different":""));
      let label = value+unit;
      if (conflict) {
        diffs++;
        label = base!==undefined ? "登记 "+base+unit+"　报表 "+label :
          another.kind+" "+another.metrics[key]+unit+"　"+item.kind+" "+label+" · 待核对";
      } else if (base===undefined) {
        adds++;
        label += selected?" · 补充":" · 可补充";
      }
      row.append(node("span",key),node("span",label));
      details.append(row);
    }
    summary.textContent = [(selected?"已补充 ":"可补充 ")+adds+" 项",diffs?diffs+" 项差异":"", "查看明细"].filter(Boolean).join(" · ");
    box.append(top,details);
    (otherVersion ? alternatives : list).append(box);
  }
  if (alternatives.childElementCount>1) list.append(alternatives);
  const tabs = $("preview-tabs");
  tabs.hidden = tabs.childElementCount<2;
  if (tabs.firstChild) {
    selectPreview([...tabs.children].some(t=>t.dataset.detail===previewTab) ? previewTab : tabs.firstChild.dataset.detail);
    if (tabs.hidden) {
      const heading = $("preview-sections").querySelector(".preview-headline strong");
      heading.textContent = tabs.firstChild.textContent + " · " + heading.textContent;
    }
  }
  previewMetrics(registered);
  exportBadge();
}

function showExportSummary(data) {
  exportBadge(data);
  const box = $("export-summary");
  box.replaceChildren();
  const missing=Object.entries({trend:"分时趋势",videos:"短视频",audience:"观众画像"})
    .filter(([key])=>!data?.[key]).map(([,name])=>name);
  if(missing.length<3) box.append(node("strong","已采用 "+(3-missing.length)+" / 3 份明细"+
    (missing.length?"，未采用"+missing.join("、"):"")));
  for(const note of data?.conflicts||[]) {
    if (!note.includes("明细")) continue;
    box.append(node("div",note,"limited"));
  }
  if (data?.original_comments!==undefined) {
    box.append(node("div","登记的 "+data.original_comments+" 次与报表的评论人数相同。明细核实为 "+
      data.added["评论次数"]+" 次，仅本次复盘采用，飞书原值保留。","limited"));
  }
  const windows = data?.discussion?.windows;
  if (!windows?.length) return;
  const peak = Math.max(...windows.map(x=>x.count));
  const top = windows.filter(x=>x.count===peak);
  const times = top.slice(0,2).map(x=>x.time).join("、") + (top.length>2?" 等 "+top.length+" 段":"");
  box.append(node("div","可定位 "+data.discussion.timed+" 条评论。"+times+" 最多，"+(top.length>1?"每段":"")+peak+" 条。"));
}

function resetExports() {
  exportRequest?.abort();
  exportRequest = null;
  usedExports.clear();
  exportInfo = null;
  skippedExports.clear();
  pickedExports.clear();
  const s = selectedSession;
  $("export-panel").hidden = s?.platform !== "视频号" || !s.account || !s.duration;
  resetPreview();
  $("export-badge").className = "";
  $("export-badge").textContent = "未匹配";
  $("export-status").textContent = "将报表放入上方对应目录，再点「匹配本机报表」。";
  $("desktop-folder").hidden = false;
  $("export-refresh").textContent = "匹配本机报表";
  $("export-matches").replaceChildren();
  $("export-summary").replaceChildren();
}

async function readExports() {
  const s = selectedSession, status = $("export-status");
  if (busy || exportRequest || !s || $("export-panel").hidden) return;
  const previous = new Set(usedExports);
  usedExports.clear();
  exportInfo = null;
  resetPreview();
  $("export-badge").className = "";
  $("export-badge").textContent = "正在匹配…";
  $("export-matches").replaceChildren();
  $("export-summary").replaceChildren();
  const req = new AbortController();
  exportRequest = req;
  status.textContent="正在匹配本机报表…";
  const payload={date:s.date,host:s.host,source_type:sourceType.value};
  if (s.actual_key) payload.actual_key=s.actual_key;
  else payload.session_id=s.id;
  controls();
  try {
    const info=await reviewsApi("exports",payload,{signal:req.signal});
    if (exportRequest!==req) return;
    exportInfo=info;
    for (const item of info.items) {
      const group = info.items.filter(x=>x.kind===item.kind);
      const retained = group.some(x=>pickedExports.has(x.id));
      const auto = info.preferred.includes(item.id) ||
        (group.length===1 && csvAccounts.get(item.file_id)===exportAccount());
      if (pickedExports.has(item.id) || (!retained && auto && !skippedExports.has(item.id))) usedExports.add(item.id);
    }
    renderExports();
    $("export-refresh").textContent="重新匹配报表";
    if (info.items.length && !usedExports.size && $("export-badge").classList.contains("needs-check")) {
      $("export-panel").open = true;
    }
  } catch (e) {
    if (exportRequest===req) {
      status.textContent=e.message+" 可继续使用登记资料。";
      $("export-badge").textContent="读取失败，点此查看";
      $("export-badge").className="needs-check";
    }
  } finally {
    if (exportRequest===req) {
      exportRequest=null;
      if (usedExports.size!==previous.size || [...usedExports].some(id=>!previous.has(id))) privacy.checked=false;
      queueCheck();
      controls();
    }
  }
}

$("export-refresh").onclick=()=>readExports();
for (const id of ["export-folder","detail-folder","desktop-folder"]) $(id).onclick=async()=>{
  try { await reviewsApi("exports/folder",{details:id==="detail-folder",desktop:id==="desktop-folder"}); }
  catch (e) { $("export-status").textContent=e.message; }
};

const chatQuestion = $("chat-question");
const chatLog = $("chat-log");
const chatState = $("chat-state");
let chatHistory = [], chatRequest = null, chatAvailable = false;

function chatControls() {
  const ready = Boolean(card && markdown.value.trim() && chatAvailable);
  chatQuestion.disabled = !ready || Boolean(busy || chatRequest);
  $("chat-send").disabled = chatQuestion.disabled || !chatQuestion.value.trim();
  $("chat-clear").hidden = !chatLog.childElementCount;
  $("chat-help").textContent = !card ? "生成或打开历史复盘后，就能围绕报告提问。" :
    !chatAvailable ? "当前智能助手暂不支持对话。" :
    !markdown.value.trim() ? "先填写复盘正文，再向助手提问。" :
    "只发送上方报告和最近 6 轮对话。请勿输入客户信息。";
}

function clearChat() {
  chatRequest?.abort();
  chatRequest = null;
  chatHistory = [];
  chatLog.replaceChildren();
  chatQuestion.value = "";
  chatState.textContent = "";
  chatState.classList.remove("failed");
  chatControls();
}

function chatMessage(role, text) {
  const message = node("p", text, "chat-" + role);
  message.setAttribute("aria-label", role === "user" ? "我" : "复盘助手");
  chatLog.append(message);
  chatLog.scrollTop = chatLog.scrollHeight;
  return message;
}

$("chat-clear").onclick = clearChat;
chatQuestion.oninput = chatControls;
chatQuestion.onkeydown = event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    if (!$("chat-send").disabled) $("chat-form").requestSubmit();
  }
};
$("chat-form").onsubmit = async event => {
  event.preventDefault();
  if ($("chat-send").disabled || !card || chatRequest) return;
  const question = chatQuestion.value.trim();
  const request = chatRequest = new AbortController();
  const payload = {
    date: card.date, host: card.host, source_type: card.source_type,
    markdown: markdown.value, question, history: chatHistory.slice(-6)
  };
  const bubble = chatMessage("user",question);
  chatState.classList.remove("failed");
  chatState.textContent = "正在阅读这份复盘…";
  chatQuestion.value = "";
  chatControls();
  try {
    const {reply} = await reviewsApi("chat",payload,{signal:request.signal});
    if (chatRequest !== request) return;
    chatHistory.push({question,reply});
    chatMessage("assistant",reply);
    chatState.textContent = "";
  } catch (error) {
    if (chatRequest !== request) return;
    bubble.remove();
    chatQuestion.value = question;
    chatState.textContent = error.message;
    chatState.classList.add("failed");
  } finally {
    if (chatRequest === request) {
      chatRequest = null;
      chatControls();
      if (document.activeElement === document.body) chatQuestion.focus({preventScroll:true});
    }
  }
};

$("review-history-open").onclick = () => $("review-library").showModal();
$("review-library-close").onclick = () => $("review-library").close();
$("session-toggle").onclick = () => {
  const find = $("session-find");
  find.hidden = !find.hidden;
  $("session-toggle").textContent = find.hidden ? "查找场次" : "收起查找";
  $("session-toggle").setAttribute("aria-expanded",String(!find.hidden));
  if (find.hidden) {
    $("session-search").value = "";
    $("session-search").oninput();
    sessionState.textContent = "";
  } else $("session-search").focus();
};

const pictureInputs = new Map();
for (const label of ["数据大屏","渠道流量","观众画像","引流短视频","评论记录"]) {
  const field = node("div","");
  const picker = node("label",label,"file-pick");
  const input = document.createElement("input");
  input.type = "file";
  input.accept = "image/png,image/jpeg,image/webp";
  input.setAttribute("aria-label",label);
  const state = node("small","未选择");
  const remove = node("button","移除","link");
  remove.type = "button";
  remove.hidden = true;
  function change() {
    const file = input.files[0];
    state.textContent = file ? file.name : "未选择";
    remove.hidden = !file;
    privacy.checked = false;
    controls();
  }
  remove.onclick = () => { input.value=""; change(); };
  input.onchange = change;
  picker.append(input);
  field.append(picker,state,remove);
  $("review-pictures").append(field);
  pictureInputs.set(label,{input,remove});
}

function resetPictures() {
  for (const {input,remove} of pictureInputs.values()) if (input.value) remove.click();
}

async function encodePictures() {
  const pictures = {};
  let size = 0;
  for (const [label,{input}] of pictureInputs) {
    const file = input.files[0];
    if (!file) continue;
    size += file.size;
    if (file.size>12*1024*1024 || size>24*1024*1024) throw new Error("单张截图不超过 12 MB，合计不超过 24 MB。");
    pictures[label] = await new Promise((resolve,reject)=>{
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(",")[1]);
      reader.onerror = () => reject(new Error("截图读取失败，请重新选择。"));
      reader.readAsDataURL(file);
    });
  }
  return pictures;
}

function renderCardCounts(audit=null) {
  currentLeadAudit = audit;
  for (const id of ["lead-cards","lead-cards-result"]) {
    $(id).replaceChildren(...liveCards.map((label,i)=>
      node("span",label+(audit?" · "+(audit["card_"+(i+1)]||0)+" 条":""))));
  }
}

function leadControls() {
  const running = Boolean(leadRequest);
  const ready = leadBinding.state === "ready";
  const expired = leadBinding.state === "renew";
  $("lead-open").hidden = running;
  $("lead-open").textContent = ready ? "设置" : expired ? "重新授权" : "授权设置";
  $("lead-refresh").textContent = leadBatch ? "重新关联线索" : "关联飞书线索";
  const reuse = $("lead-reuse");
  reuse.hidden = !ready || !recentLeads || !!leadBatch || running || !(selectedSession?.actual_key || selectedSession?.linked_key);
  if (!reuse.hidden) reuse.textContent = "沿用 "+recentLeads.updated+" 核对的线索";
  $("lead-names").hidden = !ready || running || !leadBatch || suggestedHosts === null;
  $("lead-names").textContent = suggestedHosts ? "核对主播名称 · "+suggestedHosts+" 个建议" : "核对主播名称";
  $("lead-binding").textContent = expired ? "授权待更新" : ready ?
    "已记住授权" + (leadUpdated ? " · " + leadUpdated.slice(-5) + " 更新" : "") : "未保存授权";
  $("lead-begin").disabled = $("lead-once").disabled = !selectedSession || running || !(ready || leadSite || $("lead-url").value.trim());
  $("lead-begin").textContent = ready ? "保存并关联" : expired ? "重新授权并关联" : "关联并记住授权";
  $("lead-once").hidden = ready;
  $("lead-disconnect").hidden = !ready && !expired;
  $("lead-title").textContent = ready ? "飞书线索设置" : "关联飞书线索";
  $("lead-explain").textContent = ready ?
    "已记住授权。点击关联时才读取线索，匹配的汇总仅用于本场，可随时撤销。" :
    "记住授权后，下次点「关联飞书线索」即可读取。授权在本机加密保存，不保存客户明细。选「仅本次授权」不会保存授权。";
  $("lead-link").hidden = !leadRequest?.ticket || !$("lead-link").hasAttribute("href");
  $("lead-cancel").hidden = !leadRequest?.ticket;
  $("history-refresh").disabled = running || Boolean(busy);
}

function usingLeads() {
  return $("lead-use").getAttribute("aria-pressed") === "true";
}

function setLeadUse(use) {
  $("lead-use").setAttribute("aria-pressed",String(use));
  $("lead-use").textContent = use ? "已用于本场 · 撤销" : "用于本场";
  $("manual-leads").hidden = $("manual-hint").hidden = use;
  for (const id of ["review-leads","review-valid"]) $(id).disabled = use;
}

function unselectLeads() {
  setArchive("");
  setLeadUse(false);
  $("lead-use-box").hidden = $("lead-preview").hidden = true;
  $("lead-preview").textContent = "";
  $("lead-detail").hidden = !leadBatch;
  $("lead-detail").open = false;
  const badge = $("lead-badge");
  badge.className = "";
  badge.textContent = !selectedSession ? "请选择已登记场次" : leadBatch ? "正在匹配本场…" :
    leadRequest ? "正在关联…" : leadBinding.state==="renew" ? "请重新授权" : "未关联";
}

function resetLeads() {
  leadBatch = leadUpdated = "";
  leadOptOut = autoPickPending = false;
  suggestedHosts = null;
  $("lead-state").textContent = $("lead-progress").textContent = "";
  $("lead-progress").classList.remove("failed");
  renderCardCounts();
  unselectLeads();
  leadControls();
}

function finishLeads(message,failed=false) {
  clearTimeout(leadRequest?.timer);
  $("lead-new").hidden = true;
  $("lead-choices").replaceChildren();
  leadRequest = null;
  $("lead-link").removeAttribute("href");
  $("lead-state").textContent = leadBatch ? message : "";
  $("lead-progress").textContent = leadBatch ? "" : message;
  $("lead-progress").classList.toggle("failed",failed);
  if (!leadBatch) unselectLeads();
  if (failed) {
    $("lead-badge").textContent = "关联失败，点此查看";
    $("lead-badge").className = "needs-check";
    $("company-panel").open = true;
  }
  leadControls();
  controls();
}

function auditLeadMessage(info) {
  const a=info.audit;
  const reasons={time_omitted:"缺少来电时间",time_blank:"时间内容为空",time_unsupported:"时间格式不清",time_only:"缺少日期",time_no_year:"缺年份",time_date_only:"只有日期",time_midnight:"零点待确认",time_invalid:"时间写法未识别",no_account:"账号未匹配",no_host:"主播不明",ambiguous:"多场重叠",out_of_slot:"不在已登记时段内",conflict:"主播不符"};
  const unmatched=Object.entries(reasons).filter(([k])=>a[k]).map(([k,v])=>v+" "+a[k]);
  const lines=["所选视图的匹配情况（"+info.updated+"）",
    "可见 "+a.rows+" 条，其中直播卡号 "+(a.live||0)+" 条，能确定场次 "+(a.match||0)+" 条。"];
  if (!a.live) lines.push("没有识别到符合规则的卡号，请核对指定视图，直播卡号需以“直播”或“【直播”开头。");
  if (a.no_card) lines.push("卡号为空或不可识别 "+a.no_card+" 条。");
  if (unmatched.length) lines.push("没能匹配的原因有 "+unmatched.join(" 条、")+" 条。");
  if (info.skipped.length) lines.push("本次未读取的列有 "+info.skipped.join("、")+"。");
  lines.push("各卡号的来电总数（含尚未匹配场次的来电）");
  return lines.join("\n");
}

function promptNewCards(req,info) {
  $("company-panel").open = true;
  $("lead-badge").textContent = "新卡号待确认";
  $("lead-badge").className = "needs-check";
  liveCards=info.cards;
  renderCardCounts();
  $("lead-link").hidden=true;
  $("lead-link").removeAttribute("href");
  $("lead-new-title").textContent="发现 "+info.candidates.length+" 个新卡号";
  $("lead-progress").textContent="请在 5 分钟内确认新卡号。";
  $("lead-choices").replaceChildren(...info.candidates.map(name=>{
    const label=document.createElement("label");
    const input=document.createElement("input");
    input.type="checkbox";
    input.value=name;
    input.onchange=()=>{
      $("lead-approve").disabled=!$("lead-choices").querySelector("input:checked");
    };
    label.append(input,node("span",name));
    return label;
  }));
  $("lead-approve").disabled=true;
  $("lead-new").hidden=false;
  $("lead-badge").textContent="新卡待确认";
  $("lead-new").scrollIntoView({block:"nearest"});
  req.timer=setTimeout(()=>{
    if (req===leadRequest) {
      finishLeads("卡号选择已过期。未添加新卡号，请重新核对。",true);
      unselectLeads();
    }
  },300000);
}

function chooseLeadCards(skip) {
  const req=leadRequest;
  if (!req || $("lead-new").hidden) return;
  const cards=skip?[]:Array.from($("lead-choices").querySelectorAll("input:checked"),x=>x.value);
  if (!skip && !cards.length) return;
  clearTimeout(req.timer);
  $("lead-new").hidden=true;
  $("lead-progress").textContent="正在匹配来电和直播场次…";
  pollLeads(req,cards);
}
$("lead-approve").onclick=()=>chooseLeadCards(false);
$("lead-skip").onclick=()=>chooseLeadCards(true);

function startReading() {
  const req = leadRequest = {};
  leadBatch = leadUpdated = "";
  autoPickPending = false;
  renderCardCounts();
  unselectLeads();
  privacy.checked = false;
  controls();
  leadControls();
  queueCheck();
  $("lead-progress").classList.remove("failed");
  return req;
}

async function readFailed(req, error) {
  const status = await reviewsApi("leads/status",{}).catch(()=>null);
  if (leadRequest !== req) return;
  if (status) leadBinding = status;
  finishLeads(error.message,true);
}

function receiveLeads(req, info) {
  if (leadRequest !== req) return;
  if (info.state === "cards") {
    req.ticket = info.ticket || req.ticket;
    leadControls();
    promptNewCards(req,info);
    return;
  }
  liveCards = info.cards;
  recentLeads = info.automatic ? {batch:info.batch, updated:info.updated, suggested_hosts:info.suggested_hosts} : null;
  if (info.automatic) leadBinding = {state:"ready",notes:info.notes};
  applyLeadResult(info,auditLeadMessage(info),info.automatic);
}

function applyLeadResult(info, message, useIfMatched) {
  leadBatch = info.batch;
  suggestedHosts = info.suggested_hosts ?? null;
  leadUpdated = info.updated;
  autoPickPending = useIfMatched && Boolean(selectedSession) && !leadOptOut;
  renderCardCounts(info.audit);
  privacy.checked = false;
  unselectLeads();
  finishLeads(message);
  queueCheck();
}

async function pollLeads(req,cards=null) {
  if (leadRequest !== req) return;
  try {
    const info = cards===null ? await reviewsApi("leads/poll",{ticket:req.ticket}) :
      await reviewsApi("leads/choose",{ticket:req.ticket,confirmed:true,cards});
    if (leadRequest !== req) return;
    if (info.state === "pending") {
      req.timer = setTimeout(()=>pollLeads(req),5100);
      return;
    }
    receiveLeads(req,info);
  } catch(error) {
    if (leadRequest === req) await readFailed(req,error);
  }
}

async function syncBoundLeads(options={}) {
  if (!selectedSession || busy || leadRequest || leadBinding.state !== "ready") return;
  const req = startReading();
  $("lead-progress").textContent = "正在读取公司线索表，匹配直播场次…";
  try {
    const info = await reviewsApi("leads/sync",options);
    receiveLeads(req,info);
  } catch (error) {
    await readFailed(req,error);
  }
}

$("lead-refresh").onclick = () => {
  if (!selectedSession || busy || leadRequest) return;
  if (leadBinding.state === "ready") return syncBoundLeads();
  $("lead-open").click();
};
$("lead-reuse").onclick = () => {
  if (!recentLeads || $("lead-reuse").hidden || busy || leadRequest || !selectedSession) return;
  // 只将本次点击的批次交给本机 /check，再核对当前场次。失败时不自动请求飞书。
  applyLeadResult(recentLeads,"沿用 "+recentLeads.updated+" 的线索汇总，未重新读取飞书。",true);
};
const namesDialog = $("names-dialog");
let namesBatch = "", savingNames = false;
function validateNames() {
  const selects = Array.from($("names-rows").querySelectorAll("select"));
  const selected = selects.map(s=>s.value).filter(Boolean);
  const duplicate = new Set(selected).size !== selected.length;
  $("names-status").textContent = duplicate ? "同一个飞书姓名只能对应一位主播。" : "";
  $("names-save").disabled = duplicate || !selects.some(s=>s.value !== s.dataset.current);
}

function renderNameChoice(row) {
  const label = node("label","","name-choice");
  const caption = node("strong",row.host);
  const status = node("small","");
  caption.append(status);
  const select = document.createElement("select");
  select.setAttribute("aria-label",row.host+"的飞书姓名");
  select.autocomplete = "off";
  select.dataset.host = row.host;
  select.dataset.current = row.current;
  select.add(new Option(row.exact ? "同名已匹配 · "+row.exact+" 条" : row.choices.length ? "暂不对应" : "暂无对应姓名",""));
  for (const item of row.choices) {
    const count = item.count ? " · "+item.count+" 条" : "";
    select.add(new Option(item.name+count,item.name));
  }
  select.disabled = !row.choices.length;
  select.value = row.current || row.suggested;
  function update() {
    const proposed = select.value && select.value !== row.current;
    status.textContent = proposed ? (select.value === row.suggested ? "建议" : "待确认") :
      select.value ? "已确认" : row.current ? "将解除" : row.exact ? "同名" : "";
    status.classList.toggle("proposed",Boolean(proposed || (!select.value && row.current)));
  }
  select.onchange = () => { update(); validateNames(); };
  update();
  label.append(caption,select);
  return label;
}

$("lead-names").onclick = async () => {
  const batch = leadBatch;
  if (!batch || leadRequest) return;
  namesBatch = batch;
  $("names-save").disabled = true;
  $("names-status").textContent = "正在读取本机的名称对应…";
  namesDialog.showModal();
  try {
    const info = await reviewsApi("leads/names",{batch});
    if (!namesDialog.open || batch !== namesBatch || batch !== leadBatch) return;
    $("names-rows").replaceChildren(...info.rows.map(renderNameChoice));
    $("names-accounts").hidden = !info.accounts.length;
    $("names-accounts").replaceChildren(...info.accounts.map(pair=>
      node("p","已确认是同一个"+pair.platform+"　"+pair.source+" ↔ "+pair.account)));
    validateNames();
  } catch (error) {
    $("names-status").textContent = error.message;
  }
};
namesDialog.oncancel = event => { if (savingNames) event.preventDefault(); };
namesDialog.onclose = () => {
  namesBatch = "";
  $("names-rows").replaceChildren();
  $("names-accounts").replaceChildren();
  $("names-accounts").hidden = true;
};
$("names-cancel").onclick = () => namesDialog.close();
$("names-save").onclick = async () => {
  if (savingNames || !namesBatch || namesBatch !== leadBatch || $("names-save").disabled) return;
  const selects = Array.from($("names-rows").querySelectorAll("select"));
  const hosts = Object.fromEntries(selects.map(s=>[s.dataset.host,s.value]));
  savingNames = $("names-cancel").disabled = $("names-save").disabled = true;
  for (const s of selects) s.disabled = true;
  try {
    await reviewsApi("leads/names/save",{batch:namesBatch,hosts,confirmed:true});
    namesDialog.close();
    syncBoundLeads();
  } catch (error) {
    $("names-status").textContent = error.message;
    for (const s of selects) s.disabled = s.options.length === 1;
    $("names-save").disabled = false;
  } finally {
    savingNames = $("names-cancel").disabled = false;
  }
};
$("lead-open").onclick = () => {
  $(leadBinding.notes ? "lead-notes" : "lead-counts").checked = true;
  $("lead-scope").open = false;
  leadControls();
  $("lead-dialog").showModal();
};
$("lead-dismiss").onclick = () => $("lead-dialog").close();
$("lead-url").oninput = leadControls;
$("lead-use").onclick = () => {
  leadOptOut = usingLeads();
  setLeadUse(!leadOptOut);
  privacy.checked = false;
  queueCheck();
  controls();
};
$("lead-disconnect").onclick = async () => {
  if (leadRequest || !confirm("解除飞书线索表绑定？将清除本机授权和本次汇总。已保存的报告和直播登记不受影响。")) return;
  $("lead-dialog").close();
  const req = startReading();
  try {
    leadBinding = await reviewsApi("leads/disconnect",{confirmed:true});
    leadOptOut = false;
    finishLeads("已解除绑定。下次关联时需要重新授权。");
    await loadLibrary();
  } catch (e) {
    await readFailed(req,e);
  }
};
$("lead-once").onclick = () => authorizeLeads(false);
$("lead-begin").onclick = () => authorizeLeads(true);
async function authorizeLeads(remember) {
  if (leadRequest || $("lead-begin").disabled || !$("lead-dialog").open) return;
  const notes = $("lead-notes").checked;
  $("lead-dialog").close();
  if (leadBinding.state === "ready") return syncBoundLeads({confirmed:true,notes});
  const req = startReading();
  $("company-panel").open = true;
  $("lead-progress").textContent = "正在打开飞书授权页…";
  const popup = window.open("about:blank","_blank");
  if (popup) popup.opener = null;
  try {
    const data = await reviewsApi("leads/begin",{confirmed:true,confirm_host:true,discover_cards:true,
      notes,remember,url:leadSite?"":$("lead-url").value.trim()});
    req.ticket = data.ticket;
    $("lead-link").href = data.url;
    $("lead-progress").textContent = "请在飞书确认授权，完成后回到这里查看结果。";
    leadControls();
    req.timer = setTimeout(()=>pollLeads(req),5100);
    if (popup && !popup.closed) popup.location.replace(data.url);
  } catch (e) {
    if (popup) popup.close();
    if (req === leadRequest) await readFailed(req,e);
  }
}
$("lead-cancel").onclick = async () => {
  const ticket = leadRequest?.ticket;
  finishLeads("已取消同步，可以关闭飞书授权页了。");
  if (ticket) await reviewsApi("leads/cancel",{ticket}).catch(()=>{});
};

function leadInputs() {
  if (leadBatch && usingLeads()) return {lead_batch:leadBatch,use_leads:true};
  return {leads:$("review-leads").value, valid_leads:$("review-valid").value};
}

function offset() {
  if (sourceType.value === "notes") return "";
  return $("review-zero").value === "offset" ? $("review-offset").value.trim() :
    $("review-zero").value === "start" ? "00:00:00" : "";
}

function setArchive(value) {
  if (archiveView === value) return;
  archiveView = value;
  if (card && document.querySelector('[data-view="bands"][aria-pressed="true"]')) showView("bands");
}

function showTrial(trial) {
  if (previousTrial?.ref !== trial?.ref) $("trial-status").value = "unknown";
  previousTrial = trial;
  $("trial-check").hidden = !trial;
  if (trial) {
    $("trial-action").textContent = trial.when + " · " + trial.action;
    $("trial-goal").textContent = trial.metric + "　基线 " + trial.base + " → 目标 " + trial.target;
  }
}

let checking = 0, timer;
function queueCheck() {
  const number = ++checking;
  clearTimeout(timer);
  const timed = sourceType.value === "transcript" && /(?:^|\n)[^\n]{0,18}\d{1,2}:[0-5]\d/.test(sourceText.value);
  $("timing-fields").hidden = !timed;
  $("edited-field").hidden = sourceType.value !== "transcript" || !sourceText.value.trim();
  if (!sourceText.value.trim()) $("review-edited").checked = false;
  if (!timed) $("review-zero").value = "";
  $("offset-field").hidden = $("review-zero").value !== "offset";
  $("review-offset").required = !$("offset-field").hidden;
  $("review-coverage").textContent = sourceText.value.length > 1000000 ? "材料超过 100 万字，请核对。" : "";
  $("review-coverage").classList.remove("limited");
  $("review-count").textContent = sourceText.value.length ? sourceText.value.length.toLocaleString("zh-CN")+" 字" : "";
  $("review-kb").href = "/knowledge?date=" + encodeURIComponent(date.value);
  $("review-metrics").hidden = true;
  if (!date.value || sourceText.value.length > 1000000) return;
  timer = setTimeout(async () => {
    try {
      const payload = {date:date.value, host:host.value.trim() || "待定", source_type: sourceType.value, text:sourceText.value, offset:offset(), ...leadInputs()};
      payload.edited = $("review-edited").checked;
      if (activeId && !dirty() && !markdown.value.includes("## 分时对照") && payload.use_leads) payload.archive = activeId;
      if (selectedSession?.actual_key) payload.actual_key = selectedSession.actual_key;
      else if (selectedSession) payload.session_id = selectedSession.id;
      if (leadBatch && selectedSession) payload.lead_batch = leadBatch;
      if (usedExports.size) payload.export_ids = [...usedExports];
      const info = await reviewsApi("check",payload);
      if (number !== checking) return;
      showExportSummary(info.export_data);
      previewMetrics(info.session.metrics);
      showTrial(info.trial);
      setArchive(payload.archive && payload.archive===activeId && !dirty() ? info.archive || "" : "");
      if (leadBatch) {
        if (autoPickPending) {
          autoPickPending = false;
          const manual = $("review-leads").value || $("review-valid").value;
          if (info.lead_matched && !manual && !leadOptOut) {
            setLeadUse(true);
            privacy.checked = false;
          }
          controls();
          if (usingLeads()) return queueCheck();
        }
        $("lead-use-box").hidden = !info.lead_matched;
        $("lead-preview").hidden = false;
        $("lead-preview").textContent = info.lead_preview || "请先选择能关联到飞书实播的场次。";
        const counts = info.lead_counts;
        $("lead-badge").className = counts && usingLeads() ? "matched" : "";
        $("lead-badge").textContent = counts ?
          (usingLeads() ? "" : "未选用 · ")+"来电 "+counts.gross+" · 有效 "+counts.yes+" · 待判定 "+counts.pending :
          selectedSession ? "未匹配来电，待核对" : "已同步，请选择场次";
        if (info.lead_pending_names) {
          $("lead-badge").className = "needs-check";
          const hint = info.lead_pending_names+" 条来电待核对主播，暂未计入";
          $("lead-badge").textContent = (counts ? $("lead-badge").textContent+" · 另有 " : "")+hint;
          $("lead-preview").textContent += "\n同账号、同一直播时段有 "+hint+"。";
        }
      }
      $("review-history").replaceChildren(...(selectedSession ? info.history.split(/\n+/) : ["选择已登记场次后，查看可比数据。"]).map(t=>node("p",t)));
      for (const [id,key] of [["review-leads","毛线索"],["review-valid","有效线索"]]) {
        const registered = info.session.metrics?.[key] !== undefined && !info.supplied.includes(key);
        $(id).readOnly = registered && !$(id).value;
        $(id).placeholder = registered ? "已登记 "+info.session.metrics[key] : "未登记";
      }
      const metrics = Object.entries(info.session.metrics || {}).map(([k,v])=>(info.export_data?.added?.[k] !== undefined?"报表 · ":info.supplied.includes(k)?"补充":payload.use_leads&&["毛线索","有效线索"].includes(k)?"公司汇总 · ":"")+k+" "+v+(k==="人均观看时长"?" 秒":""));
      $("review-metrics").hidden = !metrics.length;
      $("review-metrics").textContent = [info.session.duration, ...metrics].filter(Boolean).join(" · ");
      $("review-coverage").textContent = sourceType.value === "transcript" ? info.coverage : "";
      $("review-coverage").classList.toggle("limited", !info.continuous);
      if (info.parts>1) $("review-count").textContent += " · 分 "+info.parts+" 段";
      $("review-policies").replaceChildren(...info.knowledge.map(x=>{
        const details = node("details","");
        details.append(node("summary",x.category + " · "+x.title+"　v"+x.version),
          node("p", (x.start||"初始参考") + (x.end ? " 至 "+x.end : "")+"　"+x.body),
          ...x.offers.map(o=>node("strong",o.label+" "+o.amount+" 元　")));
        return details;
      }));
      if (!info.knowledge.length) $("review-policies").textContent = "当日无生效资料。";
    } catch (error) {
      if (number !== checking) return;
      autoPickPending = false;
      controls();
      if (leadBatch && /实播已变化|汇总已失效|没有可选用|重新授权|请先关联飞书/.test(error.message)) {
        if (recentLeads?.batch===leadBatch) recentLeads=null;
        leadBatch=leadUpdated="";
        renderCardCounts();
        unselectLeads();
        finishLeads(error.message,true);
        privacy.checked=false;
        controls();
        queueCheck();
      } else {
        if (leadBatch && $("lead-preview").hidden) $("lead-badge").textContent = "已同步，请先核对材料";
        $("review-coverage").textContent = error.message;
        $("review-coverage").classList.add("limited");
      }
    }
  },240);
}

$("history-refresh").onclick = async () => {
  const ok = await run("refresh",async()=>{
    $("history-sync").textContent = "正在只读刷新…";
    try { await reviewsApi("refresh",{}); }
    catch (e) { $("history-sync").textContent="已保留原数据"; throw e; }
  });
  if (ok) await loadLibrary(null,true);
};

let viewText = "";
function callChart(data) {
  const chart = node("div","","call-chart");
  const bars = node("div","","call-bars");
  const label = node("div","","call-legend");
  const selected = node("div","","call-picked");
  selected.setAttribute("aria-live","polite");
  label.append(node("span","每 15 分钟进电"),node("span","其中已判有效"),node("small","点柱子看详情"));
  const peak = Math.max(...data.map(row=>Number(row[2])));
  const buttons = [];
  function choose(i) {
    const [time,trend,gross,yes,pending,script] = data[i];
    buttons.forEach((b,j)=>b.setAttribute("aria-pressed",String(i===j)));
    selected.replaceChildren(node("strong",time),node("span","进电 "+gross+" · 有效 "+yes+" · 待判 "+pending),
      node("p",(trend==="—" ? "曲线未核实" : trend) + "　/　" + script));
  }
  for (const [i,row] of data.entries()) {
    const button = node("button","");
    button.type = "button";
    button.title = row[0]+"　进电 "+row[2]+" 条，其中有效 "+row[3]+" 条";
    button.setAttribute("aria-label",button.title);
    const all = node("span","");
    const yes = node("i","");
    all.style.height = Math.max(4,Number(row[2])*96/peak)+"%";
    yes.style.height = (Number(row[2]) ? Number(row[3])*100/Number(row[2]) : 0)+"%";
    all.append(yes);
    button.append(all);
    button.onclick = () => choose(i);
    buttons.push(button);
    bars.append(button);
  }
  const axis = node("div","","call-axis");
  axis.append(node("span",data[0][0].split("–")[0]),node("span",data[data.length-1][0].split("–").pop()));
  chart.append(label,bars,axis,selected);
  choose(data.findIndex(row=>Number(row[2])===peak));
  return chart;
}

function timeTable(rows) {
  const wrap = node("div","","band-wrap");
  const table = node("table","","band-table");
  table.setAttribute("aria-label","流量、评论、来电和原稿分时对照");
  const head = table.createTHead().insertRow();
  const body = table.createTBody();
  const labels = rows[0];
  for (const label of labels) {
    const cell = node("th",label);
    cell.scope = "col";
    head.append(cell);
  }
  for (const values of rows.slice(1)) {
    const tr = body.insertRow();
    const total = Number(values[2]);
    if (total>0) tr.className = "band-active";
    for (const [index,value] of values.entries()) {
      const td = tr.insertCell();
      td.dataset.label = labels[index];
      if (index===5 && /^(缺原文|无法对齐|无原稿定位)/.test(value)) td.className = "band-missing";
      if (index===1 || index===5) {
        for (const part of value.split(/、| · /)) td.append(node("span",part));
      } else {
        td.textContent = value;
      }
      if (index===2 && total>0) td.className = "band-count";
    }
  }
  wrap.append(table);
  return wrap;
}

function reportLines(text) {
  const lines = [], source = text.split("\n");
  for (let i=0; i<source.length; i++) {
    const line = source[i];
    if (!line.trim()) continue;
    if (line.startsWith("| 直播时段 |") && source[i+1]?.startsWith("|---|")) {
      const row = s=>s.split("|").slice(1,-1).map(v=>v.trim());
      const rows = [row(line)];
      i++;
      while (source[i+1]?.startsWith("| ") && row(source[i+1]).length===6) rows.push(row(source[++i]));
      const data = rows.slice(1);
      if (data.length<=96 && data.some(r=>Number(r[2])>0) &&
          data.every(r=>r.slice(2,5).every(v=>/^\d{1,8}$/.test(v)) && Number(r[3])+Number(r[4])<=Number(r[2]))) {
        lines.push(callChart(data));
      }
      lines.push(timeTable(rows));
    } else if (line.startsWith("## ")) lines.push(node("h3",line.slice(3)));
    else if (line.startsWith("### ")) lines.push(node("h4",line.slice(4)));
    else if (line.startsWith("> ")) lines.push(node("blockquote",line.slice(2)));
    else if (/^(已标记删减稿|仅评价有原文|旧稿只覆盖|没有可定位|计时有倒退|请确认字幕|时间戳超出)/.test(line)) lines.push(node("p",line,"scope-warning"));
    else if (/^(数据变化|运营判断|另一种解释|下次这样说|只改一件事|主指标|下场目标|本场基线|数据取自|重点视频|截图依据|值得复用的切入点|进房后怎么接|下一条怎么拍|拍完看什么)　/.test(line)) {
      const [label,...parts] = line.split("　");
      const entry = node("p","","report-field");
      if (label==="下次这样说") entry.classList.add("moment-action");
      if (label==="另一种解释") entry.classList.add("moment-other");
      entry.append(node("strong",label),node("span",parts.join("　")));
      lines.push(entry);
    } else lines.push(node("p",line));
  }
  return lines;
}

function reportFold(title, body) {
  const extra = node("details","","review-more report-refs");
  extra.append(node("summary",title),...reportLines(body));
  return extra;
}

function momentRows(text, view, selected) {
  const [intro,...entries] = text.split(/(?=^### )/m);
  if (!entries.length) return reportLines(text);
  const index = view==="brief";
  const list = node("div","",index ? "moment-links" : "moment-list");
  for (const [i,entry] of entries.entries()) {
    const [heading,...body] = entry.split("\n");
    const title = heading.slice(4).trim();
    const label = node(index ? "button" : "summary","","moment-label");
    const parts = title.split(/\s*·\s*/);
    if (parts.length>1 && /^\D*\d{1,2}:\d{2}/.test(parts[0])) {
      label.append(node("span",parts.shift(),"moment-time"));
    }
    label.append(node("strong",parts.join(" · ")));
    if (index) {
      label.type = "button";
      label.setAttribute("aria-label","在分时对照查看 " + title);
      label.onclick = () => showView("bands",i);
      list.append(label);
    } else {
      const detail = node("details","","moment");
      detail.open = view==="bands" && i===selected;
      detail.append(label,...reportLines(body.join("\n")));
      list.append(detail);
    }
  }
  return [...reportLines(intro),list];
}

// 只调整阅读顺序。保留同一段多行示范，复制与编辑仍使用原始 Markdown。
function coachLines(text) {
  const spoken = [], rest = [];
  const chunks = text.split(/(?=^(?:(?:这场先改|一轮怎么播|当时数据|你当时|换我来播|我会这样说|接下来|独播动作|下播后看|场控提醒|复播检查)　|> ))/m);
  for (const chunk of chunks) {
    const field = /^([^　\n]{2,6})　(.+)$/s.exec(chunk.trimEnd());
    if (!field || chunk.startsWith("> ")) {
      rest.push(...reportLines(chunk));
      continue;
    }
    const [,label,value] = field;
    const line = node("p","","coach-line");
    line.dataset.label = label;
    line.append(node("strong",label),node("span",value));
    (label==="我会这样说" ? spoken : rest).push(line);
  }
  return [...spoken,...rest];
}

function teachingLines(text) {
  const result = [];
  for (const raw of text.split("\n")) {
    const value = raw.trim();
    if (!value) continue;
    const field = /^(数据变化|值得保留|哪里没接上|换我来播|接回主线)\s*[:：　]\s*(.+)$/.exec(value);
    if (value.startsWith("> ")) {
      result.push(node("blockquote",value.slice(2),"teaching-quote"));
    } else if (field) {
      const line = node("p","","coach-line teaching-line");
      line.dataset.label = field[1];
      line.append(node("strong",field[1]),node("span",field[2]));
      result.push(line);
    } else result.push(...reportLines(value));
  }
  return result;
}

function coachCard(text, teaching=false) {
  // 带练按原文、点评、示范的顺序读，主播改进卡仍优先显示示范。
  const render = teaching ? teachingLines : coachLines;
  const [intro,...entries] = text.split(/(?=^### )/m);
  const [heading,...body] = intro.split("\n").filter(s=>s.trim());
  const title = node("h3",heading.slice(3),"coach-title");
  if (/·\s*\d{4}-\d{2}-\d{2}\s*$/.test(body[0])) title.append(node("small",body.shift()));
  const menu = node("nav","","coach-jumps");
  menu.setAttribute("aria-label","跳到主播练习片段");
  const sections = [];
  function jump(label, target, name) {
    const button = node("button",label);
    button.type = "button";
    button.title = name;
    button.setAttribute("aria-label","跳到"+name);
    target.tabIndex = -1;
    button.onclick = () => {
      const page = $("report-view");
      if (target===title) page.scrollTop = 0;
      else page.scrollTop += target.getBoundingClientRect().top - page.getBoundingClientRect().top - menu.offsetHeight - 6;
      target.focus({preventScroll:true});
    };
    menu.append(button);
  }
  jump("开头",title,teaching ? "带练开头" : "改进卡开头");
  for (const entry of entries) {
    const [head,...lines] = entry.split("\n");
    const name = head.slice(4).trim();
    const parts = /^((?:次日)?\d{1,2}:\d{2}(?::\d{2})?)\s*·\s*(.*)$/.exec(name);
    const section = node("section","","coach-step");
    const label = node("h4",parts ? "" : name);
    if (parts) {
      label.append(node("span",parts[1],"moment-time"),parts[2]);
      jump(parts[1],label,name);
    } else if (name==="下一场怎么练") jump("练习",label,name);
    section.append(label,...render(lines.join("\n")));
    sections.push(section);
  }
  const result = [title,...render(body.join("\n"))];
  if (menu.childElementCount>1) result.push(menu);
  return [...result,...sections];
}

function cardMarkdown(text, title) {
  // 只截取当前编辑稿的指定章节，遇到下一个一级、二级标题即止。
  const section = text.split(/(?=^#{1,2}[ \t]+)/m).find(block=>{
    const [heading,...body] = block.split("\n");
    return heading.trimEnd()==="## "+title && body.some(s=>s.trim() && !s.startsWith("### "));
  });
  return section?.trimEnd() || "";
}

coachImage.onclick = async () => {
  if (!card || showingData || busy || coachImagePending || coachImage.hidden) return;
  const current = card;
  const title = coachImage.dataset.section;
  const payload = {date:current.date,host:current.host,markdown:cardMarkdown(markdown.value,title)};
  if (!payload.markdown) return;
  coachImagePending = coachImage.disabled = true;
  coachImage.setAttribute("aria-busy","true");
  $("coach-image-label").textContent = "生成中…";
  $("review-status").textContent = "";
  let message;
  try {
    const png = await reviewsApi("coach-image",payload,{image:true});
    const link = document.createElement("a");
    const stem = (payload.date+"-"+payload.host).replace(/[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]+|\.{2,}/g,"_");
    link.download = stem+"-"+title+".png";
    const url = URL.createObjectURL(png);
    try {
      link.href = url;
      document.body.append(link);
      link.click();
      message = "已发起下载，请在浏览器下载列表查看。";
    } finally {
      link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
    }
  } catch (error) {
    message = "图片未下载。"+(error.message || "请重试。");
  } finally {
    coachImagePending = false;
    coachImage.disabled = Boolean(busy);
    coachImage.removeAttribute("aria-busy");
    $("coach-image-label").textContent = "保存图片";
    if (card===current && !busy) $("review-status").textContent = message;
  }
};

function showView(view, selected=null) {
  const text = markdown.value;
  const teaching = cardMarkdown(text,"原话带练");
  $("teaching-tab").hidden = !teaching;
  if (view==="teaching" && !teaching) view = "brief";
  const page = $("report-view");
  const edit = view === "edit";
  $("review-edit").textContent = edit ? "返回速览" : "编辑";
  $("review-edit").setAttribute("aria-pressed",String(edit));
  $("review-copy").textContent = view==="full" || edit ? "复制全文" : "复制";
  const coach = view==="coach" ? cardMarkdown(text,"主播改进卡") : "";
  coachImage.hidden = !coach && view!=="teaching";
  coachImage.dataset.section = view==="teaching" ? "原话带练" : "主播改进卡";
  coachImage.title = "下载"+coachImage.dataset.section+" PNG 图片";
  for (const b of $("report-tabs").children) b.setAttribute("aria-pressed",String(view === b.dataset.view));
  $("review-raw").hidden = !edit;
  page.hidden = edit;
  if (edit) return;
  const blocks = text.split(/(?=^## )/m);
  const pick = pattern => blocks.filter(x=>pattern.test(x)).map(x=>x.trimEnd()+"\n\n").join("");
  const moments = pick(/^## 关键时刻/);
  const index = /^### /m.test(moments) ? moments.split("\n").filter(line=>/^###? /.test(line)).join("\n")+"\n\n" : moments;
  const quality = pick(/^## 来电质量/);
  const modern = Boolean(moments || quality);
  const brief = pick(/^## 本场概况/) + (modern ?
    index + (quality || pick(/^## 客户质量与地域价值/)) + pick(/^## 下一场怎么改/) :
    pick(/^## (下场实验|下一场怎么改)/) + pick(/^## (上场实验结果|重点回看|客户质量与地域价值|上次行动回看)/));
  const basis = /^## (登记场次|飞书实播|登记数据|视频号报表|观众画像|人工补充|公司线索汇总|运营对比|资料与依据)/;
  const references = (quality ? pick(/^## 客户质量与地域价值/) : "") + pick(basis);
  const plan = pick(/^## (下场实验|上场实验结果)/);
  const callContext = /^## 来电前讲了什么/;
  const timeline = pick(/^## (重点回看|分时对照)/);
  const acquisition = text.split(/(?=^##)/m).find(x=>/^### 02\s+流量获取/.test(x));
  const legacy = /^时间戳 .*尾段可能未覆盖.*$/m.exec(text);
  const notice = legacy && !modern && !/^## 下场实验$/m.test(text) ? "旧稿只覆盖部分时段，请勿用片段评价全场。\n" + legacy[0] + "\n\n" : "";
  const views = {
    brief: notice + (brief || blocks.filter(x=>!callContext.test(x)).join("") || "来电前的口播请看分时对照。"),
    coach: notice + (coach || "这份复盘没有单独的主播改进卡，请查看全文。"),
    teaching,
    video: pick(/^## 短视频专项/) || (acquisition ? "## 旧卡的流量获取分析\n\n" + acquisition : "旧卡没有短视频专项。可在补充材料中附上本场引流短视频截图后重新生成。"),
    bands: moments + pick(callContext) + (timeline || archiveView) || notice + "这份报告还没有分时数据。可核对同一场次的飞书线索，或附上带时间刻度的曲线和原稿后重新生成。"
  };
  // 原稿始终完整保留。只在阅读时压缩索引、折叠附录。
  viewText = views[view] || text;
  const lines = [], appendices = [];
  for (const block of viewText.split(/(?=^## )/m)) {
    if (/^## 关键时刻/.test(block)) {
      lines.push(...momentRows(block,view,selected ?? 0));
    } else if (/^## 原话带练[ \t]*\n/.test(block)) {
      if (view==="full") {
        const fold = node("details","","review-more report-refs");
        fold.append(node("summary","原话带练"),...teachingLines(block.slice(block.indexOf("\n")+1)));
        appendices.push(fold);
      } else lines.push(...coachCard(block,true));
    } else if (view==="coach" && /^## 主播改进卡/.test(block) && /^(这场先改|一轮怎么播|我会这样说|独播动作|下播后看)　/m.test(block)) {
      lines.push(...coachCard(block));
    } else if (view==="full" && (basis.test(block) || (quality && /^## 客户质量与地域价值/.test(block)) ||
        (modern && /^## (下场实验|上场实验结果)/.test(block)))) {
      continue;
    } else if (view==="full" && (callContext.test(block) || /^## (分时对照|重点回看|短视频专项|逐项复盘|逐句核对|分段记录|主播改进卡|上次行动回看)/.test(block))) {
      const [title,...body] = block.split("\n");
      if (body.join("\n").trim()) appendices.push(reportFold(title.slice(3),body.join("\n")));
    } else {
      lines.push(...reportLines(block));
    }
  }
  if (modern && plan) {
    if (view==="full") lines.push(...reportLines(plan));
    if (view==="brief") appendices.push(reportFold("查看实验和验证指标",plan));
  }
  if ((view==="full" || (view==="brief" && brief)) && references) {
    appendices.push(reportFold("查看数据依据与历史对比",references));
  }
  page.replaceChildren(...lines,...appendices);
  page.scrollTop = 0;
  if (selected!==null) {
    const row = page.querySelector(".moment[open] summary");
    if (row) {
      page.scrollTop = row.getBoundingClientRect().top - page.getBoundingClientRect().top;
      row.focus({preventScroll:true});
    }
  }
}

for (const b of $("report-tabs").children) b.onclick = () => showView(b.dataset.view);
$("review-edit").onclick = () => showView($("review-raw").hidden ? "edit" : "brief");
$("review-copy").onclick = async () => {
  try {
    const full = !$("review-raw").hidden || document.querySelector('#report-tabs [data-view="full"][aria-pressed=true]');
    await navigator.clipboard.writeText(full ? markdown.value : viewText.trim());
    $("review-status").textContent = "已复制当前内容。";
  } catch {
    showView("edit");
    markdown.select();
    $("review-status").textContent = "请按 Ctrl+C 复制正文。";
  }
};

function focusReport() {
  const el = $("review-raw").hidden ? $("report-view") : markdown;
  el.focus({preventScroll:true});
  $("review-editor-title").scrollIntoView({block:"nearest"});
}

async function waitJob(job) {
  $("review-running").hidden = false;
  resultPane();
  $("job-message").textContent = "准备复盘…";
  $("job-progress").value = 0;
  let failures = 0;
  try {
    for (;;) {
      let info;
      try { info = await reviewsApi("progress",{job}); failures = 0; }
      catch (e) {
        if (++failures>3 || e.message.includes("找不到")) {
          if (e.message.includes("找不到")) sessionStorage.removeItem("livestream.review-job");
          throw e;
        }
        await new Promise(resolve=>setTimeout(resolve,1600));
        continue;
      }
      $("job-progress").max = info.total;
      $("job-progress").value = info.completed;
      $("job-message").textContent = info.message;
      if (info.status === "running") {
        await new Promise(resolve=>setTimeout(resolve,1200));
        continue;
      }
      sessionStorage.removeItem("livestream.review-job");
      if (info.status !== "done") throw new Error(info.error+" 重新生成时将复用已完成的分段。");
      setEditor(info.card);
      $("review-status").textContent = "复盘草稿已生成，核对后可保存。";
      return;
    }
  } finally {
    $("review-running").hidden = true;
    resultPane();
  }
}

async function init() {
  const initial = prefill();
  await loadLibrary(initial);
  const job = sessionStorage.getItem("livestream.review-job");
  if (!initial && job) await run("generate", () => waitJob(job));
  const params = new URLSearchParams(location.search);
  if (!initial && !job && params.get("view")==="latest" && selectedSession && !hasMaterials()) {
    const key = selectedSession.actual_key || selectedSession.linked_key;
    if (!key || params.get("actual")!==key) return;
    const saved = items.find(item=>belongsToSelection(item) && item.date===selectedSession.date && item.host===selectedSession.host);
    if (saved) openReview(saved.id,true);
  }
}
init();
