"use strict";

const $ = id => document.getElementById(id);
const text = (id, value) => { $(id).textContent = value; };
const show = (id, visible) => { $(id).hidden = !visible; };
const make = (tag, value = "", className = "") => {
  const element = document.createElement(tag);
  element.textContent = value;
  element.className = className;
  return element;
};
const hourFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const shanghaiMonth = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit" });
const refreshFormat = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const editor = $("schedule-editor");
const monthInput = $("schedule-month");
const calendarGrid = $("schedule-calendar");
const shiftDialog = $("schedule-shift-dialog");
const chatLog = $("schedule-chat-log");
const composer = $("schedule-chat-message");
const defaultChatPlaceholder = composer.placeholder;
const mic = $("schedule-mic");
const BrowserSpeech = window.SpeechRecognition || window.webkitSpeechRecognition;
const browserVoiceAvailable = typeof BrowserSpeech === "function" && "processLocally" in BrowserSpeech.prototype;
const audioFormats = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
const maxAudioBytes = 5 * 1024 * 1024;
const maxAudioMillis = 44_000;
const monthPattern = /^20\d{2}-(?:0[1-9]|1[0-2])$/;
const datePattern = /^20\d{2}-\d{2}-(?:0[1-9]|[12]\d|3[01])$/;
const todayParts = Object.fromEntries(shanghaiMonth.formatToParts(new Date()).map(part => [part.type, part.value]));
const currentMonth = `${todayParts.year}-${todayParts.month}`;
const query = new URLSearchParams(window.location.search);
const requestedDate = query.get("date") || "";
const shiftStates = {
  matched: "已播 · 已匹配实播", upcoming: "未播 · 未到排班时间", in_progress: "排班时段内",
  refresh_needed: "待刷新飞书", pending_actual: "未播 · 飞书暂无登记", needs_check: "归属待核对",
};
const calendarStates = {
  matched: "已播", upcoming: "未播", pending_actual: "未播",
  in_progress: "时段内", refresh_needed: "待刷新", needs_check: "待核对",
};
const actualStates = {
  matched: "已匹配", unplanned: "计划外", ambiguous: "多个候选班次",
  outside_time: "时段不符", excluded: "未计入工时",
};

let view = null;
let busy = "";
let dirty = false;
let retryMonth = "";
let selectedDate = "";
let reconcileDate = "";
let pendingJump = inMonth(requestedDate, requestedDate.slice(0, 7))
  ? { date: requestedDate, shift: query.get("shift"), actual: query.get("actual") } : null;
let changedDates = new Set();
let undoToken = "";
let undoSource = "";
let activeShift = null;
let activeActual = null;
let chatHistory = [];
const messageDrafts = new Map();
let voiceSession = null;

const hours = seconds => Number.isFinite(seconds) ? hourFormat.format(seconds / 3600) : "—";
function exactDuration(element, seconds) {
  if (!Number.isFinite(seconds)) return;
  element.title = `${Math.floor(seconds / 3600)} 小时 ${Math.floor(seconds / 60) % 60} 分 ${seconds % 60} 秒`;
}

function refreshTime(timestamp) {
  const date = new Date(timestamp);
  if (Number.isNaN(date.valueOf())) return timestamp;
  const fields = Object.fromEntries(refreshFormat.formatToParts(date).map(part => [part.type, part.value]));
  return `${fields.year}年${fields.month}月${fields.day}日 ${fields.hour}:${fields.minute}`;
}

function monthOffset(month, offset) {
  const [year, number] = month.split("-").map(Number);
  const index = year * 12 + number - 1 + offset;
  return `${String(Math.floor(index / 12)).padStart(4, "0")}-${String(index % 12 + 1).padStart(2, "0")}`;
}

function lastDate(month) {
  const date = new Date(`${month}-01T00:00:00Z`);
  date.setUTCMonth(date.getUTCMonth() + 1, 0);
  return date.toISOString().slice(0, 10);
}

function inMonth(date, month) {
  return monthPattern.test(month) && datePattern.test(date) && date.startsWith(`${month}-`) && date <= lastDate(month);
}

async function scheduleApi(action, body, contentType = "application/json", signal) {
  let response;
  try {
    response = await fetch(`/api/schedule/${action}`, {
      method: "POST",
      headers: { "X-Workbench": "local", "Content-Type": contentType },
      body: contentType === "application/json" ? JSON.stringify(body) : body,
      signal,
    });
  } catch {
    if (signal?.aborted) throw new Error("语音转写超时，请重试或直接输入文字。");
    throw new Error("无法连接本机工作台。请确认工作台仍在运行后再试。");
  }
  const data = await response.json().catch(() => null);
  if (signal?.aborted) throw new Error("语音转写超时，请重试或直接输入文字。");
  if (!response.ok || !data) {
    const error = new Error(data?.error || "未能完成操作，请稍后重试。");
    error.status = response.status;
    throw error;
  }
  return data;
}

function showError(message = "", month = "") {
  retryMonth = month;
  text("schedule-error", message);
  show("schedule-error-box", !!message);
  show("schedule-settings", message.includes("飞书设置"));
  show("schedule-reload", !!month);
}

function feedback(message = "") {
  text("schedule-feedback", message);
  show("schedule-feedback", !!message);
}

function calendarFeedback(message = "", isError = false, reload = false) {
  text("schedule-calendar-feedback", message);
  $("schedule-calendar-notice").classList.toggle("error", isError);
  show("schedule-calendar-notice", !!message);
  show("schedule-calendar-undo", !reload && undoSource === "calendar" && !!undoToken);
  show("schedule-calendar-reload", reload);
}

function shiftError(message = "", reload = false) {
  text("schedule-shift-error", message);
  show("schedule-shift-error", !!message);
  show("schedule-shift-reload", reload);
}

function reconcileNotice(message = "", isError = false, reload = false) {
  text("schedule-reconcile-status", isError ? "" : message);
  text("schedule-reconcile-error", isError ? message : "");
  show("schedule-reconcile-status", !!message && !isError);
  show("schedule-reconcile-error-box", !!message && isError);
  show("schedule-reconcile-reload", reload);
}

function actualSeconds(snapshot) {
  return snapshot.summary.reduce((sum, host) => sum + host.actual_seconds, 0);
}

function refreshSummary(previous, current) {
  if (!previous?.refreshed_at || previous.month !== current.month) {
    return `已更新排班日历和工时，本月计入 ${current.actual_count} 场直播。`;
  }
  const count = current.actual_count - previous.actual_count;
  const seconds = actualSeconds(current) - actualSeconds(previous);
  if (!count && !seconds) return "实播已刷新，场次和总时长均无变化。";
  const changes = [];
  if (count) changes.push(`场次${count > 0 ? "增加" : "减少"} ${Math.abs(count)} 场`);
  if (seconds) changes.push(`总时长${seconds > 0 ? "增加" : "减少"} ${durationLabel(Math.abs(seconds))}`);
  return `与上次刷新相比，${changes.join("，")}。`;
}

