"use strict";

const $ = id => document.getElementById(id);
const kinds = {
  cover: { label: "直播封面" },
  overlay: { label: "直播贴片" },
  ipad: { label: "iPad 循环画面" },
};
const archiveLabels = { suite: "产品", service: "服务", activities: "活动", meals: "场景", creative: "创作" };
const reference = $("graphics-reference");
const referenceThumb = $("graphics-reference-thumb");
const composer = $("graphics-composer");
const message = $("graphics-message");
const send = $("graphics-send");
const reset = $("graphics-reset-chat");
const log = $("graphics-chat-log");
const list = $("graphics-list");
const filter = $("graphics-filter");
const refresh = $("graphics-refresh");
const folder = $("graphics-open-folder");
const revealError = $("graphics-reveal-error");
const preview = $("graphics-image");
const previewStage = $("graphics-stage");
const zoomControls = $("graphics-zoom-controls");
const zoomOut = $("graphics-zoom-out");
const zoomIn = $("graphics-zoom-in");
const zoomFit = $("graphics-zoom-fit");
const zoomLevel = $("graphics-zoom-level");
const download = $("graphics-download");
const reuse = $("graphics-use-reference");
const engineLabels = { codex: "Codex", gemini: "Gemini" };
const engineStorageKey = "livestream.graphics.engine.v1";
const chosenKind = () => document.querySelector('input[name="kind"]:checked').value;
const chosenEngine = () => document.querySelector('input[name="engine"]:checked')?.value || "codex";
const conversations = { cover: { turns: [] }, overlay: { turns: [] } };

let items = [], engines = null, loading = false, sending = false, revealing = false;
let selected = null, previewRequest, imageUrl;
let previewFile = null, attachedFile = null, pendingPhoto = null;
const maxReferenceBytes = 24 * 1024 * 1024;
const maxReferencePixels = 48_000_000;
let zoom = 1, panX = 0, panY = 0, drag = null;
const maxZoom = 8;
const zoomStep = 1.25;

async function graphicsApi(action, body, signal) {
  const headers = { "X-Workbench": "local" };
  const options = { headers, signal };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch("/api/graphics/" + action, options);
  } catch {
    throw new Error("无法连接本机工作台，请确认工作台仍在运行。");
  }
  if (response.ok && action.startsWith("image/")) return response.blob();
  if (response.ok && action === "reveal") return;
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.error || "操作未完成，请重试。");
  return data;
}

function placeholder(text) {
  $("graphics-placeholder").hidden = !text;
  $("graphics-placeholder-message").textContent = text;
}

function renderViewport() {
  const boundX = Math.max(0, (preview.offsetWidth * zoom - previewStage.clientWidth) / 2);
  const boundY = Math.max(0, (preview.offsetHeight * zoom - previewStage.clientHeight) / 2);
  panX = Math.max(-boundX, Math.min(boundX, panX));
  panY = Math.max(-boundY, Math.min(boundY, panY));
  preview.style.transform = zoom > 1 ? "translate(" + panX + "px, " + panY + "px) scale(" + zoom + ")" : "";
  previewStage.classList.toggle("is-zoomed", zoom > 1);
  zoomOut.disabled = zoom === 1;
  zoomFit.disabled = zoom === 1;
  zoomIn.disabled = zoom === maxZoom;
  const percent = Math.round(zoom * 100) + "%";
  if (zoomLevel.textContent !== percent) zoomLevel.textContent = percent;
}

function stopPan() {
  if (!drag) return;
  const { id } = drag;
  drag = null;
  if (previewStage.hasPointerCapture(id)) previewStage.releasePointerCapture(id);
  previewStage.classList.remove("is-panning");
}

function movePreview(x, y) {
  panX += x;
  panY += y;
  renderViewport();
}

function fitPreview() {
  stopPan();
  zoom = 1;
  panX = panY = 0;
  renderViewport();
}

function zoomPreview(value, x = 0, y = 0) {
  const next = Math.min(maxZoom, Math.max(1, value));
  if (next === zoom) return;
  if (next === 1) {
    fitPreview();
    return;
  }
  const ratio = next / zoom;
  panX = x + (panX - x) * ratio;
  panY = y + (panY - y) * ratio;
  zoom = next;
  renderViewport();
}

