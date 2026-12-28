"use strict";

const $ = id => document.getElementById(id);
const refresh = $("today-refresh");
const error = $("today-error");
const board = $("today-tasks");
let priorityOrder = false;
const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "long", day: "numeric", weekday: "long",
});
const updateFormat = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "numeric", day: "numeric",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});
const sourceLabels = { live: "已读取飞书实播", cached: "使用本机实播缓存", unavailable: "实播数据暂不可用" };
const shiftStates = {
  needs_check: ["归属待核对", "warn", 0],
  pending_actual: ["待核对实播", "warn", 1],
  refresh_needed: ["待刷新实播", "warn", 2],
  in_progress: ["排班时段内", "", 4],
  upcoming: ["待开播", "", 5],
  matched: ["已匹配", "ready", 6],
};
const actualStates = {
  ambiguous: ["匹配冲突", "warn", 0],
  outside_time: ["时段不符", "warn", 0],
  excluded: ["未计入工时", "warn", 1],
  unplanned: ["计划外实播", "warn", 3],
};

function make(tag, value = "", css) {
  const element = document.createElement(tag);
  element.textContent = value;
  if (css) element.className = css;
  return element;
}

function badge(label, tone) {
  return make("span", label, tone ? "badge " + tone : "badge");
}

function clock(value = "") {
  const fields = (value || "").match(/(?:^|[T ])(\d{1,2}):(\d{2})(?::(\d{2}))?/);
  return fields ? [fields[1].padStart(2, "0"), fields[2], fields[3] || "00"].join(":") : "";
}

function timeRange(item) {
  const start = clock(item.start).replace(/:00$/, "");
  const end = clock(item.end).replace(/:00$/, "");
  if (!start && !end) return "时间待补";
  return (start || "待补") + " – " + (end && item.overnight ? "次日 " : "") + (end || "待补");
}

function duration(seconds) {
  if (!Number.isFinite(seconds)) return "—";
  const round = Math.round(seconds);
  return [Math.floor(round / 3600), Math.floor(round / 60) % 60, round % 60]
    .map(part => String(part).padStart(2, "0")).join(":");
}

function linkTo(label, path, parameters, css = "link") {
  const link = make("a", label, css);
  link.href = path + "?" + new URLSearchParams(parameters);
  return link;
}

function fact(label, value, detail) {
  const node = make("div", "", "today-fact");
  const description = make("dd", value);
  if (detail) description.append(make("span", detail, "today-fact-detail"));
  node.append(make("dt", label), description);
  return node;
}

function taskHead(title, state, actions, heading = "h3") {
  const head = make("div", "", "today-task-head");
  const identity = make("div", "", "today-task-identity");
  identity.append(make(heading, title), badge(state[0], state[1]));
  head.append(identity, actions);
  return head;
}

function reviewAction(item, css) {
  if (item.review_id) return linkTo("查看复盘", "/review", { id: item.review_id }, css);
  const parameters = item.receipt_id ? { session: item.receipt_id } :
    { actual: item.key, date: item.date, host: item.host || "", start: clock(item.start) };
  return linkTo("写复盘", "/review", parameters, css);
}

function actualActions(item) {
  const actions = make("div", "", "today-actions");
  const onFeishu = item.source === "feishu";
  const needsCheck = onFeishu && ["ambiguous", "outside_time", "excluded"].includes(item.match);
  if (onFeishu) {
    actions.append(linkTo(needsCheck ? "核对实播" : "查看实播", "/schedule",
      { date: item.date, actual: item.key }, needsCheck ? "today-action" : "link"));
  }
  if (item.receipt_id) actions.append(linkTo("查看登记", "/", { draft: item.receipt_id }));
  actions.append(reviewAction(item, needsCheck ? "link" : "today-action"));
  return actions;
}

function awaitingCredit(item) {
  return item.source === "receipt" && !Number.isFinite(item.credited_seconds);
}