function renderSource() {
  const freshness = $("schedule-freshness");
  const refreshed = view?.refreshed_at;
  if (refreshed) {
    const time = make("time", refreshTime(refreshed));
    time.dateTime = refreshed;
    freshness.replaceChildren("最近刷新 ", time);
    text("schedule-snapshot-detail", `北京时间 · 计入 ${view.actual_count} 场直播 · 共 ${durationLabel(actualSeconds(view))}`);
  } else {
    freshness.textContent = view ? "尚未从飞书刷新" : "正在打开排班…";
    text("schedule-snapshot-detail", "刷新后显示累计实播和剩余工时。");
  }
  show("schedule-snapshot-detail", !!view);
}

function renderTargets(preserved = new Map()) {
  const monthlyHours = Number(lastDate(view.month).slice(-2)) * 24;
  const cards = view.summary.map(summary => {
    const { host, target_hours, actual_seconds, planned_seconds, remaining_seconds, unplanned_seconds } = summary;
    const card = make("article", "", "card schedule-host");
    const title = make("h3", host);
    const head = make("div", "", "schedule-host-head");
    head.append(title);
    const actual = make("div", "", "schedule-host-actual");
    const number = make("strong", hours(actual_seconds));
    exactDuration(number, actual_seconds);
    actual.append(number, make("span", "累计实播"));
    const progress = make("div", "", "schedule-progress");
    const progressFill = make("span");
    const planned = make("span", "", "schedule-progress-planned");
    if (target_hours > 0 && Number.isFinite(actual_seconds)) {
      const percent = actual_seconds / 3600 / target_hours * 100;
      const filled = Math.min(100, percent);
      progressFill.style.width = `${filled}%`;
      planned.style.width = `${Math.min(100 - filled, planned_seconds / 3600 / target_hours * 100)}%`;
      const rounded = Math.round(percent * 10) / 10;
      const ratio = make("span", percent > 999 ? "已达标" : `${percent < 100 ? Math.min(99.9, rounded) : rounded}%`, "schedule-completion");
      ratio.title = "累计实播占月度目标的比例";
      actual.append(ratio);
    } else {
      actual.append(make("span", Number.isFinite(actual_seconds) ? "无目标" : "待刷新", "schedule-no-ratio"));
    }
    progress.append(progressFill, planned);
    progress.setAttribute("aria-hidden", "true");

    const metrics = make("dl", "", "schedule-metrics");
    for (const [label, seconds] of [["剩余工时", remaining_seconds], ["后续排班", planned_seconds], ["尚需安排", unplanned_seconds]]) {
      const metric = make("div", "", "schedule-metric");
      const value = make("dd", hours(seconds));
      exactDuration(value, seconds);
      metric.append(make("dt", label), value);
      metrics.append(metric);
    }

    card.append(head, actual, progress, metrics);
    const existingTarget = preserved.get(host);
    if (existingTarget) {
      head.append(existingTarget);
      return card;
    }
    const targetLabel = make("label", "", "field schedule-target");
    const target = make("input");
    target.type = "number";
    target.step = "any";
    target.min = "0";
    target.max = monthlyHours;
    target.inputMode = "decimal";
    target.placeholder = "未设置";
    target.autocomplete = "off";
    target.dataset.host = host;
    target.setAttribute("aria-label", `${host}月度目标`);
    target.value = view.targets[host] ?? "";
    targetLabel.append(make("span", "月目标", "target-caption"), target);
    head.append(targetLabel);
    return card;
  });
  $("schedule-hosts").replaceChildren(...cards);
}

function timeInSeconds(value) {
  const [hours, minutes, seconds = 0] = value.split(":").map(Number);
  return hours * 3600 + minutes * 60 + seconds;
}

function dateLabel(date) {
  return `${Number(date.slice(5, 7))} 月 ${Number(date.slice(8, 10))} 日`;
}

function clockLabel(value) {
  return value.endsWith(":00") && value.length === 8 ? value.slice(0, 5) : value;
}

function durationLabel(seconds) {
  if (!Number.isFinite(seconds)) return "—";
  const parts = [[Math.floor(seconds / 3600), "小时"], [Math.floor(seconds / 60) % 60, "分"], [seconds % 60, "秒"]];
  return parts.filter(([value]) => value).map(([value, unit]) => `${value}${unit}`).join("") || "0秒";
}

function clockRange({ start, end, overnight }) {
  if (!start && !end) return "时段未登记";
  return `${start ? clockLabel(start) : "—"}–${end ? clockLabel(end) : "—"}${overnight ? "（次日下播）" : ""}`;
}

function plannedSeconds(shift) {
  return shift.planned_seconds ?? timeInSeconds(shift.end) - timeInSeconds(shift.start);
}

function sameShift(a, b) {
  return a.date === b.date && a.host === b.host && a.start === b.start && a.end === b.end;
}

function shiftMetrics(shift) {
  const metrics = make("dl", "", "schedule-session-metrics");
  const fields = [["计划时长", plannedSeconds(shift)], ["实播时长", shift.actual_seconds], ["计入工时", shift.credited_seconds]];
  for (const [label, seconds] of fields) {
    const metric = make("div");
    metric.append(make("dt", label), make("dd", durationLabel(seconds)));
    metrics.append(metric);
  }
  return metrics;
}

function openShift(shift, details, trigger, label) {
  if (busy || voiceSession || shiftDialog.open) return;
  activeShift = shift;
  activeActual = null;
  text("schedule-shift-title", "班次详情");
  text("schedule-shift-cancel", "取消");
  show("schedule-shift-delete", true);
  show("schedule-shift-metrics", true);
  text("schedule-shift-details", label);
  text("schedule-shift-state", shiftStates[details.state] || "暂无对账状态");
  $("schedule-shift-state").dataset.state = details.state || "";
  $("schedule-shift-metrics").replaceChildren(shiftMetrics(details));
  text("schedule-shift-note", shift.note || "");
  show("schedule-shift-note", !!shift.note);
  const records = (details.actuals || []).map(actual => actualRow(actual, false));
  if (!records.length) {
    const reason = {
      pending_actual: "截至上次刷新，没有匹配的飞书实播。若已开播，请核对登记后再刷新。",
      refresh_needed: "上次刷新未覆盖这个班次，请刷新飞书实播。",
      needs_check: "有实播记录需要确认归属，请查看当日对账。",
      in_progress: "班次还没结束，登记后刷新即可查看实播。",
    };
    records.push(make("p", reason[details.state] || "暂无关联实播记录。", "schedule-reconcile-empty"));
  }
  if (records.length && details.actuals?.length) {
    records.push(make("p", "删除班次只会移除计划，飞书实播和累计工时会保留。", "schedule-reconcile-empty"));
  }
  $("schedule-shift-actuals").replaceChildren(...records);
  shiftError();
  updateControls();
  trigger.focus({ preventScroll: true });
  shiftDialog.showModal();
}

