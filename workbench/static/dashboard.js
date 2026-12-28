"use strict";
const $ = id => document.getElementById(id);
const filters = {platform:"平台", host:"主播", account:"账号"};
const names = {views:"场观", sessions:"场次", duration_seconds:"时长", avg_views:"场均场观",
  views_per_hour:"每小时场观", gross:"来电", yes:"已有效", pending:"待判", weighted:"有效分",
  gross_per_1000_views:"千场观来电"};
const modes = {};
let view, focusGroup, showAll = false, busy = false, filter = {};

function el(tag, value = "", css = "") {
  const n = document.createElement(tag);
  n.textContent = value;
  if (css) n.className = css;
  return n;
}
function button(title, selected, action) {
  const btn = el("button",title);
  btn.type = "button";
  btn.setAttribute("aria-pressed",String(selected));
  btn.onclick = () => { if (!busy) action(); };
  return btn;
}
function format(v, decimals=0) {
  return v == null ? "—" : v.toLocaleString("zh-CN",{maximumFractionDigits:decimals});
}
function hours(v) { return v == null ? "—" : format(v/3600,2); }
function duration(v) {
  return v == null ? "—" : [Math.floor(v/3600),Math.floor(v/60)%60,v%60]
    .map(n=>String(n).padStart(2,"0")).join(":");
}
function known(r,k) {
  const n = r.coverage[k];
  return n != null && n < r.sessions ? "（" + n + "/" + r.sessions + " 场）" : "";
}
function asMonth(m) { return m.slice(0,4)+" 年 "+Number(m.slice(5))+" 月"; }
function message(value="", error=false) {
  $("message").hidden = !value;
  $("message").className = "notice" + (error ? " error" : "");
  $("message").textContent = value;
}
async function api(name, body={}) {
  const res = await fetch("/api/"+name,{method:"POST",headers:{"Content-Type":"application/json","X-Workbench":"local"},body:JSON.stringify(body)});
  const result = await res.json();
  if (!res.ok || result.error) throw Error(result.error || "读取失败，请重试。");
  return result;
}
function drawFilters() {
  const months = view.months;
  $("recent").replaceChildren(...months.slice(0,2).map(m => button(
    (m.slice(0,4)===view.month.slice(0,4)?"":m.slice(0,4)+" 年 ")+Number(m.slice(5))+" 月",
    m===view.month, () => load({month:m}))));
  $("month").replaceChildren(...months.map(m => new Option(asMonth(m),m)));
  $("month").value = view.month;
  for (const [key,label] of Object.entries(filters)) {
    const items = view.options[key].slice();
    if (filter[key]!=null && !items.includes(filter[key])) items.push(filter[key]);
    $(key).replaceChildren(new Option("全部"+label,""),...items.map(v=>new Option(v || "未标注"+label, "="+v)));
    $(key).value = filter[key]==null ? "" : "="+filter[key];
  }
  $("reset").disabled = Object.keys(filters).every(k=>filter[k]==null);
}