function creditedDuration(seconds, pending) {
  if (Number.isFinite(seconds)) return duration(seconds);
  return pending ? "待飞书核定" : "—";
}

function actualDetails(item, showDurations) {
  const details = [item.platform || "平台待补"];
  if (item.source === "receipt") details.push("本机已登记");
  if (item.match === "matched" && item.choice) details.push("已人工归属");
  if (showDurations) {
    details.push("实播 " + duration(item.seconds), "计入 " + creditedDuration(item.credited_seconds, awaitingCredit(item)));
  }
  if (item.reason) details.push(item.reason);
  return details.join(" · ");
}

function actualEntry(item, showDurations) {
  const entry = make("li", "", "today-entry");
  entry.dataset.actualKey = item.key;
  const detail = make("div", "", "today-entry-copy");
  detail.append(
    make("strong", timeRange(item), "today-clock"),
    make("small", actualDetails(item, showDurations)),
  );
  entry.append(detail, actualActions(item));
  return entry;
}

function draftTask(item, day, attached = false) {
  const row = make("li", "", attached ? "today-draft-entry" : "card today-task");
  row.dataset.draftId = item.id;
  const reconcile = item.state === "pending";
  const action = linkTo(reconcile ? "核实登记" : "继续登记", "/", { draft: item.id }, "today-action");
  const platform = item.platform || "平台待补";
  const details = [clock(item.start) || "开播时间待补"];
  if (item.date !== day) details.unshift(item.date || "日期待补");
  if (!attached) details.unshift(platform);
  row.append(
    taskHead(attached ? platform : item.host || "主播待补", [reconcile ? "登记待核实" : "登记待确认", "warn"],
      action, attached ? "strong" : "h3"),
    make("p", details.join(" · "), "today-task-detail today-clock"),
  );
  return row;
}

function shiftTask(item, day) {
  const row = make("li", "", "card today-task");
  row.dataset.shiftKey = item.key;
  row.dataset.state = item.state;
  const actions = make("div", "", "today-actions");
  const pendingCredit = item.actuals.some(awaitingCredit);
  const needsCheck = item.state === "needs_check" && !item.drafts.length;
  actions.append(linkTo(needsCheck ? "核对排班" : "查看排班", "/schedule",
    { date: item.date, shift: item.key }, needsCheck ? "today-action" : "link"));
  if (["pending_actual", "refresh_needed"].includes(item.state) && !item.drafts.length) {
    actions.append(linkTo("登记实播", "/", { date: item.date, host: item.host },
      item.state === "pending_actual" ? "today-action" : "link"));
  }
  if (item.state === "refresh_needed" || pendingCredit) {
    const update = make("button", "刷新实播", "today-action");
    update.type = "button";
    update.dataset.action = "refresh";
    actions.append(update);
  }
  const facts = make("dl", "", "today-facts");
  const creditDetail = pendingCredit && Number.isFinite(item.credited_seconds) ? "部分场次待核定" : "";
  facts.append(
    fact("计划时段", timeRange(item), "时长 " + duration(item.planned_seconds)),
    fact("实播时长", duration(item.actual_seconds)),
    fact("计入工时", creditedDuration(item.credited_seconds, pendingCredit), creditDetail),
  );
  const status = item.state === "matched"
    ? item.actuals.some(actual => !actual.review_id) ? ["已登记，待复盘", "warn"] : ["已复盘", "ready"]
    : shiftStates[item.state];
  row.append(taskHead(item.host || "主播待补", status, actions), facts);
  if (item.actuals.length || item.drafts.length) {
    const entries = make("ul", "", "today-entries");
    entries.setAttribute("role", "list");
    entries.setAttribute("aria-label", "本场实播与登记");
    entries.append(
      ...item.actuals.map(actual => actualEntry(actual, item.actuals.length > 1)),
      ...item.drafts.map(draft => draftTask(draft, day, true)),
    );
    row.append(entries);
  }
  return row;
}