function openActual(actual, trigger) {
  if (busy || voiceSession || shiftDialog.open) return;
  activeShift = null;
  activeActual = actual;
  text("schedule-shift-title", "实播详情");
  text("schedule-shift-cancel", "关闭");
  show("schedule-shift-delete", false);
  show("schedule-shift-metrics", false);
  $("schedule-shift-metrics").replaceChildren();
  text("schedule-shift-details", `${dateLabel(actual.date)} · ${actual.host} · 飞书实播`);
  text("schedule-shift-state", "已播");
  $("schedule-shift-state").dataset.state = "matched";
  show("schedule-shift-note", true);
  text("schedule-shift-note", actual.match === "unplanned"
    ? "这场实播没有对应的计划班次，已计入月度工时。"
    : "这场实播已计入工时，请在当日对账里确认对应班次。");
  $("schedule-shift-actuals").replaceChildren(actualRow(actual, false));
  shiftError();
  updateControls();
  trigger.focus({ preventScroll: true });
  shiftDialog.showModal();
}

// 日历只投影对账结果。实播没有对应计划时也显示，不据此补建可编辑的排班。
function calendarEvent({ shift, details, actual, start }, hostIndex) {
  const { date, host } = shift || actual;
  const records = actual ? [actual] : details.actuals || [];
  const played = records.length > 0;
  const state = played ? "matched" : details.state || "refresh_needed";
  const needsCheck = actual ? actual.match !== "unplanned" : details.state === "needs_check";
  const status = calendarStates[state] || "待核对";
  const seconds = played ? (actual ? actual.seconds : details.actual_seconds) : plannedSeconds(shift);
  const period = !start ? "" : timeInSeconds(start) < 43200 ? "上午" : timeInSeconds(start) < 64800 ? "下午" : "晚上";
  const label = shift && `${dateLabel(date)} · ${host} · 计划 ${clockRange(shift)}`;
  const description = [label || `${dateLabel(date)} · ${host}`, status];
  if (shift) description.push(`计划 ${durationLabel(plannedSeconds(shift))}`);
  if (played) description.push(`实播 ${records.map(clockRange).join("、")}，共 ${durationLabel(seconds)}`);
  if (actual?.match === "unplanned") description.push("计划外");
  if (needsCheck) description.push("归属待核对");
  if (state === "pending_actual") description.push("飞书暂无登记");
  if (shift?.note) description.push(shift.note);
  const event = make("button", "", `schedule-event schedule-event-${hostIndex % 4}`);
  event.type = "button";
  event.dataset.state = state;
  event.dataset.host = host;
  event.dataset.hostIndex = hostIndex % 4;
  event.dataset.status = needsCheck ? "待核对" : status;
  event.dataset.range = (played ? records : [shift]).map(clockRange).join("、");
  if (actual) event.dataset.actualKey = actual.key;
  else if (details.key) event.dataset.shiftKey = details.key;
  event.setAttribute("aria-haspopup", "dialog");
  event.setAttribute("aria-label", description.join("，"));
  event.title = event.getAttribute("aria-label");
  event.addEventListener("click", () => {
    const trigger = document.activeElement?.closest(".schedule-agenda-row") || event;
    if (actual) openActual(actual, trigger);
    else openShift(shift, details, trigger, label);
  });
  const eventHead = make("span", "", "schedule-event-head");
  eventHead.append(make("strong", host), make("span", status, "schedule-event-state"));
  event.append(eventHead);
  // 断播重开时逐段列时间，避免把中间的空档算成实播。
  for (const row of played ? records : [shift]) {
    const range = !row.start && !row.end ? "时段未登记" :
      `${row.start?.slice(0,5) || "—"}–${row.overnight ? "次日" : ""}${row.end?.slice(0,5) || "—"}`;
    event.append(make("span", range, "schedule-event-time"));
  }
  const meta = make("span", "", "schedule-event-meta");
  meta.append(make("span", records.length>1 ? `${records.length} 场` : period, "schedule-event-period"),
    make("span", durationLabel(seconds), "schedule-event-duration"));
  event.append(meta);
  if (played && needsCheck) event.append(make("span", "归属待核对", "schedule-event-check"));
  return event;
}

function renderCalendar() {
  const monthStart = new Date(`${view.month}-01T00:00:00Z`);
  const startColumn = (monthStart.getUTCDay() + 6) % 7;
  const monthLength = Number(lastDate(view.month).slice(-2));
  const gridLength = Math.ceil((startColumn + monthLength) / 7) * 7;
  const hosts = new Map(view.summary.map(({ host }, index) => [host, index]));
  const shiftsByDate = new Map();
  for (const shift of view.shifts) {
    if (!shiftsByDate.has(shift.date)) shiftsByDate.set(shift.date, []);
    shiftsByDate.get(shift.date).push(shift);
  }
  const cells = [];
  let unplayed = 0, unresolved = 0, missing = 0;
  for (let index = 0; index < gridLength; index += 1) {
    const day = index - startColumn + 1;
    const cell = make("div", "", "schedule-calendar-day");
    if (day < 1 || day > monthLength) {
      cell.classList.add("is-outside");
      cell.setAttribute("aria-hidden", "true");
    } else {
      const date = `${view.month}-${String(day).padStart(2, "0")}`;
      cell.dataset.date = date;
      cell.classList.toggle("is-changed", changedDates.has(date));
      const dateButton = make("button", String(day), "schedule-day-select");
      dateButton.type = "button";
      dateButton.dataset.selectDate = date;
      dateButton.setAttribute("aria-label", `${dateLabel(date)}${changedDates.has(date) ? "，已调整" : ""}`);
      if (date === view.today) dateButton.setAttribute("aria-current", "date");
      cell.append(dateButton);
      const ledger = view.reconciliation?.[date];
      const events = (shiftsByDate.get(date) || []).map(shift => {
        const details = ledger?.shifts.find(item => sameShift(item, shift)) || shift;
        if (!details.actuals?.length) {
          if (["upcoming","pending_actual"].includes(details.state)) unplayed++;
          else unresolved++;
          if (details.state === "pending_actual") missing++;
        }
        return {shift, details, start: details.actuals?.[0]?.start || shift.start};
      });
      for (const actual of ledger?.extras || []) {
        if (actual.match !== "excluded") events.push({actual, start: actual.start});
      }
      events.sort((a,b) => (a.start || "24").localeCompare(b.start || "24"));
      for (const entry of events) {
        cell.append(calendarEvent(entry, hosts.get((entry.shift || entry.actual).host) ?? 0));
      }
    }
    cells.push(cell);
  }
  text("schedule-calendar-month", `${view.month.slice(0, 4)} 年 ${Number(view.month.slice(5))} 月 · 计划 ${view.shifts.length} 班`);
  const counts = [view.refreshed_at ? `已播 ${view.actual_count} 场` : "待刷新飞书", `未播 ${unplayed} 班`];
  if (unresolved) counts.push(`待确认 ${unresolved} 班`);
  text("schedule-shift-count", counts.join(" · "));
  text("schedule-calendar-action-hint", missing ? `其中 ${missing} 班已结束，飞书暂无实播登记` : "已播显示实际时间，未播显示计划时间");
  show("schedule-calendar-action-hint", !!(view.shifts.length || view.actual_count));
  calendarGrid.replaceChildren(...cells);
  renderSelection();
}

