"use strict";

const $ = id => document.getElementById(id);
const show = (id, visible) => { $(id).hidden = !visible; };
const set = (id, text) => { $(id).textContent = text; };
const node = (tag, text, css) => {
  const element = document.createElement(tag);
  element.textContent = text;
  if (css) element.className = css;
  return element;
};
function notice(id, text = "", kind = "") {
  $(id).className = `notice ${kind}`;
  set(id, text);
  show(id, !!text);
}
let toastTimer;
function toast(text) {
  clearTimeout(toastTimer);
  set("toast", text);
  show("toast", true);
  toastTimer = setTimeout(() => show("toast", false), 3200);
}

async function api(action, body) {
  const raw = body instanceof Blob;
  const headers = { "X-Workbench": "local" };
  const options = { headers };
  if (body !== undefined) {
    options.method = "POST";
    options.body = raw ? body : JSON.stringify(body);
    if (raw) headers["X-Privacy"] = "checked";
    else headers["Content-Type"] = "application/json";
  }
  let response;
  try {
    response = await fetch(`/api/${action}`, options);
  } catch {
    throw new Error("未连接到本机工作台。请重新启动后查看草稿或回执，不要重复提交。");
  }
  if (response.ok && action.startsWith("image/")) return response.blob();
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "操作未完成，请先刷新状态。");
  return data;
}

let info, current, ticket, mode = "empty", busy = false, tab = "drafts";
let saveTimer, epoch = 0, saves = Promise.resolve();
let unmatched = [], skipped = [];
let accountFromOCR = false;
let accountHistoryRequest;
const accountHistory = new Map();
const inputs = new Map();
const mainKeys = ["date", "account", "host", "start", "duration", "end", "views", "peak", "watch", "control", "note"];
const coreMetrics = new Set(["views", "peak", "watch"]);
const labels = { start: "开播时间", end: "下播时间（自动）", views: "场观（观众人数）", watch: "人均观看时长（秒）" };
const placeholders = {
  account: "直播账号名称", host: "选择或输入", date: "年-月-日", start: "时:分 或 时:分:秒", end: "自动计算",
  duration: "时:分:秒 或 小时数", note: "选填，填【不计工时】可排除本场", control: "选填",
};
const canvas = $("canvas");
const ctx = canvas.getContext("2d");
let picture, file, masks = [], pointer;

function buildFields() {
  for (const name of info.platforms) $("field-platform").add(new Option(name, name));
  $("field-platform").addEventListener("input", changed);
  inputs.set("platform", $("field-platform"));
  const definitions = new Map(info.fields.map(f => [f.key, f]));
  const others = info.fields.filter(f => f.key !== "platform" && !mainKeys.includes(f.key)).map(f => f.key);
  for (const key of [...mainKeys, ...others]) {
    const field = definitions.get(key);
    const label = node("label", "", `field field-${key}`);
    const caption = node("span", labels[key] || field.label);
    if (field.required) caption.append(node("em", "*"));
    const input = document.createElement("input");
    input.id = `field-${key}`;
    input.type = "text";
    input.placeholder = placeholders[key] || "—";
    input.required = field.required;
    input.autocomplete = "off";
    input.maxLength = key === "note" ? 160 : 64;
    if (key === "host") input.setAttribute("list", "host-list");
    if (key === "account") input.setAttribute("list", "account-list");
    if (field.kind === "count") input.inputMode = "numeric";
    if (field.kind === "duration") input.title = "填写平台显示的实播时长，例如 01:15:00 或 1.25 小时。";
    if (key === "end") {
      input.readOnly = true;
      input.title = "根据开播时间和实际直播时长自动计算。";
    }
    input.addEventListener("input", changed);
    label.append(caption, input);
    const group = coreMetrics.has(key) ? "core-metrics" : mainKeys.includes(key) ? "main-fields" : "extra-fields";
    $(group).append(label);
    inputs.set(key, input);
  }
}