function extraTask(item, state) {
  const row = make("li", "", "card today-task");
  row.dataset.actualKey = item.key;
  const facts = make("dl", "", "today-facts");
  facts.append(
    fact("实播时段", timeRange(item)),
    fact("实播时长", duration(item.seconds)),
    fact("计入工时", creditedDuration(item.credited_seconds, awaitingCredit(item))),
  );
  row.append(
    taskHead(item.host || "主播待补", state, actualActions(item)),
    facts,
    make("p", actualDetails(item, false), "today-task-detail"),
  );
  return row;
}

function shiftPriority(item) {
  if (item.drafts.some(draft => draft.state === "pending")) return 0;
  if (item.drafts.length) return 1;
  if (item.state === "matched") {
    if (item.actuals.some(awaitingCredit)) return 2;
    if (item.actuals.some(actual => !actual.review_id)) return 3;
  }
  return shiftStates[item.state][2];
}

function extraState(item) {
  if (item.choice === "unplanned") return ["已确认计划外", "ready", item.review_id ? 6 : 3];
  return actualStates[item.match];
}

function renderTasks({ shifts, extras, drafts }, day, dataAvailable) {
  const attachedDrafts = new Set(shifts.flatMap(item => item.drafts.map(draft => draft.id)));
  const work = [
    ...shifts.map(item => [item, shiftPriority(item), shiftTask(item, day)]),
    ...extras.map(item => {
      const state = extraState(item);
      return [item, state[2], extraTask(item, state)];
    }),
    ...drafts.filter(item => !attachedDrafts.has(item.id))
      .map(item => [item, item.state === "pending" ? 0 : 1, draftTask(item, day)]),
  ];
  for (const [item, priority, row] of work) {
    const label = clock(item.start).slice(0,5) || "待补";
    const body = make("div", "", "today-task-body");
    body.hidden = true;
    body.append(...row.childNodes);
    const head = make("button", "", "today-task-summary");
    head.type = "button";
    const name = body.querySelector("h3").textContent;
    const status = body.querySelector(".badge").cloneNode(true);
    head.append(make("time", item.date && item.date !== day ? item.date.slice(5) : label),
      make("span", name), status, symbol("chevron-down"));
    head.setAttribute("aria-expanded", "false");
    head.addEventListener("click", () => {
      const show = head.getAttribute("aria-expanded") !== "true";
      head.setAttribute("aria-expanded", String(show));
      reveal(body, head, show);
    });
    row.append(head, body);
    row.dataset.order = (item.date || day) + " " + (clock(item.start) || "99:99:99");
    row.dataset.priority = priority;
    row.classList.remove("card");
  }
  board.replaceChildren(...work.map(([, , row]) => row));
  $("today-task-count").textContent = work.length;
  $("today-order").hidden = work.length < 2;
  sortTasks();
  const empty = $("today-tasks-empty");
  empty.hidden = Boolean(work.length);
  empty.textContent = dataAvailable ? "今日暂无排班、实播或待处理登记。" : "暂无可显示的逐场待办。";
  return new Set([...shifts.flatMap(item => item.actuals), ...extras].map(item => item.review_id).filter(Boolean));
}

function sortTasks() {
  const rows = [...board.children];
  rows.sort((a, b) => (priorityOrder && a.dataset.priority - b.dataset.priority) ||
    a.dataset.order.localeCompare(b.dataset.order));
  board.replaceChildren(...rows);
  $("today-order").querySelector("span").textContent = priorityOrder ? "待办优先" : "时间顺序";
}

$("today-order").addEventListener("click", () => {
  priorityOrder = !priorityOrder;
  sortTasks();
});