function renderSelection() {
  for (const cell of calendarGrid.querySelectorAll("[data-date]")) {
    const selected = cell.dataset.date === selectedDate;
    cell.classList.toggle("is-selected", selected);
    cell.querySelector(".schedule-day-select").setAttribute("aria-pressed", String(selected));
  }
  text("schedule-chat-selection-label", selectedDate ? `已选 ${dateLabel(selectedDate)}` : "");
  show("schedule-chat-selection", !!selectedDate);
  composer.placeholder = selectedDate ? `例如，${view?.summary?.[0]?.host || "主播甲"}上午9-13` : defaultChatPlaceholder;
}

function selectDate(date) {
  selectedDate = date;
  renderSelection();
  if (date) selectReconcileDate(date);
}

function selectReconcileDate(date) {
  if (date === reconcileDate) return;
  reconcileDate = date;
  if ($("schedule-reconcile-reload").hidden) reconcileNotice();
  renderReconciliation();
  updateReconcileControls();
}

function reviewLink(actual) {
  const link = make("a", "打开复盘", "schedule-review-link");
  const params = actual.receipt_id ? { session: actual.receipt_id } : {
    actual: actual.key, date: actual.date, host: actual.host || "", start: actual.start || "",
  };
  link.href = `/review?${new URLSearchParams(params)}`;
  return link;
}

function reconcileForm(actual) {
  const form = make("form", "", "schedule-reconcile-form");
  const fields = make("fieldset");
  const select = make("select");
  select.required = true;
  select.setAttribute("aria-label", "实播归属");
  select.append(new Option("选择实播归属", ""));
  for (const candidate of actual.candidates) {
    select.append(new Option(`${candidate.host} ${clockRange(candidate)}`, candidate.key));
  }
  select.append(new Option("计划外", "unplanned"));
  if ([...select.options].some(option => option.value === actual.choice)) select.value = actual.choice;
  const confirm = make("button", "确认归属", "soft");
  confirm.type = "submit";
  const updateConfirm = () => { confirm.disabled = !select.value || select.value === actual.choice; };
  updateConfirm();
  select.addEventListener("change", updateConfirm);
  form.addEventListener("submit", event => {
    event.preventDefault();
    if (!confirm.disabled) reconcileRequest(actual.key, select.value);
  });
  fields.append(select, confirm);
  if (actual.choice != null) {
    const reset = make("button", "恢复自动匹配", "link");
    reset.type = "button";
    reset.addEventListener("click", () => reconcileRequest(actual.key, null));
    fields.append(reset);
  }
  form.append(fields);
  if (actual.match !== "matched") return form;
  const options = make("details", "", "schedule-reconcile-options");
  options.open = actual.choice != null;
  options.append(make("summary", "调整归属"), form);
  return options;
}

function actualRow(actual, editable = true) {
  const record = make("article", "", "schedule-actual");
  record.dataset.actualKey = actual.key;
  record.tabIndex = -1;
  const heading = `${actual.host || "主播未登记"} · ${clockRange(actual)}`;
  const label = actual.choice === "unplanned" ? "已确认计划外"
    : actual.match === "matched" && actual.choice ? "已人工归属" : actualStates[actual.match] || "待核对";
  record.setAttribute("aria-label", `${heading}，${label}`);
  const head = make("div", "", "schedule-session-head");
  const state = make("span", label, "schedule-state");
  state.dataset.state = actual.match;
  head.append(make("strong", heading), state);

  const meta = make("div", "", "schedule-actual-meta");
  const values = [actual.platform, `实播 ${durationLabel(actual.seconds)}`, `计入 ${durationLabel(actual.credited_seconds)}`];
  meta.append(make("p", values.filter(Boolean).join(" · ")), reviewLink(actual));
  record.append(head, meta);
  if (actual.reason) record.append(make("p", actual.reason, "schedule-actual-reason"));
  if (editable && actual.source === "feishu" && actual.match !== "excluded") record.append(reconcileForm(actual));
  return record;
}

function reconcileShift(shift) {
  const item = make("article", "", "schedule-reconcile-shift");
  const head = make("div", "", "schedule-session-head");
  const label = `${shift.host} · ${clockRange(shift)}`;
  const title = make("h3");
  const button = make("button", label, "link");
  button.type = "button";
  button.setAttribute("aria-haspopup", "dialog");
  button.addEventListener("click", () => {
    const plan = view.shifts.find(row => sameShift(row, shift)) || shift;
    openShift(plan, shift, button, `${dateLabel(shift.date)} · ${label}`);
  });
  title.append(button);
  const state = make("span", shiftStates[shift.state] || "暂无对账状态", "schedule-state");
  state.dataset.state = shift.state || "";
  head.append(title, state);
  item.append(head, shiftMetrics(shift));
  if (shift.actuals?.length) {
    const records = make("div", "", "schedule-actual-list");
    records.append(...shift.actuals.map(actual => actualRow(actual)));
    item.append(records);
  }
  return item;
}

function defaultReconcileDate() {
  if (inMonth(view.today, view.month)) return view.today;
  const dates = new Set(view.shifts.map(shift => shift.date));
  for (const [date, day] of Object.entries(view.reconciliation || {})) {
    if (day.shifts.length || day.extras.length) dates.add(date);
  }
  const ordered = [...dates].sort();
  return (view.month < view.today.slice(0, 7) ? ordered.at(-1) : ordered[0]) || `${view.month}-01`;
}