const icons = [
  "M3 6a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z M17 10l5-3v10l-5-3",
  "M2 12Q12 -3 22 12Q12 27 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l4 2",
  "M4 3h4l2 5-3 2q2 5 7 7l2-3 5 2v4q0 2-4 1Q3 17 3 5Q3 3 4 3Z M15 3q6 1 6 6M15 7l2 2"
];
function metric(title, number, suffix, detail, index) {
  const card = el("article","","kpi"), val = el("strong",number), mark=el("span","","symbol");
  const ns = "http://www.w3.org/2000/svg", svg=document.createElementNS(ns,"svg"), path=document.createElementNS(ns,"path");
  svg.setAttribute("viewBox","0 0 24 24"); svg.setAttribute("aria-hidden","true");
  path.setAttribute("d",icons[index]); path.setAttribute("fill","none"); path.setAttribute("stroke","currentColor");
  path.setAttribute("stroke-width","1.8"); path.setAttribute("stroke-linejoin","round"); path.setAttribute("stroke-linecap","round");
  svg.append(path); mark.append(svg);
  const label=el("h3",title);
  label.prepend(mark);
  if (suffix) val.append(el("small",suffix));
  const note=el("p","","sub");
  detail.split(" · ").forEach((text,i)=>{
    if (i) note.append(" · ");
    note.append(el("span",text));
  });
  card.append(label,val,note);
  return card;
}
function drawTotals() {
  const t=view.total, company=view.lead_source==="company";
  const leadNote = t.pending ? "待判 "+format(t.pending)+" 条" :
    t.valid_rate!=null ? "有效率 "+format(t.valid_rate,1)+"%"+known(t,"valid_rate") :
    t.gross==null ? (company?"暂无匹配来电":"尚无来电数据") : "已记录 "+t.coverage.gross+" 场";
  $("kpis").replaceChildren(
    metric("直播场次",format(t.sessions),"场","开播 "+view.by_date.length+" 天 · "+view.by_host.filter(r=>r.key).length+" 位主播",0),
    metric("总场观"+known(t,"views"),format(t.views),"","场均 "+format(t.avg_views)+" · 最高在线 "+format(t.peak),1),
    metric("累计时长"+known(t,"duration_seconds"),hours(t.duration_seconds),"小时","每小时 "+format(t.views_per_hour)+" 场观",2),
    metric("来电 / 已有效",format(t.gross),"/ "+format(t.yes),leadNote,3));
  const info = $("quality");
  $("signals").replaceChildren();
  for (const [label,k] of [["新增关注","followers"],["净增关注","net_followers"],["评论次数","comments"]]) {
    if (t[k]==null) continue;
    const tag=el("span",label+" ");
    tag.append(el("b",format(t[k])),known(t,k));
    $("signals").append(tag);
  }
  if (["followers","net_followers","comments"].some(k=>t[k]!=null && known(t,k)))
    $("signals").append(el("span","括号内为已填场次 / 总场次"));
  info.replaceChildren();
  $("lead-label").textContent = company ? "公司线索表 · "+view.leads_updated : "直播登记表";
  if (t.gross!=null || t.yes!=null) {
    const items = company ?
      [["每千场观来电","gross_per_1000_views"],["已判有效","yes"],...(t.focus ? [["关注地区有效","focus"]] : []),["有效分","weighted"],["待判定","pending"]] :
      [["已登记来电","gross"],["已登记有效","yes"],["每千场观来电","gross_per_1000_views"]];
    for (const [title,k] of items) {
      const box=el("div","","measure"), label=el("span",title);
      if (known(t,k)) label.append(el("small","已填 "+t.coverage[k]+" / "+t.sessions+" 场"));
      box.append(label,el("strong",format(t[k],2)));
      info.append(box);
    }
  }
  $("lead-hint").textContent = company ?
    "仅统计能匹配到本场的来电。默认每条有效线索计 1 分。"+(t.pending?"还有待判，暂不计算最终有效率。":"")+"未匹配显示「—」。" :
    (info.children.length ? "仅统计登记表已填数据。" : "当前场次未登记来电。")+"关联飞书线索后，可查看有效分和待判数量。";
}
function groupTitle(dim,key) {
  if (!key) return "未标注";
  if (dim==="date") return Number(key.slice(5,7))+" 月 "+Number(key.slice(8))+" 日";
  return key;
}
function openRecords(dim,key) {
  focusGroup={dim,key,label:groupTitle(dim,key)};
  showAll=false;
  drawRecords();
  drawCharts();
  $("records").scrollIntoView({block:"start"});
  $("clear-focus").focus({preventScroll:true});
}