function drawHours(id, rows, label) {
  const lane = $(id);
  const messages = [];
  lane.replaceChildren();
  for (const row of rows) {
    const pos = value => {
      const time = clock(value);
      if (!time) return null;
      const [hour, minute, second] = time.split(":").map(Number);
      return hour * 3600 + minute * 60 + second;
    };
    const from = pos(row.start), until = pos(row.end);
    if (from === null || until === null) continue;
    const overnight = until < from || (until === from && row.seconds === 86400);
    const end = overnight ? 86400 : until;
    if (end <= from) continue;
    const bar = make("span");
    bar.style.left = (from / 864) + "%";
    bar.style.width = ((end - from) / 864) + "%";
    bar.title = label + " · " + row.host + " " + timeRange({...row, overnight});
    messages.push(bar.title);
    lane.append(bar);
  }
  lane.setAttribute("role", "img");
  lane.setAttribute("aria-label", messages.join("，") || "暂无" + label);
}

function reviewRow(item) {
  const row = make("li");
  row.append(linkTo(item.title, "/review", { id: item.id }, "today-review-title"));
  const info = [item.host, item.version ? "v" + item.version : ""].filter(Boolean).join(" · ");
  if (info) row.append(make("small", info));
  return row;
}

function renderSource(source) {
  $("today-source").dataset.state = source.state;
  const label = make("strong", sourceLabels[source.state]);
  $("today-source-state").replaceChildren(label);
  if (source.message) {
    error.textContent = source.message;
    error.hidden = false;
    error.classList.toggle("error", source.message !== "请手动刷新以读取今日飞书实播。");
  }
  const updated = $("today-source-time");
  updated.hidden = !source.refreshed_at;
  if (source.refreshed_at) {
    updated.dateTime = source.refreshed_at;
    const parsed = new Date(source.refreshed_at);
    updated.textContent = "更新于 " + (Number.isNaN(parsed.valueOf()) ? source.refreshed_at : updateFormat.format(parsed));
  }
}

function render(data) {
  const { date, tasks, totals, source, pending, reviews } = data;
  const day = $("today-date");
  day.dateTime = date;
  day.textContent = dateFormat.format(new Date(date + "T12:00:00+08:00")).replace("星期", "　星期");
  day.hidden = false;
  renderSource(source);
  $("today-schedule-link").href = "/schedule?" + new URLSearchParams({ date });
  $("today-schedule-error").textContent = data.schedule_error || "";
  $("today-schedule-error").hidden = !data.schedule_error;
  const linkedReviews = renderTasks(tasks, date, Boolean(totals && !data.schedule_error));

  updateOverview(data);
  updateFlow(data);
  drawHours("today-planned-bar", data.shifts || [], "排班");
  drawHours("today-actual-bar", data.actuals || [], "实播");
  document.querySelector(".today-hours").hidden = !totals?.sessions;
  $("today-actuals-empty").hidden = Boolean(totals?.sessions);
  $("today-actuals-empty").textContent = totals ? "当前快照暂无今日飞书实播。" : "暂时无法统计今日飞书实播。";

  const reconcile = pending.reconcile ? " · " + pending.reconcile + " 项待核实" : "";
  $("today-pending-count").textContent = pending.count ? pending.count + " 项待处理" + reconcile : "暂无待处理登记。";

  $("today-review-count").textContent = reviews.count ? "已保存 " + reviews.count + " 个版本" : "今日还没有保存的复盘。";
  $("today-review-new").href = "/review?" + new URLSearchParams({ date });
  const otherReviews = reviews.items.filter(item => !linkedReviews.has(item.id));
  $("today-reviews").replaceChildren(...otherReviews.map(reviewRow));
  $("today-reviews").hidden = !otherReviews.length;
  $("today-content").hidden = false;
  drawLinks();
}

function setRefreshing(busy, update) {
  refresh.disabled = busy;
  refresh.setAttribute("aria-busy", String(busy && update));
  refresh.textContent = busy && update ? "正在刷新…" : "刷新飞书实播";
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href","/shore-icons.svg#refresh-cw");
  svg.setAttribute("aria-hidden","true");
  svg.append(use);
  refresh.prepend(svg);
  for (const button of board.querySelectorAll("[data-action=refresh]")) {
    button.disabled = busy;
    button.textContent = busy ? "刷新中…" : "刷新实播";
  }
}