// 复用日历中的班次顺序、实播状态和详情入口，不再推算一次排班归属。
function renderAgenda() {
  const title = reconcileDate === view.today ? "今日" : dateLabel(reconcileDate);
  text("schedule-agenda-title", `${title}场次`);
  const day = calendarGrid.querySelector(`[data-date="${reconcileDate}"]`);
  const rows = [...day.querySelectorAll(".schedule-event")].map(event => {
    const { hostIndex, host, range, status, state } = event.dataset;
    const row = make("button", "", `schedule-agenda-row schedule-event-${hostIndex}`);
    row.type = "button";
    row.setAttribute("aria-label", event.getAttribute("aria-label"));
    row.setAttribute("aria-haspopup", "dialog");
    const badge = make("span", status, "schedule-state");
    badge.dataset.state = status === "待核对" ? "needs_check" : state;
    row.append(make("strong", host), make("span", range), badge);
    row.addEventListener("click", () => {
      row.focus({ preventScroll: true });
      event.click();
    });
    return row;
  });
  if (!rows.length) rows.push(make("p", view.refreshed_at ? "当天暂无排班或实播。" : "当天暂无排班。", "schedule-reconcile-empty"));
  $("schedule-agenda-list").replaceChildren(...rows);
}

function renderReconciliation() {
  const picker = $("schedule-reconcile-date");
  picker.min = `${view.month}-01`;
  picker.max = lastDate(view.month);
  picker.value = reconcileDate;
  show("schedule-reconcile-today", inMonth(view.today, view.month));
  renderAgenda();

  const day = view.reconciliation?.[reconcileDate];
  const shifts = day?.shifts || view.shifts.filter(shift => shift.date === reconcileDate);
  const extras = day?.extras || [];
  const count = shifts.reduce((sum, shift) => sum + (shift.actuals?.length || 0), extras.length);
  text("schedule-reconcile-summary", `${shifts.length} 个班次 · ${count} 条实播记录`);
  show("schedule-reconcile-summary", !!(shifts.length || count));
  const items = shifts.map(reconcileShift);
  if (extras.length) {
    const section = make("div", "", "schedule-reconcile-extras");
    const records = make("div", "", "schedule-actual-list");
    records.append(...extras.map(actual => actualRow(actual)));
    section.append(make("h3", "未归属班次的实播", "schedule-actual-heading"), records);
    items.push(section);
  }
  if (!items.length) {
    const message = view.refreshed_at ? "这一天暂无排班或实播记录。" : "这一天暂无排班。刷新飞书后可核对实播。";
    items.push(make("p", message, "schedule-reconcile-empty"));
  }
  $("schedule-reconcile-list").replaceChildren(...items);
}

function focusActual(key) {
  const records = $("schedule-reconcile-list").querySelectorAll("[data-actual-key]");
  const record = [...records].find(item => item.dataset.actualKey === key);
  record?.focus();
  return !!record;
}

function followReconcileLink() {
  if (!pendingJump || !inMonth(pendingJump.date, view.month)) return;
  const { shift, actual } = pendingJump;
  pendingJump = null;
  if (shift) {
    const event = [...calendarGrid.querySelectorAll("[data-shift-key]")].find(item => item.dataset.shiftKey === shift);
    if (event) {
      event.click();
      return;
    }
  }
  if (actual && focusActual(actual)) return;
  if (actual || shift) $("schedule-reconcile-title").focus();
}

function targetInputs() {
  return [...$("schedule-hosts").querySelectorAll("input[data-host]")];
}

function readTargets() {
  return Object.fromEntries(targetInputs()
    .map(input => [input.dataset.host, input.value === "" ? null : Number(input.value)]));
}

function draftTargetFields() {
  const targets = readTargets();
  return new Map(targetInputs()
    .filter(input => input.validity.badInput || targets[input.dataset.host] !== view.targets[input.dataset.host])
    .map(input => [input.dataset.host, input.closest(".schedule-target")]));
}

function render(preservedTargets) {
  monthInput.value = view.month;
  renderSource();
  renderTargets(preservedTargets);
  renderCalendar();
  renderReconciliation();
  text("schedule-workbook", view.exists ? `本机排班表 · ${view.path}` : "");
  show("schedule-workbook", view.exists && !!view.path);
  show("schedule-editor", true);
  show("schedule-planner", true);
  setDirty(!!preservedTargets.size);
}

function renderView(nextView, preserveDraft = false) {
  const monthChanged = view?.month !== nextView.month;
  const preservedTargets = preserveDraft && !monthChanged ? draftTargetFields() : new Map();
  if (monthChanged) {
    if (view) messageDrafts.set(view.month, composer.value);
    readyChat(nextView.month);
  }
  if (monthChanged || view.revision !== nextView.revision || view.refreshed_at !== nextView.refreshed_at) reconcileNotice();
  view = nextView;
  if (monthChanged) {
    reconcileDate = pendingJump && inMonth(pendingJump.date, view.month) ? pendingJump.date : defaultReconcileDate();
  }
  if (!canRecord() && !browserVoiceAvailable) micStatus("当前无法使用本地语音转写，可以直接输入排班指令。");
  render(preservedTargets);
}

function preventUnload(event) {
  event.preventDefault();
  event.returnValue = "";
}

function setDirty(value) {
  dirty = value;
  editor.classList.toggle("is-dirty", dirty);
  updateControls();
}

function targetsChanged() {
  return draftTargetFields().size > 0;
}

function edited() {
  setDirty(targetsChanged());
  feedback();
}

function updateReconcileControls() {
  const locked = !view || !!busy || !!voiceSession;
  const writeLocked = locked || !view?.refreshed_at || !$("schedule-reconcile-reload").hidden;
  $("schedule-reconcile-date").disabled = locked;
  $("schedule-reconcile-today").disabled = locked;
  $("schedule-reconcile-reload").disabled = locked;
  for (const fields of $("schedule-reconcile-list").querySelectorAll("fieldset")) fields.disabled = writeLocked;
  for (const button of $("schedule-reconcile-list").querySelectorAll("[aria-haspopup=dialog]")) button.disabled = locked;
}