function clockSeconds(value) {
  const match = /^(\d{1,2}):([0-5]\d)(?::([0-5]\d))?$/.exec(value);
  return match ? Number(match[1]) * 3600 + Number(match[2]) * 60 + Number(match[3] || 0) : null;
}
function durationSeconds(value) {
  const clock = clockSeconds(value);
  if (clock !== null) return clock;
  const decimal = /^(\d{1,2})(?:\.(\d{1,6}))?(?:小时|h)?$/.exec(value);
  if (decimal) {
    const fraction = decimal[2] || "";
    const seconds = Number(decimal[1]) * 3600 + Number(fraction) * 3600 / (10 ** fraction.length);
    const wholeSeconds = Math.floor(seconds);
    // 与服务端一致，半秒舍入到最接近的偶数秒。
    return seconds - wholeSeconds === 0.5 ? wholeSeconds + wholeSeconds % 2 : Math.round(seconds);
  }
  const parts = /^(?:(\d{1,2})小?时)?(?:(\d{1,3})分(?:钟)?)?(?:(\d{1,5})秒)?$/.exec(value);
  return parts && value ? Number(parts[1] || 0) * 3600 + Number(parts[2] || 0) * 60 + Number(parts[3] || 0) : null;
}
function updateEnd() {
  const start = clockSeconds(inputs.get("start").value.trim().normalize("NFKC"));
  const duration = durationSeconds(inputs.get("duration").value.trim().normalize("NFKC"));
  const end = inputs.get("end");
  if (start === null || start >= 86400 || duration === null || duration <= 0 || duration > 86400) {
    end.value = "";
    return;
  }
  const seconds = (start + duration) % 86400;
  end.value = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(part => String(part).padStart(2, "0")).join(":");
}
function renderAccountChoices() {
  const platform = inputs.get("platform").value;
  const choices = mode === "draft" ? [...(accountHistory.get(platform) || [])] : [];
  $("account-list").replaceChildren(...choices.map(account => new Option(account, account)));
  const manual = ["抖音", "快手"].includes(platform);
  inputs.get("account").placeholder = choices.length ? "选择或填写账号" : manual ? "手动填写账号" : placeholders.account;
}

function loadAccountHistory() {
  if (!info.binding || accountHistoryRequest) return;
  // The dashboard reads the cached review rows; this does not refresh Feishu.
  const request = api("dashboard/open", {});
  accountHistoryRequest = request;
  request.then(({ rows }) => {
    if (accountHistoryRequest !== request) return;
    for (const { platform, account } of rows) {
      if (!platform || !account) continue;
      if (!accountHistory.has(platform)) accountHistory.set(platform, new Set());
      const choices = accountHistory.get(platform);
      if (choices.size < 12) choices.add(account);
    }
    renderAccountChoices();
  }).catch(() => {});
}

function updateAccountPlatform() {
  const platform = inputs.get("platform").value;
  const account = inputs.get("account");
  if (["抖音", "快手"].includes(platform) && accountFromOCR) {
    account.value = "";
    account.classList.add("flagged");
    accountFromOCR = false;
  }
  renderAccountChoices();
  if (mode === "draft" && platform && !account.value.trim()) loadAccountHistory();
}
function fill(values = {}) {
  $("field-platform").options[0].text = mode === "draft" ? "请选择平台" : "识别平台";
  for (const [key, input] of inputs) {
    if (key === "date") input.type = ["draft", "pending", "demo"].includes(mode) ? "date" : "text";
    input.value = values[key] ?? "";
    input.classList.toggle("flagged", mode === "draft" && !input.readOnly &&
      ((input.required && !input.value) || current?.uncertain?.includes(key)));
    if (key !== "platform" && !mainKeys.includes(key)) {
      const detected = input.value || input.classList.contains("flagged");
      $(detected ? "detected-fields" : "extra-fields").append(input.parentElement);
    }
  }
  updateAccountPlatform();
  if (mode !== "pending") updateEnd();
  show("detected-fields", $("detected-fields").childElementCount > 0);
  $("more").open = false;
  updateExtras();
}
function updateExtras() {
  const flagged = [...inputs.values()].filter(field => field.classList.contains("flagged"));
  show("review-attention", mode === "draft" && !!flagged.length);
  if (flagged.length) {
    const first = flagged[0];
    const label = first === $("field-platform") ? "直播平台" : first.parentElement.firstElementChild.textContent.replace("*", "");
    set("review-attention-label", `${flagged.length} 项待核对，先看「${label}」`);
  }
  const count = [...$("extra-fields").querySelectorAll("input")].filter(input => input.value).length;
  set("more-count", count ? `${count} 项手动补充` : "补充其他互动、观看、预约、毛线索");
  const values = readValues();
  const tips = [];
  if (values.commenters) tips.push("评论人数不等于评论次数");
  if (values.net_followers) tips.push("净增关注不等于新增关注");
  if (values.reach || values.impressions || values.view_events) tips.push("曝光、观看人次不计入场观人数");
  if (["views", "reach", "impressions"].some(key => /万(?:人|次)?$/.test(values[key]))) {
    tips.push("带「万」的是大屏显示的约数，确认后换算成整数");
  }
  const binding = info.binding;
  const mapped = { ...binding?.columns, ...binding?.scoped?.[values.platform] };
  const metrics = info.fields.filter(f => ["count", "delta"].includes(f.kind) && values[f.key]);
  if (binding && mode === "draft") {
    const special = metrics.filter(f => mapped[f.key] && mapped[f.key] !== f.label)
      .map(f => `${f.label} → ${mapped[f.key]}`);
    if (special.length) tips.push(special.join("，"));
    const missing = metrics.filter(f => !mapped[f.key]).map(f => f.label);
    if (missing.length) tips.push(`无同口径列：${missing.join("、")}`);
    if (binding.platform_mode === "note" && values.platform) tips.push(`原表备注将加前缀【${values.platform}】`);
    if (binding.platform_mode === "local") tips.push("平台只记在本机，不写入飞书");
  }
  notice("metric-info", tips.length ? tips.join("；") + "。" : "");
}
$("review-attention").onclick = () => {
  const target = [...inputs.values()].find(field => field.classList.contains("flagged"));
  if (!target) return;
  if ($("more").contains(target)) $("more").open = true;
  target.focus();
};
function readValues() {
  return Object.fromEntries([...inputs].map(([key, input]) => [key, input.value.trim()]));
}