async function load(update = false) {
  setRefreshing(true, update);
  error.hidden = true;
  const options = { headers: { "X-Workbench": "local" } };
  if (update) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = "{}";
  }
  try {
    const response = await fetch(update ? "/api/today/refresh" : "/api/today", options);
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) throw new Error(data?.error || "暂时无法读取今日工作台。");
    render(data);
  } catch (failure) {
    error.classList.add("error");
    error.textContent = failure instanceof TypeError ? "无法连接本机工作台，请确认工作台正在运行。" : failure.message;
    error.hidden = false;
  } finally {
    $("today-loading").hidden = true;
    setRefreshing(false, update);
  }
}

refresh.addEventListener("click", () => load(true));
window.addEventListener("pageshow", event => { if (event.persisted) load(); });
board.addEventListener("click", event => {
  if (event.target.closest("[data-action=refresh]") && !refresh.disabled) load(true);
});

// Keep the date filter local to the summary. Workflow and tasks always describe today.
const ranges = [...document.querySelectorAll("#orbit-range button")];
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
let currentDay, snapshots = new Map(), period = "day", rangeRevision = 0;

function symbol(key) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
  const use = document.createElementNS(svg.namespaceURI,"use");
  use.setAttribute("href", "/shore-icons.svg#" + key);
  svg.setAttribute("aria-hidden","true");
  svg.append(use);
  return svg;
}

function monthView(month) {
  if (!snapshots.has(month)) {
    const cache = snapshots;
    const call = fetch("/api/schedule/open", {
      method:"POST", headers:{"Content-Type":"application/json","X-Workbench":"local"},
      body:JSON.stringify({month})
    }).then(async response => {
      if (!response.ok) throw new Error("暂时无法读取排班。");
      return response.json();
    }).catch(() => {
      cache.delete(month);
      return null;
    });
    snapshots.set(month, call);
  }
  return snapshots.get(month);
}

function renderProgress(view) {
  const list = $("month-hosts");
  list.replaceChildren();
  if (!view?.summary?.length) {
    list.textContent = "本月工时暂不可用，请打开排班查看。";
    return;
  }
  for (const {host, target_hours:target, actual_seconds:actual} of view.summary) {
    const row = make("div","","host-row");
    const meta = make("div","","meta");
    const known = Number.isFinite(actual);
    const hours = known ? Number((actual/3600).toFixed(2)) : null;
    const percent = target > 0 && known ? actual / 36 / target : null;
    const label = !known ? "待刷新" : percent === null ? "未设目标" : Math.round(percent) + "%";
    const hoursText = (known ? hours : "—") + (target > 0 ? " / " + target : "") + " h";
    meta.append(make("strong",host),make("span", hoursText),make("span", label));
    const bar = make("div","","host-bar");
    const fill = make("span");
    fill.style.width = Math.min(100, percent ?? 0) + "%";
    fill.dataset.stream = "";
    bar.append(fill);
    row.append(meta, bar);
    list.append(row);
  }
  if (!view.refreshed_at || view.refreshed_at.slice(0,10) !== currentDay.date) {
    list.append(make("small", view.refreshed_at ? "数据截至 " + view.refreshed_at.slice(0,10) : "在直播排班中刷新飞书实播后显示工时。"));
  }
}

function showMetrics(totals, count, note = "") {
  const values = { sessions:totals?.sessions, duration:duration(totals?.seconds), hosts:totals?.hosts, shifts:count };
  for (const [key,value] of Object.entries(values)) {
    const el = $("today-totals-" + key);
    const text = String(value ?? "—");
    if (el.textContent !== text) el.textContent = text;
  }
  $("range-info").textContent = note;
  $("range-info").hidden = !note;
}