zoomOut.addEventListener("click", () => zoomPreview(zoom / zoomStep));
zoomIn.addEventListener("click", () => zoomPreview(zoom * zoomStep));
zoomFit.addEventListener("click", fitPreview);
previewStage.addEventListener("wheel", event => {
  if (preview.hidden || event.target !== preview || !event.deltaY) return;
  if (zoom === 1 && event.deltaY > 0) return;
  event.preventDefault();
  const rect = previewStage.getBoundingClientRect();
  const x = event.clientX - rect.left - rect.width / 2;
  const y = event.clientY - rect.top - rect.height / 2;
  const units = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? rect.height : 1;
  const pixels = Math.max(-100, Math.min(100, event.deltaY * units));
  zoomPreview(zoom * Math.exp(-pixels * .005), x, y);
}, { passive: false });

previewStage.addEventListener("pointerdown", event => {
  if (preview.hidden || zoom === 1 || drag || event.button !== 0 || !event.isPrimary) return;
  event.preventDefault();
  previewStage.focus({ preventScroll: true });
  drag = { id: event.pointerId, x: event.clientX, y: event.clientY };
  previewStage.setPointerCapture(drag.id);
  previewStage.classList.add("is-panning");
});
previewStage.addEventListener("pointermove", event => {
  if (drag?.id !== event.pointerId) return;
  movePreview(event.clientX - drag.x, event.clientY - drag.y);
  drag.x = event.clientX;
  drag.y = event.clientY;
});
for (const eventName of ["pointerup", "pointercancel", "lostpointercapture"]) {
  previewStage.addEventListener(eventName, event => {
    if (drag?.id === event.pointerId) stopPan();
  });
}

const panKeys = { ArrowLeft: [48, 0], ArrowRight: [-48, 0], ArrowUp: [0, 48], ArrowDown: [0, -48] };
previewStage.addEventListener("keydown", event => {
  if (preview.hidden || event.ctrlKey || event.altKey || event.metaKey) return;
  if (event.key === "+" || event.key === "=") zoomPreview(zoom * zoomStep);
  else if (event.key === "-") zoomPreview(zoom / zoomStep);
  else if (event.key === "0") fitPreview();
  else if (zoom > 1 && Object.hasOwn(panKeys, event.key)) movePreview(...panKeys[event.key]);
  else return;
  event.preventDefault();
});

// 面板宽度随窗口按比例变化，预览高度单独记忆。图片缩放倍数不受这两个设置影响。
function setupPreviewSize() {
  const workspace = document.querySelector(".graphics-workspace");
  const resetSize = $("graphics-reset-size");
  const key = "livestream.graphics.preview-size.v1";
  const size = {};
  try {
    const saved = JSON.parse(localStorage.getItem(key));
    if (saved?.width > 0 && saved.width < 1 && Number.isFinite(saved.width)) size.width = saved.width;
    if (saved?.height >= 260 && saved.height <= 1600 && Number.isFinite(saved.height)) size.height = saved.height;
  } catch { /* 禁用浏览器存储时仍可在本页调整。 */ }

  function save() {
    try { localStorage.setItem(key, JSON.stringify(size)); } catch { /* 仅在当前页面生效。 */ }
  }
  const dimensions = [
    { name: "width", grip: $("graphics-split"), read: () => composer.offsetWidth,
      min: 320, max: () => workspace.clientWidth - 450, keys: ["ArrowLeft", "ArrowRight"], axis: "clientX" },
    { name: "height", grip: $("graphics-height"), read: () => previewStage.offsetHeight,
      min: 260, max: () => 1600, keys: ["ArrowUp", "ArrowDown"], axis: "clientY" },
  ];
  function apply() {
    const width = dimensions[0];
    const px = Math.max(width.min, Math.min(width.max(), Math.round(workspace.clientWidth * size.width)));
    workspace.style.setProperty("--composer-width", size.width ? px + "px" : "");
    previewStage.style.setProperty("--stage-height", size.height ? size.height + "px" : "");
    resetSize.disabled = !size.width && !size.height;
  }
  function updateLabels() {
    for (const { name, grip, min, max, read } of dimensions) {
      if (grip.hidden || !grip.offsetWidth) continue;
      const pixels = read();
      grip.setAttribute("aria-valuemin", min);
      grip.setAttribute("aria-valuemax", max());
      grip.setAttribute("aria-valuenow", pixels);
      grip.setAttribute("aria-valuetext", (name === "width" ? "素材助手宽 " : "预览高 ") + pixels + " 像素");
    }
  }
  function restore() {
    delete size.width;
    delete size.height;
    apply();
    save();
  }
  resetSize.addEventListener("click", restore);
  for (const { name, grip, min, max, read, keys, axis } of dimensions) {
    function change(pixels) {
      const value = Math.max(min, Math.min(max(), Math.round(pixels)));
      size[name] = name === "width" ? value / workspace.clientWidth : value;
      apply();
    }
    let start;
    grip.addEventListener("pointerdown", event => {
      if (event.button !== 0 || !event.isPrimary) return;
      event.preventDefault();
      grip.focus({ preventScroll: true });
      grip.setPointerCapture(event.pointerId);
      start = read() - event[axis];
    });
    grip.addEventListener("pointermove", event => {
      if (grip.hasPointerCapture(event.pointerId)) change(start + event[axis]);
    });
    grip.addEventListener("lostpointercapture", save);
    grip.addEventListener("dblclick", () => {
      delete size[name];
      apply();
      save();
    });
    grip.addEventListener("keydown", event => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const step = event.shiftKey ? 80 : 16;
      if (event.key === keys[0]) change(read() - step);
      else if (event.key === keys[1]) change(read() + step);
      else if (event.key === "Home") change(min);
      else if (event.key === "End") change(max());
      else return;
      event.preventDefault();
      save();
    });
  }
  apply();
  new ResizeObserver(apply).observe(workspace);
  new ResizeObserver(() => {
    updateLabels();
    renderViewport();
  }).observe(previewStage);
}
setupPreviewSize();