async function refresh() {
  const previousBinding = info?.binding?.key;
  info = await api("status");
  $("host-list").replaceChildren(...(info.hosts || []).map(name => new Option(name, name)));
  if (!inputs.size) buildFields();
  if (info.binding?.key !== previousBinding) {
    accountHistory.clear();
    accountHistoryRequest = null;
    updateAccountPlatform();
  }
  const [, month, day] = info.today.split("-").map(Number);
  const weekday = "日一二三四五六"[new Date(info.today + "T12:00:00").getDay()];
  set("today", `${month}月${day}日  星期${weekday}`);
  set("cli-status", info.codex ? "智能助手已就绪" : "智能助手暂不可用");
  document.querySelector(".cli").classList.toggle("online", info.codex);
  $("connection").classList.toggle("ready", !!info.binding);
  set("connection-name", info.binding ? `已绑定 · ${info.binding.name}` :
    info.has_app ? "飞书已配置 · 待确认表头" : "飞书原表未连接");
  set("connection-hint", info.binding ? "正式写入前会再次检查表头和重复场次。" :
    info.has_app ? "读取原表并确认登记方式后，才能查重和写入。" : "可以先识别截图、暂存草稿。连接后才能写入原表。");
  $("connect").querySelector("span").textContent = info.binding ? "查看设置" : info.has_app ? "继续设置" : "连接飞书";
  renderQueue();
  notice("fatal");
}
function renderQueue() {
  const drafts = tab === "drafts";
  $("draft-tab").setAttribute("aria-pressed", String(drafts));
  $("receipt-tab").setAttribute("aria-pressed", String(!drafts));
  set("draft-count", info.drafts.length);
  show("empty", !info[tab].length);
  set("empty-text", drafts ? "暂无待处理场次" : "暂无本机回执，原表核实成功后会出现在这里");
  const list = $("items");
  list.replaceChildren();
  for (const item of info[tab]) {
    const row = node("div", "", "item");
    row.dataset.state = item.state;
    const label = { draft: "待确认", pending: "待核实", done: "已登记" }[item.state];
    row.append(node("span", label, `badge ${item.state === "pending" ? "warn" : "ready"}`));
    row.append(node("strong", [item.platform || "平台待补", item.date || "日期待补", item.start || "时间待补", item.host || "主播待补"].join(" · ")));
    row.append(node("small", drafts ? `本机 ${item.updated.slice(5, 16).replace("T", " ")}` : reference(item)));
    const open = node("button", drafts ? "继续处理" : "查看回执", "link");
    open.onclick = () => work(async () => {
      await leaveDraft();
      await openDraft(await api("open", { id: item.id }), true);
      $("connection").scrollIntoView({ block: "start" });
    });
    row.append(open);
    list.append(row);
  }
}
function reference(item) {
  if (!item.ref) return "待核实";
  return /^\d+$/.test(item.ref) ? `飞书原表第 ${item.ref} 行` : `记录编号 ${item.ref}`;
}
function controls() {
  $("fields").disabled = busy || mode !== "draft";
  $("review-attention").disabled = busy || mode !== "draft";
  $("field-platform").disabled = busy || mode !== "draft";
  $("skip-metrics").disabled = busy || mode !== "draft";
  $("save").disabled = busy || mode !== "draft";
  $("submit").disabled = busy || mode !== "draft" || !ticket ||
    (!$("distinct-label").hidden && !$("distinct").checked);
  $("scan").disabled = busy || !!pointer || !info?.codex;
  $("undo").disabled = busy || !masks.length;
  for (const id of ["settings", "connect", "change", "drop", "example", "discard", "reconcile", "back", "next"]) {
    $(id).disabled = busy;
  }
}
function stage(text, color = "") {
  set("stage", text);
  $("stage").className = `badge ${color}`;
}
function invalidate() {
  ticket = null;
  unmatched = [];
  skipped = [];
  show("skip-metrics", false);
  show("matches", false);
  show("distinct-label", false);
  $("distinct").checked = false;
  controls();
}
function view(next) {
  mode = next;
  $("workspace").dataset.mode = next;
  show("review-attention", false);
  const index = next === "done" ? 2 : ["demo", "draft", "pending"].includes(next) ? 1 : 0;
  document.querySelectorAll(".steps li").forEach((item, i) => {
    if (index === i) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
    item.classList.toggle("active", index === i);
    item.classList.toggle("past", i < index);
    item.querySelector("b").textContent = i < index ? "✓" : String(i + 1);
  });
  show("workspace", next !== "done");
  show("success", next === "done");
  show("drop", next === "empty");
  show("example", next === "empty");
  show("picture", next !== "empty");
  show("enlarge", index === 1 || next === "mask");
  show("change", !["empty", "scanning", "pending"].includes(next));
  set("change", next === "demo" ? "退出示例" : next === "draft" ? "下一张" : "换一张");
  show("scanning", next === "scanning");
  show("mask", next === "mask");
  $("picture").classList.toggle("maskable", next === "mask");
  show("privacy", next === "empty");
  show("quick-label", next === "empty" || next === "draft");
  show("submit-bar", next !== "pending");
  show("pending-bar", next === "pending");
  show("discard", next === "draft");
  show("required", next !== "draft");
  notice("source-info");
  notice("metric-info");
  notice("source-error");
  notice("message");
  notice("excluded");
  invalidate();
  const title = { empty: "等待识别", mask: "待识别", scanning: "识别中", demo: "仅示例", draft: "待核对", pending: "待核实", done: "已登记" };
  stage(title[next], next === "pending" ? "warn" : index > 0 ? "ready" : "");
}
async function work(action, errorBox = "fatal") {
  if (busy) return;
  busy = true;
  controls();
  try {
    await action();
  } catch (error) {
    notice(errorBox, error.message, "error");
  } finally {
    busy = false;
    controls();
  }
}