async function renderRange() {
  const revision = ++rangeRevision;
  for (const b of ranges) b.setAttribute("aria-pressed",String(b.dataset.range === period));
  if (!currentDay) return;
  const {date, totals, shifts, schedule_error} = currentDay;
  if (period === "day") {
    showMetrics(totals, schedule_error ? null : shifts.length);
    return;
  }
  const week = new Date(date + "T00:00:00Z");
  week.setUTCDate(week.getUTCDate()-6);
  const start = period === "month" ? date.slice(0,8)+"01" : week.toISOString().slice(0,10);
  const months = [...new Set([start.slice(0,7),date.slice(0,7)])];
  const views = await Promise.all(months.map(monthView));
  if (revision !== rangeRevision) return;
  const rangeLabel = start.slice(5)+" 至 "+date.slice(5);
  const inRange = row => row.date >= start && row.date <= date;
  const scheduled = views.every(Boolean) ? views.flatMap(view => view.shifts).filter(inRange).length : null;
  if (views.some(view => !view?.refreshed_at)) {
    showMetrics(null,scheduled,rangeLabel+" · 缺少该时段的实播数据，请到排班页刷新对应月份。");
    return;
  }
  // Reconcile by day. Exclude uncredited rows, duplicate local receipts and stale future dates.
  const days = views.flatMap(v => v.daily).filter(inRange);
  const credited = days.flatMap(day => Object.entries(day.actual)).filter(([,seconds]) => seconds > 0);
  const records = views.flatMap(view => Object.entries(view.reconciliation)
    .filter(([day]) => day >= start && day <= date)
    .flatMap(([,group]) => [...group.extras,...group.shifts.flatMap(shift => shift.actuals)]))
    .filter(item => item.source === "feishu" && item.credited_seconds > 0);
  const data = { sessions:records.length, seconds:credited.reduce((sum,[,seconds]) => sum+seconds,0),
    hosts:new Set(credited.map(([host]) => host)).size };
  const expected = Math.round((Date.parse(date)-Date.parse(start))/86400000)+1;
  const note = days.length === expected ? "" : " · 仅含已同步的 " + days.length + " 天实播";
  showMetrics(days.length ? data : null, scheduled,rangeLabel+note+" · 下方流程与待办仅显示今天");
}

function updateOverview(data) {
  currentDay = data;
  snapshots = new Map();
  monthView(data.date.slice(0,7)).then(view => {
    if (currentDay === data) renderProgress(view);
  });
  renderRange();
}
for (const button of ranges) button.addEventListener("click", () => {
  period = button.dataset.range;
  renderRange();
});

// Animate the height for document flow, and grow the content from the tapped card.
const transitions = new WeakMap();
function reveal(box, origin, show, fromCard = false) {
  const previous = transitions.get(box);
  const height = box.hidden ? 0 : box.getBoundingClientRect().height;
  previous?.forEach(a => a.cancel());
  box.hidden = !show && !height;
  if (reduceMotion.matches || !box.animate || box.hidden) { box.hidden = !show; return; }
  const bounds = box.getBoundingClientRect(), anchor = origin.getBoundingClientRect();
  const dx = anchor.left + anchor.width/2 - bounds.left - bounds.width/2;
  const dy = Math.min(-6, anchor.bottom - bounds.top - 3);
  const options = {duration: show ? 420 : 255,easing:"cubic-bezier(.22,.84,.25,1)",fill:"both"};
  const a = box.animate([{height:height+"px",overflow:"hidden"},
    {height:(show ? bounds.height : 0)+"px",overflow:"hidden"}],options);
  const start = {opacity:0,transform:fromCard
    ? "translate("+dx+"px,"+dy+"px) scale("+Math.min(1,anchor.width/bounds.width)+",.52)"
    : "translateY(-8px) scale(.97)"};
  const end = {opacity:1,transform:"none"};
  const b = box.animate(show ? [start,end] : [end,start],options);
  transitions.set(box,[a,b]);
  a.onfinish = () => {
    if (transitions.get(box)?.[0] !== a) return;
    box.hidden = !show;
    transitions.delete(box);
    a.cancel(); b.cancel();
  };
}