function selectEngine(name) {
  const radio = $("graphics-engine-" + name);
  if (radio) radio.checked = true;
}

try {
  const savedEngine = localStorage.getItem(engineStorageKey);
  if (savedEngine && Object.hasOwn(engineLabels, savedEngine)) selectEngine(savedEngine);
} catch { /* 禁用浏览器存储时使用默认引擎。 */ }

function updateControls() {
  const kind = chosenKind();
  const engine = chosenEngine();
  const engineName = engineLabels[engine] || engine;
  const engineReady = Boolean(engines?.[engine]);
  const hasPhoto = Boolean(attachedFile);
  const hasText = Boolean(message.value.trim());
  $("graphics-clear-reference").hidden = !hasPhoto;
  $("graphics-file-tip").hidden = hasPhoto;
  $("graphics-file-name").hidden = !hasPhoto;
  $("graphics-file-name").textContent = attachedFile?.name || "未选图片";
  reuse.hidden = !previewFile;
  reuse.disabled = sending || !previewFile || previewFile === attachedFile;
  reuse.textContent = hasPhoto && previewFile === attachedFile ? "已选为参考图" : "用作参考图";
  refresh.disabled = loading || sending;
  $("graphics-kinds").disabled = sending;
  $("graphics-engines").disabled = sending;
  $("graphics-controls").disabled = sending;
  reset.disabled = sending || !(pendingPhoto || hasPhoto || hasText || conversations[kind].turns.length);
  send.disabled = loading || sending || Boolean(pendingPhoto) || !engineReady || !(hasPhoto || hasText);
  send.textContent = sending ? "处理中…" : "发送";
  let status = "";
  if (sending) {
    status = engineName + " 正在处理，出图可能需要几分钟。";
  } else if (pendingPhoto) {
    status = "正在读取参考图…";
  } else if (loading) {
    status = "正在检查智能助手…";
  } else if (engines === null) {
    status = "请刷新列表，重新检查智能助手。";
  } else if (!engineReady) {
    status = engine === "gemini"
      ? "Gemini 暂不可用，请检查本机 agy 安装和登录状态。"
      : "Codex 暂不可用，请检查本机安装和登录状态。";
  }
  $("graphics-availability").textContent = status;
}

function errorNotice(message = "") {
  const notice = $("graphics-error");
  notice.textContent = message;
  notice.hidden = !message;
}

function itemName(item) {
  const label = archiveLabels[item.selling_point];
  return kinds[item.kind].label + (label ? " · " + label : "");
}

function itemVersion(item) {
  return item.date + " · v" + item.version;
}

function chatTurn(turn) {
  const entry = document.createElement("div");
  entry.className = turn.fromUser ? "graphics-turn is-user" : "graphics-turn";
  const author = document.createElement("p");
  author.className = "graphics-turn-author";
  author.textContent = turn.fromUser ? "你"
    : (turn.engine ? "素材助手 · " + (engineLabels[turn.engine] || turn.engine) : "素材助手");
  const body = document.createElement("div");
  body.className = "graphics-turn-body";
  const text = document.createElement("p");
  text.textContent = turn.text;
  body.append(text);
  if (turn.fileName) {
    const attachment = document.createElement("small");
    attachment.textContent = "参考图 · " + turn.fileName;
    body.append(attachment);
  }
  if (turn.item) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "link";
    button.textContent = "查看图片 · v" + turn.item.version;
    button.addEventListener("click", () => showItem(turn.item));
    body.append(button);
  }
  entry.append(author, body);
  return entry;
}