// 仅连接相邻且有值的开播日。无记录或未填指标时保留断点。
function trendLine(series) {
  const ns="http://www.w3.org/2000/svg";
  function svg(tag,attrs={}) {
    const node=document.createElementNS(ns,tag);
    for (const [k,v] of Object.entries(attrs)) node.setAttribute(k,v);
    return node;
  }
  const plot=svg("svg",{viewBox:"0 0 100 100",preserveAspectRatio:"none","aria-hidden":"true"});
  const defs=svg("defs"), gradient=svg("linearGradient",{id:"trend-fade",x1:0,y1:0,x2:0,y2:1});
  gradient.append(svg("stop",{offset:0,"stop-color":"currentColor","stop-opacity":.22}),
    svg("stop",{offset:1,"stop-color":"currentColor","stop-opacity":.015}));
  defs.append(gradient);
  plot.append(defs);
  let run=[];
  function finish() {
    if (run.length>1) {
      const path="M"+run.map(({x,y})=>x+" "+y).join(" L");
      plot.append(svg("path",{d:path+" L"+run.at(-1).x+" 100 L"+run[0].x+" 100 Z",
                    fill:"url(#trend-fade)",stroke:"none"}),
        svg("path",{d:path,fill:"none","stroke-width":2.4,"vector-effect":"non-scaling-stroke"}));
    }
    run=[];
  }
  for (const point of series) {
    if (point.y==null || (run.length && point.day!==run.at(-1).day+1)) finish();
    if (point.y!=null) run.push(point);
  }
  finish();
  return plot;
}
function trendText(row,key) {
  if (row[key]==null) return "未填";
  return key==="duration_seconds" ? duration(row[key]) : format(row[key]);
}
function drawTrend(selectedDay) {
  const key=modes.trend || "views";
  const rows=view.by_date.slice().sort((a,b)=>a.key.localeCompare(b.key));
  const chart=$("trend-chart"), tabs=$("trend-modes");
  chart.replaceChildren();
  if (!rows.length) return;
  const valid=rows.filter(r=>r[key]!=null);
  const peak=Math.max(0,...valid.map(r=>r[key]));
  const day=r=>Number(r.key.slice(-2)), first=day(rows[0]), last=day(rows.at(-1)), span=last-first+1;
  const unit=key==="duration_seconds" ? (peak>=3600 ? 3600 : peak>=60 ? 60 : 1) : 1;
  $("trend-unit").textContent=key==="duration_seconds" ? ({3600:"小时",60:"分钟",1:"秒"})[unit] : key==="views"?"人次":"场";
  tabs.replaceChildren(...["views","duration_seconds","sessions"].map(field =>
    button(names[field],field===key,()=>{
      modes.trend=field;
      drawTrend(chart.dataset.date);
      tabs.querySelector("[aria-pressed=true]").focus({preventScroll:true});
    })));
  const labels=el("div","","trend-scale"), area=el("div","","trend-area");
  chart.append(labels,area);
  // 每格取整，避免把场次标为小数。
  const raw=Math.max(1,peak/unit/4), magnitude=10**Math.floor(Math.log10(raw));
  const step=Math.ceil([1,1.5,2,2.5,3,4,5,6,8,10].find(n=>n*magnitude>=raw)*magnitude);
  if (valid.length) {
    for (let n=4;n>=0;n--) {
      labels.append(el("span",format(n*step)));
      const line=el("i","","trend-grid");
      line.style.top=(4-n)*25+"%";
      area.append(line);
    }
  } else {
    area.append(el("p","本月所选场次均未填写"+names[key],"trend-empty"));
  }
  const position=d=>(d-first+.5)*100/span;
  const series=rows.map(r=>({row:r,day:day(r),x:position(day(r)),
    y:r[key]==null ? null : 100-r[key]/unit/(4*step)*100}));
  area.append(trendLine(series));
  const ticks=Math.min(span,7);
  for (let n=0;n<ticks;n++) {
    const d=first+(ticks>1?Math.round(n*(span-1)/(ticks-1)):0);
    const tick=el("span",d+"日","trend-tick");
    tick.style.left=position(d)+"%";
    if (n%2 && n!==ticks-1) tick.classList.add("minor");
    area.append(tick);
  }
  const partial=rows.filter(r=>r[key]!=null && known(r,key)).length;
  const missing=rows.length-valid.length;
  const hints=["按开播日汇总，"+(key==="views"?"跨场不去重":key==="sessions"?"每场计一次":"时长逐场相加")];
  if (partial) hints.push("橙点为部分已填（"+partial+" 天）");
  if (missing) hints.push("短横线为未填（"+missing+" 天）");
  if (span>rows.length) hints.push("无场次的日期留空");
  $("trend-hint").textContent=hints.join(" · ");
  const buttons=[];
  function select(i) {
    const row=rows[i];
    chart.dataset.date=row.key;
    buttons.forEach((btn,j)=>{
      btn.setAttribute("aria-pressed",String(i===j));
      btn.tabIndex=i===j?0:-1;
    });
    $("trend-date").textContent=Number(row.key.slice(5,7))+"月"+day(row)+"日";
    $("trend-prev").disabled=i===0;
    $("trend-next").disabled=i===rows.length-1;
    $("trend-prev").onclick=()=>select(i-1);
    $("trend-next").onclick=()=>select(i+1);
    const values=$("trend-values");
    values.replaceChildren();
    for (const field of ["views","duration_seconds","sessions"]) {
      const part=el("span",names[field]);
      part.append(el("strong",trendText(row,field)));
      if (row[field]!=null && known(row,field))
        part.append(el("small","已填 "+row.coverage[field]+"/"+row.sessions+" 场"));
      values.append(part);
    }
    $("trend-open").onclick=()=>openRecords("date",row.key);
  }
  series.forEach(({row,x,y},i)=>{
    const btn=button("",false,()=>select(i)), dot=el("i");
    btn.className="trend-point";
    btn.dataset.date=row.key;
    btn.setAttribute("aria-label",groupTitle("date",row.key)+"，"+names[key]+" "+trendText(row,key)+known(row,key));
    btn.style.left=x+"%";
    btn.style.width=100/span+"%";
    dot.style.top=y==null ? "calc(100% + 4px)" : y+"%";
    if (y==null) btn.classList.add("missing");
    else if (known(row,key)) btn.classList.add("partial");
    btn.append(dot);
    // 点选或键盘聚焦后固定日期，指针移向「查看明细」时不会误选相邻日期。
    btn.onpointerenter=()=>{ if (!chart.contains(document.activeElement)) select(i); };
    btn.onfocus=()=>select(i);
    btn.onkeydown=event=>{
      const next={ArrowLeft:i-1,ArrowRight:i+1,Home:0,End:rows.length-1}[event.key];
      if (next==null) return;
      event.preventDefault();
      buttons[next]?.focus({preventScroll:true});
    };
    buttons.push(btn);
    area.append(btn);
  });
  const active=rows.findIndex(r=>r.key===selectedDay);
  select(active<0 ? rows.length-1 : active);
}
function chart(css,title,dim,choices,hint) {
  const panel=el("section","","panel chart "+css), head=el("div","","barline"), tabs=el("div","","segments");
  const field=modes[css] || choices[0];
  head.append(el("h2",title));
  for (const k of choices) tabs.append(button(names[k],k===field,()=>{
    modes[css]=k;
    const next=chart(css,title,dim,choices,hint);
    panel.replaceWith(next);
    next.querySelector(".segments [aria-pressed=true]").focus({preventScroll:true});
  }));
  head.append(tabs);
  const list=el("div","","ranks");
  const rows=view["by_"+dim].slice().sort((a,b)=>(b[field]??-1)-(a[field]??-1));
  const max=rows[0]?.[field] || 1;
  for (const r of rows) {
    const label=groupTitle(dim,r.key), val=r[field];
    const row=button("",focusGroup?.dim===dim && focusGroup.key===r.key,()=>openRecords(dim,r.key));
    row.className="rank";
    const unit={sessions:" 场",duration_seconds:" h",gross:" 条",yes:" 条",weighted:" 分"}[field]||"";
    const text=val==null?"—":(field==="duration_seconds"?hours(val):format(val,field==="gross_per_1000_views"?2:0))+unit;
    row.title=label+" · "+names[field]+" "+text+known(r,field)+" · 点击看 "+r.sessions+" 场明细";
    row.setAttribute("aria-label",row.title);
    const track=el("span","","track"), fill=el("i");
    fill.style.width=(val>0?Math.max(.8,val/max*100):0)+"%";
    track.append(fill);
    row.append(el("span",label),track,el("strong",text+(val!=null && known(r,field)?"*":"")));
    list.append(row);
  }
  const partial=rows.some(r=>r[field]!=null && known(r,field));
  panel.append(head,list,el("p",(partial?"* 仅计已填场次。":"")+hint));
  return panel;
}
function drawCharts() {
  const panels=[
    chart("dates","按日期","date",["views","sessions","duration_seconds"],"按所选指标从高到低排列。点击任意一行查看当天场次。"),
    chart("hosts","主播表现","host",["sessions","views","duration_seconds","views_per_hour"],"对比主播开播频次和工时，点击主播查看单场表现。"),
    chart("accounts","账号表现","account",["views","sessions","avg_views"],"切换到场均场观，对比不同开播频次的账号。"),
    chart("hours","开播时段","start_hour",["avg_views","sessions","views_per_hour"],"按开播整点分组。场次少的时段，建议结合单场明细看。")
  ];
  const keys=["gross","yes","weighted","gross_per_1000_views"].filter(k=>view.total[k]!=null);
  if (keys.length) {
    for (const [css,title,dim] of [["calls","主播来电","host"],["valid","账号来电","account"]]) {
      if (!keys.includes(modes[css])) delete modes[css];
      panels.push(chart(css,title,dim,keys,"待判不计入已有效，未匹配的场次不补零。"));
    }
  }
  $("charts").replaceChildren(...panels);
}