const nodes = [...document.querySelectorAll(".flow-node")];
const detail = $("flow-detail");
let openStage = -1, flowData = [];
const flowRow = make("li", "", "flow-insert");
flowRow.setAttribute("role", "presentation");
const smallFlow = matchMedia("(max-width:970px)");
const pairFlow = matchMedia("(max-width:680px)");
function positionDetail() {
  if (openStage < 0) return;
  if (!smallFlow.matches) {
    document.querySelector(".flow-stage").after(detail);
    flowRow.remove();
    return;
  }
  const columns = pairFlow.matches ? 2 : 3;
  const end = (Math.floor(openStage/columns)+1)*columns - 1;
  nodes[end].parentElement.after(flowRow);
  flowRow.append(detail);
}
smallFlow.addEventListener("change", positionDetail);
pairFlow.addEventListener("change", positionDetail);
function selectStage(i, focusClose = false) {
  const old = openStage;
  openStage = i;
  nodes.forEach((node, index) => {
    node.setAttribute("aria-expanded", String(i === index));
    node.parentElement.classList.toggle("active", (i < 0 ? 2 : i) === index);
  });
  if (i < 0) {
    if (old >= 0) {
      reveal(detail,nodes[old],false,true);
      if (focusClose) nodes[old].focus({preventScroll:true});
    }
    return;
  }
  positionDetail();
  const stage = flowData[i];
  detail.querySelector("h3").textContent = nodes[i].querySelector(".flow-title").textContent;
  detail.querySelector("p").textContent = stage.detail;
  const actions = detail.querySelector(".flow-actions");
  actions.replaceChildren(...stage.links.map(([label, href],index) => {
    const a = make("a",label,index ? "soft" : "primary");
    a.href = href;
    return a;
  }));
  reveal(detail,nodes[i],true,true);
  if (smallFlow.matches || focusClose) {
    requestAnimationFrame(() => {
      if (openStage !== i) return;
      const offset = detail.getBoundingClientRect().top + detail.scrollHeight + 96 - innerHeight;
      const top = nodes[i].getBoundingClientRect().top;
      if (offset > 0 || top < 0) window.scrollBy({top:top < 0 ? top-12 : offset,behavior:reduceMotion.matches?"instant":"smooth"});
    });
  }
}