function appendTurn(turn) {
  const entry = chatTurn(turn);
  log.hidden = false;
  log.append(entry);
  log.scrollTop = log.scrollHeight;
  return entry;
}

function renderConversation() {
  const kind = chosenKind();
  const { turns } = conversations[kind];
  log.replaceChildren(...turns.map(chatTurn));
  log.hidden = !turns.length;
  log.scrollTop = log.scrollHeight;
}

function showItem(item) {
  openPreview(item);
  $("graphics-preview-title").scrollIntoView({ block: "nearest" });
}

function syncSelection() {
  for (const button of list.querySelectorAll(".graphics-open-item")) {
    button.setAttribute("aria-pressed", String(button.dataset.id === selected?.id));
  }
}

function updateRevealControls() {
  folder.disabled = revealing;
  for (const button of list.querySelectorAll(".graphics-reveal-item")) {
    button.disabled = revealing;
  }
}

async function reveal(payload) {
  if (revealing) return;
  revealError.hidden = true;
  revealing = true;
  updateRevealControls();
  try {
    await graphicsApi("reveal", payload);
  } catch (error) {
    revealError.textContent = error.message;
    revealError.hidden = false;
  } finally {
    revealing = false;
    updateRevealControls();
  }
}

function renderLibrary() {
  items.sort((a, b) => b.date.localeCompare(a.date) || b.version - a.version);
  const filtered = items.filter(item => !filter.value || item.kind === filter.value);
  const seen = new Set();
  const rows = filtered.map(item => {
    const key = item.kind + "/" + item.selling_point;
    const latest = !seen.has(key);
    seen.add(key);
    const entry = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "graphics-open-item";
    button.dataset.id = item.id;
    const label = document.createElement("span");
    label.className = "graphics-list-title";
    label.textContent = itemName(item);
    const version = document.createElement("small");
    version.textContent = itemVersion(item);
    label.append(version);
    const badge = document.createElement("span");
    badge.className = latest ? "badge ready" : "badge";
    badge.textContent = latest ? "最新版本" : "历史版本";
    button.append(label, badge);
    button.addEventListener("click", () => showItem(item));
    const revealButton = document.createElement("button");
    revealButton.type = "button";
    revealButton.className = "link graphics-reveal-item";
    revealButton.textContent = "在文件夹中显示";
    revealButton.setAttribute("aria-label", "在文件夹中显示 " + itemName(item) + " · " + itemVersion(item));
    revealButton.addEventListener("click", () => reveal({ id: item.id }));
    entry.append(button, revealButton);
    return entry;
  });
  list.replaceChildren(...rows);
  $("graphics-list-status").textContent = rows.length ? "" :
    (filter.value ? "这个类型还没有素材。" : "还没有生成的素材。");
  syncSelection();
  updateRevealControls();
}

async function openPreview(item) {
  previewRequest?.abort();
  if (imageUrl) URL.revokeObjectURL(imageUrl);
  imageUrl = null;
  previewFile = null;
  updateControls();
  preview.removeAttribute("src");
  delete previewStage.dataset.kind;
  preview.hidden = download.hidden = zoomControls.hidden = true;
  previewStage.tabIndex = -1;
  fitPreview();
  download.removeAttribute("href");
  selected = item;
  syncSelection();
  $("graphics-result").hidden = !item;
  if (!item) {
    placeholder("生成后在这里查看素材");
    return;
  }
  const name = itemName(item);
  const version = itemVersion(item);
  $("graphics-preview-name").textContent = name;
  $("graphics-preview-details").textContent = version;
  $("graphics-preview-path").textContent = item.path;
  placeholder("正在读取图片…");

  const request = new AbortController();
  previewRequest = request;
  try {
    const blob = await graphicsApi("image/" + encodeURIComponent(item.id), undefined, request.signal);
    if (request.signal.aborted) return;
    imageUrl = URL.createObjectURL(blob);
    preview.src = imageUrl;
    await preview.decode();
    if (request.signal.aborted) return;
    preview.alt = name + "，" + version;
    previewStage.dataset.kind = item.kind;
    $("graphics-preview-details").textContent =
      version + " · " + preview.naturalWidth + " × " + preview.naturalHeight;
    preview.hidden = false;
    zoomControls.hidden = false;
    previewStage.tabIndex = 0;
    renderViewport();
    placeholder("");
    download.href = imageUrl;
    download.download = item.path.split(/[\\/]/).at(-1);
    download.hidden = false;
    // 绑定预览时读取的原图。继续浏览其他素材不会改变已选的附件。
    previewFile = new File([blob], download.download, { type: "image/png" });
    updateControls();
  } catch (error) {
    if (!request.signal.aborted) {
      const message = error.name === "EncodingError" ? "无法打开这张图片。" : error.message;
      placeholder(message);
    }
  }
}