// 原图仅在内存中解码。确认隐私后，发送已遮挡的像素而非可撤销的遮挡层。
function releaseImage() {
  picture?.close();
  picture = file = pointer = null;
  masks = [];
  canvas.width = canvas.height = 1;
}
function reset() {
  clearTimeout(saveTimer);
  ++epoch;
  releaseImage();
  current = null;
  view("empty");
  fill();
}
function draw(extra) {
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(picture, 0, 0);
  ctx.fillStyle = "#1c3332";
  for (const mask of extra ? [...masks, extra] : masks) {
    ctx.fillRect(...mask);
  }
}
async function loadImage(blob) {
  if (blob.size > 12 * 1024 * 1024 || !["image/jpeg", "image/png", "image/webp"].includes(blob.type)) {
    throw new Error("请选择一张不超过 12 MB 的 PNG、JPG 或 WebP 截图。");
  }
  let decoded;
  try {
    decoded = await createImageBitmap(blob);
  } catch {
    throw new Error("无法打开这张图，请重新截取数据页。");
  }
  if (decoded.width * decoded.height > 18000000) {
    decoded.close();
    throw new Error("图片尺寸过大，请只截取本场直播数据区。");
  }
  releaseImage();
  file = blob;
  picture = decoded;
  canvas.width = decoded.width;
  canvas.height = decoded.height;
  draw();
}
function point(event) {
  const box = canvas.getBoundingClientRect();
  return [Math.round((event.clientX - box.left) * canvas.width / box.width),
          Math.round((event.clientY - box.top) * canvas.height / box.height)];
}
function rectangle(event) {
  const [x, y] = point(event);
  return [pointer[0], pointer[1], x - pointer[0], y - pointer[1]];
}
canvas.onpointerdown = event => {
  if (mode !== "mask" || busy || pointer) return;
  canvas.setPointerCapture(event.pointerId);
  pointer = point(event);
  controls();
};
canvas.onpointermove = event => { if (pointer) draw(rectangle(event)); };
canvas.onpointerup = event => {
  if (!pointer) return;
  const area = rectangle(event);
  if (Math.abs(area[2]) >= 2 && Math.abs(area[3]) >= 2) masks.push(area);
  pointer = null;
  draw();
  controls();
};
canvas.onpointercancel = () => { pointer = null; draw(); controls(); };
$("undo").onclick = () => { masks.pop(); draw(); controls(); };
function enlarge() {
  $("zoom-image").classList.remove("full");
  $("zoom-image").src = canvas.toDataURL();
  $("zoom").showModal();
}
canvas.onclick = () => { if (mode !== "mask" && mode !== "scanning") enlarge(); };
$("enlarge").onclick = enlarge;
$("zoom-image").onclick = () => $("zoom-image").classList.toggle("full");
$("close-zoom").onclick = () => $("zoom").close();
$("zoom").onclose = () => $("zoom-image").removeAttribute("src");