function updateControls() {
  const locked = !!busy || !!voiceSession;
  const switchingLocked = locked || dirty;
  if (dirty || ["save", "refresh", "chat", "undo", "delete", "calendarUndo", "reconcile"].includes(busy)) window.addEventListener("beforeunload", preventUnload);
  else window.removeEventListener("beforeunload", preventUnload);
  const month = view?.month || monthInput.value || currentMonth;
  monthInput.disabled = switchingLocked;
  $("schedule-current").disabled = switchingLocked;
  show("schedule-current",month!==currentMonth);
  $("schedule-prev").disabled = switchingLocked || !monthPattern.test(monthOffset(month, -1));
  $("schedule-next").disabled = switchingLocked || !monthPattern.test(monthOffset(month, 1));
  $("schedule-refresh").disabled = switchingLocked || !view;
  $("schedule-reload").disabled = locked;
  $("schedule-edit-fields").disabled = locked || !view;
  $("schedule-save").disabled = locked || !view || !dirty;
  $("schedule-discard").disabled = locked;
  $("schedule-shift-cancel").disabled = locked;
  $("schedule-shift-delete").disabled = locked || !activeShift || !$("schedule-shift-reload").hidden;
  $("schedule-shift-reload").disabled = locked;
  $("schedule-shift-reconcile").disabled = locked;
  $("schedule-calendar-undo").disabled = locked || !undoToken;
  $("schedule-calendar-reload").disabled = locked;
  for (const button of calendarGrid.querySelectorAll(".schedule-event")) button.disabled = locked;
  for (const button of $("schedule-agenda-list").querySelectorAll("button")) button.disabled = locked;
  show("schedule-save-bar", dirty);
  show("schedule-discard", dirty);
  show("schedule-dirty-hint", dirty);
  $("schedule-refresh").querySelector("span").textContent = busy === "refresh" ? "正在读取飞书…" : "刷新飞书实播";
  text("schedule-save", busy === "save" ? "正在保存…" : "保存月度目标");
  text("schedule-shift-delete", busy === "delete" ? "正在删除…" : "删除班次");

  let status = view?.exists ? "本月排班已保存到本机。" : "保存月度目标或新增班次后会创建本月 Excel。";
  if (dirty) status = "月度目标有未保存的修改。";
  if (busy === "open") status = "正在打开月份…";
  text("schedule-edit-state", status);
  updateChatControls();
  updateReconcileControls();
}

async function request(action, body) {
  if (busy || voiceSession) return;
  const isReconcile = action === "reconcile";
  busy = action;
  showError();
  feedback();
  if (isReconcile) reconcileNotice("正在保存对账结果…");
  updateControls();
  let succeeded = false;
  try {
    const result = await scheduleApi(action, body);
    const previous = view;
    renderView(result, action !== "save" && dirty && view?.month === result.month);
    if (action === "save") feedback("月度目标已保存。");
    if (action === "refresh") feedback(refreshSummary(previous, view));
    if (isReconcile) reconcileNotice("对账结果已保存到本机。");
    succeeded = true;
  } catch (error) {
    if (isReconcile) {
      reconcileNotice(error.message, true, error.status === 409);
      $("schedule-reconcile-error").focus();
    } else {
      const reload = action === "open" || error.status === 409;
      const retained = action === "refresh" && view?.refreshed_at
        ? ` 仍显示 ${refreshTime(view.refreshed_at)} 刷新时的 ${view.actual_count} 场直播。` : "";
      showError(error.message + retained, reload ? body.month || view?.month || currentMonth : "");
      if (view) monthInput.value = view.month;
      else text("schedule-freshness", "排班尚未载入");
      $("schedule-error").focus();
    }
  } finally {
    busy = "";
    updateControls();
    if (dirty && view) setDirty(targetsChanged());
  }
  if (succeeded && action === "open") followReconcileLink();
  if (succeeded && isReconcile) focusActual(body.actual_key);
  return succeeded;
}

function reconcileRequest(key, choice) {
  if (!view?.refreshed_at || !$("schedule-reconcile-reload").hidden) return;
  request("reconcile", {
    month: view.month, revision: view.revision, refreshed_at: view.refreshed_at, actual_key: key, choice,
  });
}

function openMonth(month) {
  if (dirty || (month && !monthPattern.test(month))) return;
  request("open", month ? { month } : {});
}

function pickMonth() {
  if (!monthInput.disabled && monthPattern.test(monthInput.value) && monthInput.value!==view?.month)
    openMonth(monthInput.value);
}
monthInput.addEventListener("change",pickMonth);
$("schedule-month-form").addEventListener("submit", event => {
  event.preventDefault();
  pickMonth();
});
$("schedule-current").addEventListener("click", () => openMonth(currentMonth));
$("schedule-prev").addEventListener("click", () => openMonth(monthOffset(view?.month || currentMonth, -1)));
$("schedule-next").addEventListener("click", () => openMonth(monthOffset(view?.month || currentMonth, 1)));
$("schedule-refresh").addEventListener("click", () => {
  if (view && !dirty) request("refresh", { month: view.month, revision: view.revision });
});
$("schedule-reload").addEventListener("click", () => {
  request("open", { month: retryMonth });
});
$("schedule-discard").addEventListener("click", () => {
  renderTargets();
  setDirty(false);
  feedback("已撤销未保存的月度目标修改。");
  $("schedule-hosts").querySelector("input")?.focus();
});
editor.addEventListener("input", edited);
editor.addEventListener("change", edited);
editor.addEventListener("submit", event => {
  event.preventDefault();
  if (view && dirty) request("save", { month: view.month, revision: view.revision, targets: readTargets(), shifts: view.shifts });
});

function readyChat(month) {
  selectedDate = "";
  changedDates = new Set();
  undoToken = "";
  undoSource = "";
  chatHistory = [];
  composer.value = messageDrafts.get(month) || "";
  while (chatLog.lastElementChild.id !== "schedule-chat-empty") chatLog.lastElementChild.remove();
  show("schedule-chat-empty", true);
  show("schedule-chat-changes", false);
  show("schedule-undo", false);
  $("schedule-changed-dates").replaceChildren();
  chatError();
  calendarFeedback();
  micStatus();
}

function chatError(message = "", reload = false) {
  text("schedule-chat-error", message);
  show("schedule-chat-error-box", !!message);
  show("schedule-chat-reload", reload);
}

function appendTurn(role, message) {
  const turn = make("p", "", `schedule-chat-turn is-${role}`);
  turn.append(make("span", role === "user" ? "你：" : "排班助手：", "schedule-sr"), make("span", message));
  show("schedule-chat-empty", false);
  chatLog.append(turn);
  chatLog.scrollTop = chatLog.scrollHeight;
  chatHistory = [...chatHistory, { role, text: message.slice(0, composer.maxLength) }].slice(-8);
}

function renderChanges(dates, token, isUndo) {
  changedDates = new Set(dates);
  undoToken = token;
  undoSource = token ? "chat" : "";
  calendarFeedback();
  text("schedule-chat-change-title", isUndo ? "已撤销排班调整" : "本次改动");
  const buttons = [...changedDates].sort().map(date => {
    const button = make("button", dateLabel(date), "schedule-changed-date");
    button.type = "button";
    button.dataset.focusDate = date;
    return button;
  });
  $("schedule-changed-dates").replaceChildren(...buttons);
  show("schedule-chat-changes", !!dates.length || !!token);
  show("schedule-undo", !!undoToken);
}