async function loadLibrary() {
  loading = true;
  updateControls();
  $("graphics-list-status").textContent = "正在读取本机素材…";
  try {
    const data = await graphicsApi("library");
    items = data.items;
    if (data.engines && typeof data.engines === "object") {
      engines = { codex: Boolean(data.engines.codex), gemini: Boolean(data.engines.gemini) };
    } else {
      engines = { codex: Boolean(data.available), gemini: Boolean(data.available) };
    }
    if (!engines[chosenEngine()]) {
      const fallback = Object.keys(engineLabels).find(name => engines[name]);
      if (fallback) selectEngine(fallback);
    }
    renderLibrary();
    if (!items.some(item => item.id === selected?.id)) await openPreview(items[0] || null);
  } catch (error) {
    $("graphics-list-status").textContent = error.message;
  } finally {
    loading = false;
    updateControls();
  }
}

async function encodePhoto(file) {
  if (file.size > maxReferenceBytes) throw new Error("请选择不超过 24 MB 的 JPG、PNG 或 WebP 照片。");
  let photo;
  try {
    photo = await createImageBitmap(file);
  } catch {
    throw new Error("无法读取照片，请选择 JPG、PNG 或 WebP 文件。");
  }
  try {
    if (photo.width * photo.height > maxReferencePixels) throw new Error("照片尺寸过大，请缩小后重试。");
    const canvas = document.createElement("canvas");
    const checkAlpha = file.type !== "image/jpeg";
    const context = canvas.getContext("2d", { willReadFrequently: checkAlpha });
    const render = maxSide => {
      const scale = Math.min(1, maxSide / Math.max(photo.width, photo.height));
      canvas.width = Math.max(1, Math.round(photo.width * scale));
      canvas.height = Math.max(1, Math.round(photo.height * scale));
      context.drawImage(photo, 0, 0, canvas.width, canvas.height);
    };
    let maxSide = 1600;
    render(maxSide);
    let mime = "image/jpeg";
    if (checkAlpha) {
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
      for (let alpha = 3; alpha < pixels.length; alpha += 4) {
        if (pixels[alpha] < 255) {
          mime = "image/png";
          break;
        }
      }
    }
    const cap = 1_500_000;
    let image = canvas.toDataURL(mime, .89);
    if (mime === "image/jpeg" && image.length > cap) image = canvas.toDataURL(mime, .74);
    while (image.length > cap && maxSide > 320) {
      maxSide = Math.floor(maxSide * Math.min(.82, Math.sqrt(cap / image.length) * .93));
      render(maxSide);
      image = canvas.toDataURL(mime, .82);
    }
    if (image.length > cap) throw new Error("照片压缩后仍然过大，请缩小后重试。");
    return image;
  } finally {
    photo.close();
  }
}

function draftChanged() {
  errorNotice();
  updateControls();
}

function setReference(file, url) {
  pendingPhoto = null;
  if (attachedFile) URL.revokeObjectURL(referenceThumb.src);
  attachedFile = file;
  referenceThumb.hidden = !file;
  if (file) referenceThumb.src = url || URL.createObjectURL(file);
  else referenceThumb.removeAttribute("src");
  draftChanged();
}