function pick(blob) {
  if (!blob || busy || $("setup").open || $("zoom").open) return;
  work(async () => {
    await leaveDraft();
    await loadImage(blob);
    current = null;
    view("mask");
    fill();
    if (!info.codex) notice("source-error", "智能助手暂不可用，请检查本机安装和登录状态。", "error");
    else if ($("quick").checked) await scan();
  }, mode === "done" ? "fatal" : "source-error");
}
$("drop").onclick = () => $("file").click();
$("file").onchange = () => { pick($("file").files[0]); $("file").value = ""; };
document.addEventListener("paste", event => {
  if ($("setup").open || $("zoom").open) return;
  const images = [...event.clipboardData.files].filter(f => f.type.startsWith("image/"));
  if (!images.length) return;
  event.preventDefault();
  if (images.length > 1) return toast("一次粘贴一场截图。");
  pick(images[0]);
});
window.addEventListener("dragover", event => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  if (mode === "empty") $("drop").classList.add("drag");
});
window.addEventListener("dragleave", event => { if (!event.relatedTarget) $("drop").classList.remove("drag"); });
window.addEventListener("drop", event => {
  event.preventDefault();
  $("drop").classList.remove("drag");
  if (event.dataTransfer.files.length !== 1) return toast("一次只放一场截图。");
  pick(event.dataTransfer.files[0]);
});
$("change").onclick = () => work(async () => { await leaveDraft(); reset(); await refresh(); });
$("next").onclick = $("back").onclick = () => work(async () => { reset(); await refresh(); });

async function scan() {
  view("scanning");
  try {
    const upload = !masks.length ? file : await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
    if (!upload) throw new Error("无法合成已遮挡的截图，请重试。");
    const result = await api("scan", upload);
    const draft = result.draft;
    if (!result.reused) {
      if (registrationContext && draft.state === "draft") {
        const { date, host } = registrationContext;
        const matchingDate = !draft.values.date || draft.values.date === date;
        const matchingHost = !draft.values.host || draft.values.host === host;
        if (matchingDate && matchingHost) {
          draft.values.date ||= date;
          draft.values.host ||= host;
        }
      }
      registrationContext = null;
    }
    await openDraft(draft, result.reused, !result.reused);
    if (result.reused && result.draft.state !== "done") toast("这张图已暂存，已打开原草稿。");
    await refresh();
  } catch (error) {
    if (mode === "scanning") view("mask");
    notice("source-error", error.message, "error");
  }
}
$("scan").onclick = () => work(scan, "source-error");

// 示例完全在页面中绘制，无草稿编号、无确认凭据，也不调用模型。
$("example").onclick = () => {
  reset();
  view("demo");
  fill({ platform: "视频号", date: "2025-01-01", host: "示例主播", account: "示例直播间", start: "10:00",
         duration: "01:15:00", views: "1000", peak: "100", followers: "20", comments: "50" });
  canvas.width = 800;
  canvas.height = 570;
  ctx.fillStyle = "#f5f7fa"; ctx.fillRect(0, 0, 800, 570);
  ctx.fillStyle = "#fff"; ctx.fillRect(28, 28, 744, 514);
  ctx.fillStyle = "#08649b"; ctx.font = "bold 28px Microsoft YaHei";
  ctx.fillText("直播数据详情   /   示例", 65, 94);
  ctx.fillStyle = "#354d60"; ctx.font = "25px Microsoft YaHei";
  ["示例直播间     示例主播     2025-01-01", "开播  10:00",
   "实际直播时长    1 小时 15 分", "累计观看人数    1,000     最高在线人数    100",
   "新增关注数        20          评论次数           50"].forEach((text, i) => ctx.fillText(text, 65, 169 + 77 * i));
  notice("source-info", "示例只展示如何核对。请截取单场详情，保留日期、开播时间和实际直播时长。");
  notice("message", "示例未发送给智能助手，不会保存或写入。下播时间由开播时间和实际直播时长计算。");
};