function updateChatControls() {
  const requesting = busy === "chat" || busy === "undo";
  const locked = !view || !!busy || !!voiceSession;
  calendarGrid.setAttribute("aria-busy", String(requesting || ["delete","calendarUndo","refresh","reconcile"].includes(busy)));
  composer.readOnly = locked;
  $("schedule-chat-send").disabled = locked || !composer.value.trim();
  $("schedule-chat-clear-date").disabled = locked;
  $("schedule-undo").disabled = locked || undoSource !== "chat";
  $("schedule-chat-reload").disabled = locked;
  show("schedule-chat-target-status", dirty);
  mic.disabled = !view || !!busy || voiceSession?.phase === "processing" || (!canRecord() && !browserVoiceAvailable);
  mic.setAttribute("aria-pressed", String(voiceSession?.phase === "listening"));
  mic.querySelector("span").textContent = { starting: "取消录音", listening: "结束录音", processing: "转文字中…" }[voiceSession?.phase] || "语音";
  text("schedule-chat-request", busy === "undo" ? "正在撤销排班…" : "正在处理你的排班指令…");
  show("schedule-chat-request", requesting);
}

async function chatRequest(action) {
  if (!view || busy || voiceSession) return;
  const isUndo = action === "undo";
  const message = composer.value.trim();
  if (isUndo ? undoSource !== "chat" : !message || message.length > composer.maxLength) return;
  const body = { month: view.month, revision: view.revision };
  if (isUndo) body.undo_token = undoToken;
  else {
    body.message = message;
    if (selectedDate) body.selection = selectedDate;
    if (chatHistory.length) body.history = chatHistory;
  }

  busy = action;
  chatError();
  updateControls();
  try {
    const result = await scheduleApi(action, body);
    if (!result.view || !["updated", "clarify", "info"].includes(result.kind) || typeof result.message !== "string") {
      throw new Error("排班助手没有返回可读结果，请重新读取本月后再试。");
    }
    if (!isUndo) {
      appendTurn("user", message);
      composer.value = "";
    }
    appendTurn("assistant", result.message);
    if (result.kind === "updated") renderChanges(result.changed_dates || [], isUndo ? "" : result.undo_token || "", isUndo);
    renderView(result.view, dirty);
  } catch (error) {
    chatError(error.message, error.status === 409);
  } finally {
    busy = "";
    updateControls();
    if (dirty) setDirty(targetsChanged());
    if (!isUndo || !undoToken) composer.focus({ preventScroll: true });
  }
}

async function calendarRequest(action) {
  if (!view || busy || voiceSession) return;
  const isUndo = action === "undo";
  if (isUndo ? undoSource !== "calendar" : !shiftDialog.open || !activeShift) return;
  const body = { month: view.month, revision: view.revision };
  if (isUndo) {
    body.undo_token = undoToken;
    calendarFeedback("正在撤销删除…");
  } else {
    const { date, host, start, end } = activeShift;
    body.shift = { date, host, start, end };
    shiftError();
  }

  busy = isUndo ? "calendarUndo" : "delete";
  updateControls();
  let focusTarget;
  try {
    const result = await scheduleApi(action, body);
    if (result.kind !== "updated" || !result.view || typeof result.message !== "string" || !Array.isArray(result.changed_dates)) {
      throw new Error("无法确认排班结果，请重新读取本月。", { cause: "reload" });
    }
    changedDates = new Set(result.changed_dates);
    undoToken = isUndo ? "" : result.undo_token || "";
    undoSource = undoToken ? "calendar" : "";
    show("schedule-chat-changes", false);
    show("schedule-undo", false);
    calendarFeedback(result.message);
    renderView(result.view, dirty);
    if (!isUndo) shiftDialog.close();
    focusTarget = undoToken ? $("schedule-calendar-undo") : $("schedule-calendar-feedback");
  } catch (error) {
    const reload = error.status === 409 || error.cause === "reload";
    if (isUndo) {
      calendarFeedback(error.message, true, reload);
      focusTarget = $("schedule-calendar-feedback");
    } else {
      shiftError(error.message, reload);
      focusTarget = $("schedule-shift-error");
    }
  } finally {
    busy = "";
    updateControls();
    focusTarget?.focus();
  }
}

function canRecord() {
  if (!view?.voice_available || !navigator.mediaDevices?.getUserMedia || typeof MediaRecorder !== "function") return "";
  return audioFormats.find(format => MediaRecorder.isTypeSupported(format)) || "";
}

function micStatus(message = "", isError = false) {
  const status = $("schedule-mic-status");
  status.textContent = message;
  status.classList.toggle("is-error", isError);
  status.hidden = !message;
}

function appendVoiceTranscript(transcript) {
  const value = transcript.trim();
  if (!value) {
    micStatus("没有听清排班指令，请再说一次。", true);
    return;
  }
  const combined = composer.value.trimEnd() ? `${composer.value.trimEnd()}\n${value}` : value;
  if (combined.length > composer.maxLength) {
    micStatus("输入框装不下这段转写，请先缩短现有指令。", true);
    return;
  }
  composer.value = combined;
  micStatus("已填入语音转写，可以检查后发送。");
  updateChatControls();
  composer.focus({ preventScroll: true });
  composer.setSelectionRange(combined.length, combined.length);
}

function finishVoice(session, error = "", transcript = "") {
  if (voiceSession !== session) return;
  voiceSession = null;
  updateControls();
  if (error) micStatus(error, true);
  else appendVoiceTranscript(transcript);
}

function voiceProcessing(session) {
  session.phase = "processing";
  micStatus("正在将语音转成文字…");
  updateControls();
}