function drawRecords() {
  let rows=view.rows.slice();
  if (focusGroup) {
    const {dim,key,label}=focusGroup;
    rows=rows.filter(r=>(dim==="start_hour" ? (r.start ? r.start.slice(0,2)+":00" : "") : r[dim])===key);
    $("clear-focus").textContent=label+" ×";
    $("clear-focus").title="返回全部场次";
  }
  $("clear-focus").hidden=!focusGroup;
  const order=$("sort").value;
  if (order!=="start") rows.sort((a,b)=>(b[order]??-1)-(a[order]??-1));
  $("count").textContent=rows.length+" 场";
  $("rows").replaceChildren();
  const labels=Array.from($("records").querySelectorAll("th"),cell=>cell.textContent);
  for (const r of rows.slice(0,showAll ? rows.length : 10)) {
    const tr=el("tr");
    const values=[r.date.slice(5)+"  "+r.start.slice(0,5),r.host||"未标注",(r.platform||"未标注")+" · "+(r.account||"未标注"),
                  duration(r.duration_seconds),format(r.views),format(r.peak),format(r.gross),format(r.yes),format(r.pending)];
    values.forEach((value,i)=>{
      const cell=el("td",value);
      if (i>=3) cell.dataset.label=labels[i];
      tr.append(cell);
    });
    const action=el("td"), a=el("a","去复盘 →");
    a.href="/review?"+new URLSearchParams({date:r.date,host:r.host,start:r.start,actual:r.actual_key,view:"latest"});
    a.title="有本场复盘就打开最近保存的版本，否则直接准备复盘材料";
    action.append(a); tr.append(action); $("rows").append(tr);
  }
  $("show-more").hidden=rows.length<=10;
  $("show-more").textContent=showAll?"收起":"展开全部 "+rows.length+" 场";
}
function render() {
  $("board-content").hidden=false;
  $("as-of").textContent=view.updated ? "飞书实播更新于 "+view.updated : "尚未读取实播";
  drawFilters();
  $("data").hidden=!view.rows.length;
  $("no-rows").hidden=!!view.rows.length;
  $("no-rows").textContent=view.updated ? "这个月在当前筛选下还没有场次。可切换月份、重置筛选或刷新飞书实播。" : "先点「刷新飞书实播」，读取直播登记表。";
  focusGroup=null; showAll=false;
  drawTotals(); drawTrend(); drawCharts(); drawRecords();
}
function askCards(items) {
  const modal=$("new-cards");
  $("choices").replaceChildren(...items.map(value=>{
    const box=el("input"), label=el("label");
    box.type="checkbox"; box.value=value; label.append(box,value); return label;
  }));
  return new Promise(resolve=>{
    modal.onclose=()=>resolve(modal.returnValue==="ok" ?
      Array.from($("choices").querySelectorAll(":checked"),n=>n.value) : null);
    $("cancel-cards").onclick=()=>modal.close("cancel");
    $("confirm-cards").onclick=()=>modal.close("ok");
    modal.returnValue="";
    modal.showModal();
  });
}
async function associate() {
  const status=await api("reviews/leads/status");
  if (status.state!=="ready") {
    message("请先在复盘页绑定有权限的飞书个人账号。 ");
    const a=el("a","去绑定线索表"); a.href="/review"; $("message").append(a);
    return false;
  }
  let info=await api("reviews/leads/sync");
  if (info.state==="cards") {
    const ticket=info.ticket, cards=await askCards(info.candidates);
    if (cards===null) {
      await api("reviews/leads/cancel",{ticket}); message("已取消关联。"); return false;
    }
    info=await api("reviews/leads/choose",{ticket,confirmed:true,cards});
  }
  if (info.state!=="done") throw Error("关联未完成，请在直播复盘页核对线索表设置。");
  return true;
}
async function load(next,operation="") {
  if (busy) return;
  busy=true;
  $("board-content").inert=true;
  $("live-sync").disabled=$("lead-sync").disabled=true;
  message(({live:"正在读取飞书直播登记表…", leads:"正在核对公司线索表…"})[operation]);
  try {
    if (operation==="live") await api("reviews/refresh");
    if (operation==="leads" && !await associate()) return;
    const old=view;
    view=await api("dashboard/open",next);
    filter={...next,month:view.month};
    render();
    if (operation==="leads" && view.lead_source!=="company") message("实播记录已变动，请重新关联线索。",true);
    else if (operation==="leads") message(view.total.gross==null?"已核对，当前筛选下没有唯一匹配的来电。":"已更新来电数据。");
    else if (operation==="live" && old?.lead_source==="company" && view.lead_source!=="company") message("实播已更新，请重新关联飞书线索。");
    else message(operation==="live"?"飞书实播已更新。":"");
  } catch(err) {
    if (view) drawFilters();
    message(err.message || "读取失败，请重试。",true);
  } finally {
    $("board-content").inert=false;
    $("live-sync").disabled=false;
    $("lead-sync").disabled=!view?.updated;
    busy=false;
  }
}
for (const key in filters) $(key).onchange=()=>load({...filter,[key]:$(key).value ? $(key).value.slice(1) : null});
$("month").onchange=()=>load({month:$("month").value});
$("reset").onclick=()=>load({month:view.month});
$("lead-sync").onclick=()=>load(filter,"leads");
$("live-sync").onclick=()=>load(view?.updated ? filter : {},"live");
$("sort").onchange=()=>{showAll=false;drawRecords();};
$("clear-focus").onclick=()=>{focusGroup=null;showAll=false;drawCharts();drawRecords();};
$("show-more").onclick=()=>{showAll=!showAll;drawRecords();};
const initial=new URLSearchParams(location.search).get("month");
load(/^20\d{2}-(0[1-9]|1[0-2])$/.test(initial) ? {month:initial} : {});