async function openDraft(draft, reload, freshScan = false) {
  accountFromOCR = freshScan && draft.state === "draft" && draft.values.platform === "视频号" && !!draft.values.account;
  if (draft.state === "done") {
    current = draft;
    releaseImage();
    view("done");
    set("success-title", reload ? "这场已有登记回执" : "已写入飞书并核实");
    set("receipt", `${draft.platform || ""} · ${draft.date} · ${draft.host} · ${draft.start} 开播　${reference(draft)}`);
    $("review-session-link").href = `/review?session=${encodeURIComponent(draft.id)}`;
    return;
  }
  if (reload) {
    const blob = await api(`image/${draft.id}`);
    // 服务端移除元数据后以无损 PNG 存储，可能比最初上传的 JPG 大。
    const bitmap = await createImageBitmap(blob);
    releaseImage();
    picture = bitmap;
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    draw();
  } else {
    picture?.close();
    picture = file = null;
    masks = [];
  }
  current = draft;
  view(draft.state);
  fill(draft.values);
  if (draft.state === "pending") {
    notice("source-info", draft.ref ? reference(draft) : "未收到明确的写入回执。", "warn");
    const formula = info.binding?.mode === "formula" ? "还需核对飞书公式时长是否与截图一致。" : "";
    notice("message", `写入结果待核实。${formula}只检查原表，不会再次写入。请勿通过其他渠道重复登记。`, "warn");
    return;
  }
  const uncertain = draft.uncertain.filter(key => key !== "end").map(key => info.fields.find(f => f.key === key)?.label).filter(Boolean);
  notice("source-info", uncertain.length ? `请重点核实：${uncertain.join("、")}。` : "请对照截图检查，空白项不会自动补零。", uncertain.length ? "warn" : "");
  await save(true);
}

// 每次编辑都使旧的预检凭据失效。排队保存，避免较早返回的请求覆盖新内容。
function changed(event) {
  const input = event.target;
  input.classList.toggle("flagged", input.required && !input.value);
  if (input === inputs.get("start") || input === inputs.get("duration")) updateEnd();
  if (input === inputs.get("account")) {
    accountFromOCR = false;
    if (!input.value.trim()) updateAccountPlatform();
  }
  if (input === inputs.get("platform")) updateAccountPlatform();
  ++epoch;
  invalidate();
  updateExtras();
  notice("message");
  notice("excluded");
  stage("编辑中");
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => save(true).catch(error => notice("message", error.message, "error")), 650);
}
function save(check, omit = []) {
  clearTimeout(saveTimer);
  if (mode !== "draft") return Promise.resolve();
  const id = current.id;
  const snapshot = readValues();
  const change = ++epoch;
  invalidate();
  stage(check && info.binding ? "正在核对" : "保存中");
  const job = saves.then(async () => {
    if (change !== epoch || current?.id !== id) return;
    const result = await api("save", { id, version: current.version, values: snapshot, check, skipped: omit });
    if (current?.id !== id) return;
    current = result.draft;
    if (change !== epoch) return;
    inputs.get("end").value = current.values.end;
    stage("草稿已保存", "ready");
    if (!check) return;
    updateExtras();
    if (result.excluded) notice("excluded", result.excluded, "warn");
    const matches = result.duplicate || result.similar;
    const sameMetrics = matches?.some(row => row.same_metrics);
    if (result.blocked) {
      const prefix = sameMetrics ? "若确为另一场，" : "";
      notice("message", prefix + result.blocked, result.duplicate || info.binding ? "warn" : "");
      unmatched = result.unmatched || [];
      show("skip-metrics", unmatched.length > 0);
    } else {
      const extra = result.overnight ? "下播时间按次日登记。" : "";
      skipped = result.skipped;
      const omitted = info.fields.filter(f => skipped.includes(f.key)).map(f => f.label);
      const summary = omitted.length ? `本场不写：${omitted.join("、")}。` : "";
      const duration = result.computed_duration ?
        `实播 ${result.written_duration} 与起止一致。时长由飞书计算，写入后按秒核对。` :
        `实播将写为 ${result.written_duration}。`;
      const account = result.new_account ? `确认后将把「${current.values.account}」加入飞书直播账号选项。` : "";
      notice("message", `${account}${duration}${extra}${summary}`);
      ticket = result.ticket;
      stage("待你确认", "ready");
    }
    if (matches?.length) {
      stage(result.duplicate ? "已有记录" : "需核实场次", "warn");
      show("matches", true);
      const heading = result.duplicate ? "原表已有记录" : sameMetrics ? "疑似重复 · 账号名不同，请先核实" : "有相近的开播记录，请核实";
      $("matches").replaceChildren(node("strong", heading));
      for (const row of matches) {
        const range = row.end ? `${row.start}–${row.end}` : row.start;
        $("matches").append(node("p", `${row.platform || "平台未标注"} · ${row.date} ${range} · ${row.account} · ${row.host || "主播未填"} · ${reference(row)}`));
        if (row.same_metrics) $("matches").append(node("p", "开播分钟、场观、最高在线和人均观看时长均相同。若是同一场，请勿重复登记。"));
      }
      show("distinct-label", !!ticket && !result.duplicate);
    }
    controls();
  });
  saves = job.catch(() => { if (change === epoch) stage("请重新保存", "warn"); });
  return job;
}
async function leaveDraft() {
  clearTimeout(saveTimer);
  if (mode === "draft") await save(false);
  ++epoch;
}
$("save").onclick = () => work(async () => { await save(true); await refresh(); toast("草稿已暂存本机"); }, "message");
$("skip-metrics").onclick = () => work(() => save(true, unmatched), "message");
$("distinct").onchange = controls;
$("discard").onclick = () => work(async () => {
  if (!confirm("删除本机这份草稿和截图？不会改动飞书。")) return;
  clearTimeout(saveTimer);
  ++epoch;
  await saves;
  await api("discard", { id: current.id, version: current.version });
  reset();
  await refresh();
}, "message");
$("submit").onclick = () => work(async () => {
  if (!ticket) return;
  const request = { id: current.id, version: current.version, ticket, confirmed: true,
                    distinct: $("distinct").checked, skipped };
  invalidate();
  stage("正在写入");
  notice("message", "正在检查原表并回读结果，请勿重复提交。");
  try {
    await openDraft(await api("confirm", request), false);
  } catch (error) {
    stage("请核实", "warn");
    // 返回途中断开也可能已落表。先读本机场次状态，不直接提供再次提交。
    try {
      const latest = await api("open", { id: request.id });
      if (latest.state !== "draft") await openDraft(latest, true);
      else notice("message", `${error.message} 可点「保存草稿」重新预检。`, "error");
    } catch {
      notice("message", "无法获取本次登记结果。恢复连接后请先查看待处理和最近回执。", "error");
      return;
    }
  }
  await refresh();
});
$("reconcile").onclick = () => work(async () => {
  let result = await api("reconcile", { id: current.id });
  if (result.absent) {
    if (!confirm("本次查询未找到该场。请先人工确认飞书原表中确实没有这条记录。确认后仅退回草稿，不立即重写。")) return;
    result = await api("reconcile", { id: current.id, absent_confirmed: true });
  }
  await openDraft(result.draft, false);
  await refresh();
}, "message");
$("draft-tab").onclick = () => { tab = "drafts"; renderQueue(); };
$("receipt-tab").onclick = () => { tab = "receipts"; renderQueue(); };
$("refresh").onclick = () => work(async () => { await refresh(); await save(true); });