async function recordVoice(session, format) {
  let stream;
  let timer;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (voiceSession !== session) {
      stream.getTracks().forEach(track => track.stop());
      return;
    }
    const recorder = new MediaRecorder(stream, { mimeType: format, audioBitsPerSecond: 64000 });
    const chunks = [];
    recorder.ondataavailable = event => {
      if (event.data.size) chunks.push(event.data);
    };
    recorder.onerror = () => {
      clearTimeout(timer);
      stream.getTracks().forEach(track => track.stop());
      finishVoice(session, "录音中断，请重试或直接输入文字。");
    };
    recorder.onstop = async () => {
      clearTimeout(timer);
      stream.getTracks().forEach(track => track.stop());
      if (voiceSession !== session) return;
      voiceProcessing(session);
      const mimeType = (recorder.mimeType || format).split(";")[0];
      const clip = new Blob(chunks, { type: mimeType });
      if (!clip.size || clip.size > maxAudioBytes) {
        finishVoice(session, clip.size ? "这段录音太大，请分成更短的句子。" : "没有录到声音，请重试。");
        return;
      }
      const controller = new AbortController();
      const transcriptionTimer = setTimeout(() => controller.abort(), 55_000);
      try {
        const result = await scheduleApi("voice", clip, mimeType, controller.signal);
        finishVoice(session, "", typeof result.text === "string" ? result.text : "");
      } catch (error) {
        finishVoice(session, error.message);
      } finally {
        clearTimeout(transcriptionTimer);
      }
    };
    session.stop = () => {
      if (recorder.state !== "inactive") recorder.stop();
    };
    recorder.start();
    timer = setTimeout(() => stopVoice(session), maxAudioMillis);
    session.phase = "listening";
    micStatus("正在录音，再点一次结束，最多 44 秒。");
    updateControls();
  } catch (error) {
    stream?.getTracks().forEach(track => track.stop());
    finishVoice(session, error.name === "NotAllowedError" ? "请允许麦克风访问，或直接输入文字。" : "无法打开麦克风，请检查设备或直接输入文字。");
  }
}

function recognizeVoice(session) {
  let transcript = "";
  let timer;
  let endTimer;
  const complete = (error = "") => {
    clearTimeout(timer);
    clearTimeout(endTimer);
    finishVoice(session, error, transcript);
  };
  try {
    const recognition = new BrowserSpeech();
    recognition.lang = "zh-CN";
    recognition.processLocally = true;
    recognition.onresult = event => {
      transcript = Array.from(event.results, result => result[0].transcript).join(" ");
    };
    recognition.onerror = event => {
      const errors = {
        "no-speech": "没有听清排班指令，请再说一次。",
        "not-allowed": "请允许麦克风访问，或直接输入文字。",
        "service-not-allowed": "浏览器本地语音识别不可用，可以直接输入文字。",
        "language-not-supported": "浏览器的本地中文语音资源未就绪，可以直接输入文字。",
        "audio-capture": "找不到麦克风，请检查设备或直接输入文字。",
      };
      complete(errors[event.error] || "语音识别中断，请重试或直接输入文字。");
    };
    recognition.onend = () => complete();
    session.stop = () => {
      clearTimeout(timer);
      endTimer = setTimeout(() => {
        complete("本地语音识别超时，请重试或直接输入文字。");
        recognition.abort();
      }, 8_000);
      try {
        recognition.stop();
      } catch {
        complete("语音结束异常，请重试或直接输入文字。");
      }
    };
    recognition.start();
    timer = setTimeout(() => stopVoice(session), maxAudioMillis);
    session.phase = "listening";
    micStatus("正在使用浏览器本地语音识别，再点一次结束。");
    updateControls();
  } catch {
    complete("无法启动语音识别，可以直接输入文字。");
  }
}

function stopVoice(session) {
  if (voiceSession !== session || session.phase !== "listening") return;
  voiceProcessing(session);
  try {
    session.stop();
  } catch {
    finishVoice(session, "语音结束异常，请重试或直接输入文字。");
  }
}

mic.addEventListener("click", () => {
  if (voiceSession?.phase === "starting") {
    voiceSession = null;
    micStatus("已取消录音。");
    updateControls();
  } else if (voiceSession) {
    stopVoice(voiceSession);
  } else {
    const format = canRecord();
    if (!format && !browserVoiceAvailable) return;
    const session = { phase: "starting" };
    voiceSession = session;
    micStatus("正在打开麦克风…");
    updateControls();
    if (format) void recordVoice(session, format);
    else recognizeVoice(session);
  }
});

calendarGrid.addEventListener("click", event => {
  if (event.target.closest(".schedule-event") || busy) return;
  const date = event.target.closest("[data-select-date]")?.dataset.selectDate || event.target.closest("[data-date]")?.dataset.date;
  if (date) selectDate(date);
});
$("schedule-reconcile-date").addEventListener("change", event => {
  const picker = event.currentTarget;
  if (view && inMonth(picker.value, view.month)) selectReconcileDate(picker.value);
  else picker.value = reconcileDate;
});
$("schedule-reconcile-today").addEventListener("click", () => selectReconcileDate(view.today));
$("schedule-reconcile-reload").addEventListener("click", async () => {
  if (await request("open", { month: view.month })) {
    reconcileNotice("已重新读取本月对账。");
    updateReconcileControls();
    $("schedule-reconcile-title").focus();
  }
});
$("schedule-changed-dates").addEventListener("click", event => {
  if (busy) return;
  const date = event.target.closest("[data-focus-date]")?.dataset.focusDate;
  if (!date) return;
  selectDate(date);
  calendarGrid.querySelector(`.schedule-day-select[data-select-date="${date}"]`)?.focus();
});
$("schedule-chat-clear-date").addEventListener("click", () => {
  selectDate("");
  composer.focus({ preventScroll: true });
});
$("schedule-chat-form").addEventListener("submit", event => {
  event.preventDefault();
  chatRequest("chat");
});
$("schedule-undo").addEventListener("click", () => chatRequest("undo"));
$("schedule-calendar-undo").addEventListener("click", () => calendarRequest("undo"));
$("schedule-shift-delete").addEventListener("click", () => calendarRequest("delete"));
$("schedule-shift-cancel").addEventListener("click", () => shiftDialog.close());
$("schedule-shift-reconcile").addEventListener("click", () => {
  const current = activeShift || activeActual;
  if (!current) return;
  selectReconcileDate(current.date);
  shiftDialog.close();
  if (!current.key || !focusActual(current.key)) $("schedule-reconcile-title").focus();
});
shiftDialog.addEventListener("cancel", event => {
  if (busy === "delete") event.preventDefault();
});
shiftDialog.addEventListener("close", () => {
  if (!shiftDialog.open) activeShift = activeActual = null;
});
$("schedule-shift-reload").addEventListener("click", async () => {
  const date = activeShift.date;
  shiftDialog.close();
  await request("open", { month: view.month });
  if ($("schedule-error-box").hidden) calendarGrid.querySelector(`.schedule-day-select[data-select-date="${date}"]`)?.focus();
});
$("schedule-calendar-reload").addEventListener("click", async () => {
  await request("open", { month: view.month });
  if ($("schedule-error-box").hidden) {
    calendarFeedback("已重新读取本月排班。");
    $("schedule-calendar-feedback").focus();
  }
});
$("schedule-chat-reload").addEventListener("click", async () => {
  await request("open", { month: view.month });
  if ($("schedule-error-box").hidden) chatError();
});
composer.addEventListener("input", updateChatControls);

const requestedMonth = pendingJump?.date.slice(0, 7);
monthInput.value = requestedMonth || currentMonth;
openMonth(requestedMonth);