async function addReference(files) {
  if (sending || !files.length) return;
  if (files.length !== 1) return errorNotice("每次只能添加一张参考图，请只选一张。");
  const file = files[0];
  const supported = file.type ? /^image\/(jpeg|png|webp)$/i.test(file.type) : /\.(jpe?g|png|webp)$/i.test(file.name);
  if (!supported) return errorNotice("请使用 JPG、PNG 或 WebP 图片。");
  if (file.size > maxReferenceBytes) return errorNotice("参考图不能超过 24 MB，请缩小后重试。");

  // 先在本机检查新图。若用户又换图或清空草稿，丢弃过期的读取结果。
  const photo = new Image();
  pendingPhoto = photo;
  draftChanged();
  photo.src = URL.createObjectURL(file);
  try {
    await photo.decode();
    if (pendingPhoto !== photo) return;
    if (photo.naturalWidth * photo.naturalHeight > maxReferencePixels) {
      return errorNotice("参考图尺寸过大，请缩小后重试。");
    }
    setReference(file, photo.src);
  } catch {
    if (pendingPhoto === photo) errorNotice("无法读取参考图，请换一张图片重试。");
  } finally {
    if (referenceThumb.src !== photo.src) URL.revokeObjectURL(photo.src);
    if (pendingPhoto === photo) {
      pendingPhoto = null;
      updateControls();
    }
  }
}

function transferFiles(data) {
  if (data?.files?.length) return Array.from(data.files);
  return Array.from(data?.items || []).filter(item => item.kind === "file")
    .map(item => item.getAsFile()).filter(Boolean);
}

// 只处理实际文件，保留制作要求里的文字粘贴和文字拖动。
document.addEventListener("paste", event => {
  const files = transferFiles(event.clipboardData);
  if (!files.length) return;
  event.preventDefault();
  addReference(files);
});
document.addEventListener("dragover", event => {
  if (!event.dataTransfer?.types.includes("Files")) return;
  event.preventDefault();
  const inside = !sending && composer.contains(event.target);
  event.dataTransfer.dropEffect = inside ? "copy" : "none";
  composer.classList.toggle("is-dragging-file", inside);
});
composer.addEventListener("dragleave", event => {
  if (!composer.contains(event.relatedTarget)) composer.classList.remove("is-dragging-file");
});
document.addEventListener("drop", event => {
  composer.classList.remove("is-dragging-file");
  const files = transferFiles(event.dataTransfer);
  if (!files.length) return;
  event.preventDefault();
  if (composer.contains(event.target)) addReference(files);
});

message.addEventListener("input", draftChanged);
reference.addEventListener("change", () => {
  addReference(reference.files);
  reference.value = "";
});
reuse.addEventListener("click", () => {
  if (sending || !previewFile || attachedFile === previewFile) return;
  if (attachedFile && !confirm("用当前预览替换已选的参考图吗？")) return;
  setReference(previewFile);
  message.focus();
});
$("graphics-kinds").addEventListener("change", () => {
  renderConversation();
  draftChanged();
});
$("graphics-engines").addEventListener("change", () => {
  try { localStorage.setItem(engineStorageKey, chosenEngine()); } catch { /* 仅在当前页面生效。 */ }
  draftChanged();
});
reset.addEventListener("click", () => {
  conversations[chosenKind()] = { turns: [] };
  message.value = "";
  renderConversation();
  setReference(null);
  message.focus();
});
$("graphics-clear-reference").addEventListener("click", () => {
  setReference(null);
  reference.focus();
});

filter.addEventListener("change", renderLibrary);
refresh.addEventListener("click", loadLibrary);
folder.addEventListener("click", () => reveal({}));
$("graphics-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (send.disabled) return;
  const kind = chosenKind();
  const engine = chosenEngine();
  const conversation = conversations[kind];
  const file = attachedFile;
  const text = message.value.trim() || "我补充了一张参考图。";
  const payload = { kind, engine, message: text };
  if (conversation.id) payload.conversation = conversation.id;

  errorNotice();
  sending = true;
  updateControls();
  const user = { fromUser: true, text, fileName: file?.name };
  const pending = appendTurn(user);
  try {
    if (file) payload.reference = await encodePhoto(file);
    const result = await graphicsApi("chat", payload);
    conversation.id = result.conversation;
    const assistant = { text: result.message, item: result.item, engine: result.engine || engine };
    conversation.turns.push(user, assistant);
    appendTurn(assistant);
    message.value = "";
    setReference(null);
    if (result.item) {
      const { item } = result;
      items = [item, ...items.filter(old => old.id !== item.id)];
      if (filter.value && filter.value !== item.kind) filter.value = item.kind;
      renderLibrary();
      await openPreview(item);
    }
  } catch (error) {
    pending.remove();
    log.hidden = !conversation.turns.length;
    errorNotice(error.message);
  } finally {
    sending = false;
    updateControls();
  }
});

renderConversation();
loadLibrary();