// 飞书设置。应用密钥只随本机 POST 提交一次，不放进 URL、浏览器存储或提示词。
let plan;
function clearCredentials() {
  $("app-id").value = "";
  $("secret").value = "";
}
function setupStep(mapping) {
  show("mapping", mapping);
  show("application", !mapping);
  show("load-tables", !mapping);
  show("bind", mapping);
  set("setup-back", mapping ? "返回" : "取消");
  notice("setup-error");
}
function settings() {
  if (!info || busy) return;
  setupStep(false);
  clearCredentials();
  show("credentials", !info.has_app);
  show("stored", info.has_app);
  show("url-label", !info.source);
  $("url").value = "";
  const format = info.binding?.mode === "formula" ? "时长由飞书公式计算" : info.modes[info.binding?.mode];
  set("book-hint", info.binding ? `已确认：${info.binding.name} · ${format}` :
      info.source ? "已预置你的知识库链接，只连接现有原表。" : "首次连接需指定飞书知识库原表。");
  $("setup").showModal();
}
async function configuring(action) {
  const ids = ["load-tables", "target", "bind", "setup-back", "close-settings", "replace"];
  ids.forEach(id => { $(id).disabled = true; });
  $("app-id").disabled = $("secret").disabled = true;
  set("load-tables", "读取中…");
  notice("setup-error");
  try {
    await action();
  } catch (error) {
    notice("setup-error", error.message, "error");
    $("setup-error").scrollIntoView({ block: "nearest" });
  } finally {
    set("load-tables", "读取原表");
    ids.forEach(id => { $(id).disabled = false; });
    $("app-id").disabled = $("secret").disabled = false;
    checkBinding();
  }
}
function durationMode() {
  return plan?.types.duration === "formula" ? "formula" : $("precision").value;
}
function checkBinding() {
  $("bind").disabled = !plan || !!plan.problems.length || !durationMode() ||
    (!plan.columns.platform && !$("platform-mode").value);
}
function explainPrecision() {
  const formula = durationMode() === "formula";
  show("duration-format", !formula);
  $("precision-example").className = formula ? "notice" : "explain";
  if (formula) {
    set("precision-example", "实际直播时长是飞书公式列，工作台不会改写。登记前按秒核对截图实播与起止时间，不一致就暂停。");
    checkBinding();
    return;
  }
  const example = { tenth: "1.3", precise: "1.25", clock: "01:15:00" }[$("precision").value];
  set("precision-example", example ? `截图显示 1 小时 15 分 → 原表写入 ${example}` : "请核实原表的时长格式和小数位数。");
  checkBinding();
}
async function inspect() {
  plan = null;
  $("column-list").replaceChildren();
  set("mapping-summary", "正在读取列名…");
  plan = await api("inspect", { key: $("target").value });
  show("platform-policy", !plan.columns.platform);
  $("platform-mode").value = info.binding?.key === $("target").value ? info.binding.platform_mode : "";
  for (const field of [...info.fields, { key: "weekday", label: "星期" }]) {
    const col = plan.columns[field.key];
    const formula = plan.types[field.key] === "formula";
    const overrides = info.platforms.filter(p => plan.scoped[p][field.key])
      .map(p => `${p} → ${plan.scoped[p][field.key]}`);
    const suffix = overrides.length ? `；${overrides.join("；")}` : "";
    $("column-list").append(node(col || overrides.length ? "p" : "small",
      `${field.label} → ${col || "无通用列"}${formula ? "（公式）" : ""}${suffix}`));
  }
  const matched = $("column-list").querySelectorAll("p").length;
  const formulas = Object.values(plan.types).filter(type => type === "formula").length;
  set("mapping-summary", `核对原表字段 · 已匹配 ${matched} 项${formulas ? `（含 ${formulas} 项只读公式）` : ""}`);
  $("precision").replaceChildren(new Option("请确认入表格式", ""));
  for (const [key, label] of Object.entries(info.modes)) {
    if (key !== "clock" || plan.types.duration !== "number") $("precision").add(new Option(label, key));
  }
  if (info.binding?.key === $("target").value) $("precision").value = info.binding.mode;
  explainPrecision();
  if (plan.problems.length) notice("setup-error", plan.problems.join(" ") + " 已停止，不自动加列。", "error");
  $("setup").querySelector(".dialog-body").scrollTop = 0;
}
$("settings").onclick = $("connect").onclick = settings;
$("close-settings").onclick = () => $("setup").close();
$("setup").oncancel = event => { if ($("close-settings").disabled) event.preventDefault(); };
$("setup").onclose = () => {
  clearCredentials();
  if (mode === "draft") save(true).catch(error => notice("message", error.message, "error"));
};
$("replace").onclick = () => { show("credentials", true); show("stored", false); $("app-id").focus(); };
$("setup-back").onclick = () => { if ($("mapping").hidden) $("setup").close(); else settings(); };
$("load-tables").onclick = () => configuring(async () => {
  const body = {};
  if (!$("credentials").hidden) {
    if (!$("app-id").value.trim() || !$("secret").value.trim()) throw new Error("请在本机填写应用 ID 和应用密钥。");
    body.app_id = $("app-id").value.trim();
    body.secret = $("secret").value.trim();
    if (!info.source) body.url = $("url").value.trim();
  }
  clearCredentials();
  const { tables } = await api("targets", body);
  await refresh();
  $("target").replaceChildren();
  for (const table of tables) {
    $("target").add(new Option(`${table.name} · ${table.kind === "bitable" ? "多维表格" : "电子表格"}`, table.key));
  }
  const initial = tables.find(t => t.key === info.binding?.key) || tables.find(t => t.name === "直播数据登记");
  if (initial) $("target").value = initial.key;
  setupStep(true);
  await inspect();
});
$("target").onchange = () => configuring(inspect);
$("precision").onchange = explainPrecision;
$("platform-mode").onchange = checkBinding;
$("bind").onclick = () => configuring(async () => {
  await api("bind", { confirmed: true, key: $("target").value, signature: plan.signature,
                      mode: durationMode(), platform_mode: $("platform-mode").value });
  await refresh();
  $("setup").close();
  toast("已确认飞书表头。没有写入数据。");
});

const registrationQuery = new URLSearchParams(location.search);
const requestedDraft = registrationQuery.get("draft") || "";
const requestedDate = registrationQuery.get("date") || "";
const requestedHost = (registrationQuery.get("host") || "").trim();
let registrationContext = /^20\d{2}-\d{2}-\d{2}$/.test(requestedDate) && /^[\p{L}\p{N}· _-]{1,24}$/u.test(requestedHost)
  ? { date: requestedDate, host: requestedHost } : null;
work(async () => {
  await refresh();
  reset();
  if (/^[0-9a-f]{32}$/.test(requestedDraft)) {
    const draft = await api("open", { id: requestedDraft });
    await openDraft(draft, true);
  } else if (registrationContext) {
    notice("source-info", `准备登记 ${requestedDate} · ${requestedHost}。请导入本场直播截图。`);
  }
}).then(() => {
  if (registrationQuery.get("settings") === "feishu" && !requestedDraft && !registrationContext) settings();
});