function updateFlow(data) {
  const {date, shifts, tasks, totals, reviews, pending} = data;
  const actuals = [...tasks.shifts.flatMap(s => s.actuals), ...tasks.extras];
  const missing = actuals.filter(a => a.credited_seconds > 0 && !a.review_id).length;
  const checking = tasks.extras.filter(a => a.choice !== "unplanned").length;
  const unsettled = tasks.shifts.some(s => ["needs_check","pending_actual","refresh_needed"].includes(s.state));
  const needsAttention = checking > 0 || unsettled;
  const waitForSource = !totals || Boolean(data.schedule_error);
  const planned = shifts.map(s => s.host + " " + timeRange(s)).join("　");
  const schedule = "/schedule?date="+date;
  flowData = [
    {note:data.schedule_error ? "待确认" : shifts.length+" 班", chip:data.schedule_error?"待确认":shifts.length?"已安排":"未排班",tone:shifts.length?"ok":"idle",
     detail:data.schedule_error || planned || "今天暂无排班，可在月历中添加主播和开播时间。",links:[["查看当天排班",schedule]]},
    {note:"3 项工具",chip:"可准备",tone:"action",detail:"核实当天报价与产品信息，准备直播话术、封面和贴片。",
     links:[["写话术","/scripts"],["做素材","/graphics"],["查资料","/knowledge"]]},
    {note:totals ? totals.sessions+" 场":"待同步",chip:pending.count?"待处理":totals?.sessions?"已登记":"可登记",tone:pending.count?"warn":totals?.sessions?"ok":"action",
     detail:(pending.count ? pending.count+" 项登记待处理。" : "")+"已在其他渠道登记的场次，刷新飞书实播即可，无需重复录入。",
     links:[["直播登记","/"],["查看队列","/#queue"]]},
    {note:waitForSource ? "待同步" : checking ? checking+" 场" : "工时明细",
     chip:waitForSource?"待刷新":needsAttention?"需确认":"可查看",tone:waitForSource?"idle":needsAttention?"warn":"ok",
     detail:data.schedule_error || (!totals?"先刷新飞书实播，再核对工时。":"今日计入 "+duration(totals.seconds)+"。"+
       (checking ? checking+" 场实播需查看归属或未计入原因。" : "")+
       (unsettled ? "有班次尚待核对，请在排班页查看。" : "")),
     links:[["查看工时与对账",schedule]]},
    {note:reviews.count+" 个版本",chip:missing?"待复盘":reviews.count?"已保存":"可复盘",tone:missing?"warn":reviews.count?"ok":"idle",
     detail:missing ? "已计入工时的实播中有 "+missing+" 场尚未关联复盘，可在逐场待办里选择场次。" : "打开场次，导入逐字稿或复盘材料，保存本场建议。",links:[["写复盘","/review?date="+date]]},
    {note:totals?totals.hosts+" 位主播":"场观趋势",chip:"查看趋势",tone:"action",detail:"在直播看板按日期、平台或主播对比场观、时长和来电数据。",links:[["打开直播看板","/dashboard"]]}
  ];
  nodes.forEach((node,index) => {
    const row = flowData[index];
    node.querySelector(".flow-note").textContent = row.note;
    node.parentElement.dataset.tone = row.tone;
    node.parentElement.querySelector(".flow-chip").textContent = row.chip;
  });
  selectStage(openStage);
}
nodes.forEach((n,i) => n.addEventListener("click", () => selectStage(openStage === i ? -1 : i)));
detail.querySelector("button").addEventListener("click", () => selectStage(-1,true));
document.addEventListener("keydown",event => {
  if (event.key==="Escape" && openStage>=0 && !document.querySelector("dialog[open]")) selectStage(-1,true);
});
$("prep-open").addEventListener("click", () => selectStage(1,true));

// Use measured edges so the paths stay attached across zoom levels and responsive layouts.
const canvas = $("flow-lines");
function drawLinks() {
  const bounds=canvas.getBoundingClientRect();
  if (!bounds.width) return;
  const scale=Math.min(2,devicePixelRatio);
  canvas.width=Math.round(bounds.width*scale);
  canvas.height=Math.round(bounds.height*scale);
  const ctx=canvas.getContext("2d");
  ctx.scale(scale,scale);
  const boxes=nodes.map(node=>node.parentElement.getBoundingClientRect());
  for(let i=1;i<boxes.length;i++) {
    const a=boxes[i-1], b=boxes[i];
    if (b.left<a.right) continue;
    const x=a.right-bounds.left, y=a.top+a.height*.58-bounds.top;
    const u=b.left-bounds.left, v=b.top+b.height*.58-bounds.top;
    const dx=(u-x)*.78;
    ctx.beginPath(); ctx.moveTo(x,y);ctx.bezierCurveTo(x+dx,y,u-dx,v,u,v);
    ctx.strokeStyle="#d9bcf985";ctx.lineWidth=1.45;ctx.stroke();
    for(const [left,top] of [[x,y],[u,v]]) {
      ctx.beginPath();ctx.arc(left,top,3.6,0,Math.PI*2);
      ctx.fillStyle="#19132a";ctx.fill();ctx.lineWidth=1;ctx.stroke();
    }
  }
}
new ResizeObserver(drawLinks).observe(document.querySelector(".flow-stage"));
load();
