"use strict";
const el = id => document.getElementById(id);
const state = {rows: [], grid: {}, unreadable: [], points: [], index: null, version: 0};
const isDemo = () => el("dataset").value === "demo";
const assetRows = () => state.rows.filter(r => r.device === el("asset").value);
const fmt = (n, digits = 1) => n == null ? "—" : Number(n).toFixed(digits);
const time = iso => iso.slice(11, 16);
const stamp = iso => new Intl.DateTimeFormat("en-GB", {timeZone:"UTC", day:"2-digit", month:"short",
  year:"numeric", hour:"2-digit", minute:"2-digit", second:"2-digit", hour12:false}).format(new Date(iso));
const node = (tag, text, cls) => {
  const n = document.createElement(tag); n.textContent = text; if (cls) n.className = cls; return n;
};
const deliveryNames = {unneeded:"Not required", unconfigured:"Not configured", sent:"Sent",
  pending:"Pending", failed:"Failed", demo:"Demo only"};
function metric(name, value, unit, note) {
  const tile = node("div", "", "metric"), main = node("div", "", "value");
  main.append(node("b", value), node("small", unit));
  tile.append(node("div", name, "name"), main, node("div", note, "note"));
  return tile;
}
function renderOverview() {
  el("capture").hidden = isDemo();
  const rows = assetRows(), last = rows.at(-1);
  el("context").textContent = (isDemo() ? "Offline scenario" : "Simulated sensor") +
    (last ? "  ·  Latest asset reading " + stamp(last.observed_utc) + " UTC" : "  ·  Awaiting first asset reading");
  el("metrics").replaceChildren(
    metric("Asset power", fmt(last?.power_kw, 2), "kW", "Simulated load"),
    metric("Temperature", fmt(last?.temperature_c), "°C", last ? "Limit " + fmt(last.temp_limit_c) + " °C" : "Thermal sensor"),
    metric("Grid intensity", fmt(last?.grid_g_kwh, 0), "g CO₂/kWh", isDemo() ? "Scenario forecast at sample" : "NESO forecast at sample"),
    metric("Emissions rate", fmt(last?.est_carbon_kg_hr, 3), "kg CO₂/h", "Load × grid intensity ÷ 1,000")
  );
  el("conditionAsset").textContent = last ? last.device + "  /  " + time(last.observed_utc) + " UTC" : "No recorded asset";
  const condition = !last ? "Awaiting a reading" : last.breaches ? last.breaches + " breach" :
    last.grid_status === "available" ? "Within limits" : "Grid unavailable";
  el("condition").textContent = condition;
  el("condition").closest("section").dataset.state = !last ? "" : last.breaches ? "breach" :
    last.grid_status === "available" ? "ok" : "";
  const notes = [];
  if (last) {
    if (last.temperature_c >= last.temp_limit_c)
      notes.push("Temperature reached " + fmt(last.temperature_c) + " °C against a " + fmt(last.temp_limit_c) + " °C limit.");
    if (last.grid_g_kwh != null && last.grid_g_kwh >= last.grid_limit_g_kwh)
      notes.push("Grid intensity reached the " + fmt(last.grid_limit_g_kwh, 0) + " g CO₂/kWh threshold.");
    if (last.grid_g_kwh == null) notes.push("The forecast was unavailable for this sample.");
    if (!notes.length) notes.push("Temperature and grid intensity were within their configured limits at this reading.");
  } else notes.push("Run python pipeline.py to record an operational sample, or open Offline demo.");
  el("detail").textContent = notes.join(" ");
  el("meter").hidden = !last;
  if (last) {
    const low = Math.min(0, last.temperature_c, last.temp_limit_c), high = Math.max(100, last.temperature_c, last.temp_limit_c);
    const pct = v => (v-low)/(high-low)*100 + "%";
    el("fill").style.width = pct(last.temperature_c); el("limit").style.left = pct(last.temp_limit_c);
    el("tempvalue").textContent = fmt(last.temperature_c) + " °C";
    el("meterlo").textContent = low + " °C"; el("meterlimit").textContent = "Limit " + fmt(last.temp_limit_c) + " °C";
  }
  el("delivery").textContent = deliveryNames[last?.alert_status] || "—";
  renderChart(); renderTable();
}
function renderChart() {
  const grid = el("series").value === "grid", regional = grid && !isDemo();
  const rows = assetRows();
  const points = regional ? state.grid.points || [] :
    rows.map(r => [r.observed_utc, grid ? r.grid_g_kwh : r.est_carbon_kg_hr]);
  state.points = points.map(([s,v]) => ({s, t:Date.parse(s), v})); state.index = null;
  el("charttitle").textContent = grid ? "Regional grid intensity" : "Asset emissions rate";
  const days = points.length ? new Date(points[0][0]).toLocaleDateString("en-GB",{timeZone:"UTC",day:"numeric",month:"short"}) +
    " – " + new Date(points.at(-1)[0]).toLocaleDateString("en-GB",{timeZone:"UTC",day:"numeric",month:"short"}) : "";
  const cached = regional && state.grid.status === "cached";
  const regionLabel = cached ? "Scotland · last retrieved " + stamp(state.grid.fetched) + " UTC" : "Scotland · trailing 24 hours";
  el("chartsource").textContent = (regional ? regionLabel : isDemo() ? "Offline scenario" : "Recorded asset samples") +
    (days ? "  /  " + days : "");
  el("chartunit").textContent = grid ? "g CO₂/kWh" : "kg CO₂/h";
  el("legend").textContent = regional ? "NESO regional forecast" : grid ? "Simulated grid forecast" : "Estimated asset rate";
  el("coverage").textContent = regional ? (state.grid.status === "cached" ? "Cached · " : "") + points.length + " of 48 intervals" :
      points.filter(p => p[1] != null).length + " valid samples";
  drawChart();
}
function drawChart() {
  const canvas = el("plot"), ctx = canvas.getContext("2d");
  const w = canvas.clientWidth, h = canvas.clientHeight, dpr = window.devicePixelRatio || 1;
  if (!w || !h) return;
  canvas.width = Math.round(w*dpr); canvas.height = Math.round(h*dpr); ctx.scale(dpr,dpr);
  const pts = state.points, valid = pts.filter(p => p.v != null);
  ctx.font = '12px "Segoe UI",sans-serif'; ctx.fillStyle = "#526477"; el("pointervalue").textContent = "";
  if (!valid.length) {
    ctx.fillText(state.grid.status === "loading" && el("series").value === "grid" ? "Loading regional forecast…" : "No values available for this series.", 8,h/2); return;
  }
  const left = 40, right = w-20, top = 10, bottom = h-30;
  const ceiling = Math.max(1, ...valid.map(p => p.v));
  const order = 10**Math.floor(Math.log10(ceiling)), ymax = Math.ceil(ceiling/order)*order;
  const t0 = pts[0].t, span = pts.at(-1).t-t0;
  const x = p => span ? left + (right-left)*(p.t-t0)/span : (left+right)/2;
  const y = v => bottom - (bottom-top)*v/ymax;
  for (let i=0;i<=4;i++) {
    const v = i*ymax/4, yy = y(v);
    ctx.strokeStyle = "#e1e8ec"; ctx.beginPath(); ctx.moveTo(left,yy);ctx.lineTo(right,yy);ctx.stroke();
    ctx.textAlign = "right";ctx.fillStyle = "#546675";ctx.fillText(Number(v.toFixed(2)),left-7,yy+4);
  }
  const labels = Math.min(pts.length,w<420?3:5);
  for (let i=0;i<labels;i++) {
    const p = pts[labels===1 ? 0 : Math.round(i*(pts.length-1)/(labels-1))];
    ctx.textAlign = "center";ctx.fillText(time(p.s),x(p),h-9);
  }
  const regional = el("series").value==="grid" && !isDemo();
  let prev = null;
  for (const p of pts) {
    if (p.v != null && prev?.v != null && (!regional || p.t-prev.t <= 1800000)) {
      ctx.fillStyle = "#e7f0ff";ctx.beginPath();ctx.moveTo(x(prev),bottom);ctx.lineTo(x(prev),y(prev.v));
      if (regional) ctx.lineTo(x(p),y(prev.v));
      ctx.lineTo(x(p),y(p.v));ctx.lineTo(x(p),bottom);ctx.closePath();ctx.fill();
      ctx.strokeStyle="#255fc5";ctx.lineWidth=2.3;ctx.beginPath();ctx.moveTo(x(prev),y(prev.v));
      if (regional) ctx.lineTo(x(p),y(prev.v));
      ctx.lineTo(x(p),y(p.v));ctx.stroke();
    }
    prev=p;
  }
  for (const p of valid) {
    ctx.fillStyle="#215bcb";ctx.beginPath();ctx.arc(x(p),y(p.v),valid.length===1?5:2.1,0,2*Math.PI);ctx.fill();
  }
  const selected=pts[state.index];
  if (selected) {
    ctx.lineWidth=1;ctx.strokeStyle="#64778a";ctx.setLineDash([3,3]);ctx.beginPath();ctx.moveTo(x(selected),top);ctx.lineTo(x(selected),bottom);ctx.stroke();ctx.setLineDash([]);
    el("pointervalue").textContent=time(selected.s)+" UTC · "+(selected.v==null?"Unavailable":fmt(selected.v,el("series").value==="grid"?0:3)+" "+el("chartunit").textContent);
  }
}
function renderTable() {
  const mode=el("filter").value, rows=assetRows().filter(r => mode==="all" ||
    (mode==="breach" && r.breaches) || (mode==="missing" && r.grid_status!=="available") ||
    (mode==="failed" && ["pending","failed"].includes(r.alert_status))).reverse();
  el("logcount").textContent=rows.length+" "+(rows.length===1?"reading":"readings")+" · newest first";
  const body=document.createDocumentFragment(), opts=document.createDocumentFragment();
  for(const r of rows) {
    const tr=node("tr","");
    for(const cell of [stamp(r.observed_utc),r.device,fmt(r.power_kw,2)+" kW",fmt(r.temperature_c)+" °C",
      r.grid_g_kwh==null?"—":fmt(r.grid_g_kwh,0)+" g CO₂/kWh",r.est_carbon_kg_hr==null?"—":fmt(r.est_carbon_kg_hr,3)+" kg CO₂/h"])
      tr.append(node("td",cell));
    const status=node("td","");status.append(node("span",r.breaches || (r.grid_status==="available"?"Within limits":"Grid unavailable"),"badge"+(r.breaches?" warn":"")));
    tr.append(status);body.append(tr);opts.append(new Option(stamp(r.observed_utc)+" · "+r.device,r.sample_id));
  }
  const saved=el("recordsel").value;el("recordsel").replaceChildren(opts);
  if(rows.some(r=>r.sample_id===saved)) el("recordsel").value=saved;
  el("rows").replaceChildren(body);el("record").hidden=!rows.length;el("logempty").hidden=!!rows.length;
  el("logempty").textContent="No readings match this view.";renderDetails();
}
function renderDetails() {
  const r=state.rows.find(r=>r.sample_id===el("recordsel").value);
  el("fields").replaceChildren();
  if(r) for(const [k,v] of Object.entries(r)) el("fields").append(node("dt",k.replaceAll("_"," ")),node("dd",v==null||v===""?"—":v));
}
async function get(path) {
  const response=await fetch(path,{cache:"no-store"});if(!response.ok) throw Error(response.status);return response.json();
}
async function refresh(reset=false) {
  const version=++state.version, demo=isDemo(), asset=el("asset").value;
  if(reset) {state.rows=[];state.grid={status:"loading"};el("asset").replaceChildren();renderOverview();}
  try {
    const data=await get(demo?"/api/demo":"/api/operational");
    if(version!==state.version) return;
    state.rows=data.readings;
    const assets=[...new Set(state.rows.map(r=>r.device))].sort();
    el("asset").replaceChildren(...assets.map(a=>new Option(a,a)));
    if(assets.includes(asset)) el("asset").value=asset;
    el("notice").hidden=!data.unreadable.length;el("notice").textContent="Some SQLite snapshots could not be read: "+data.unreadable.join(", ");
    renderOverview();
    if(!demo) {
      const grid=await get("/api/grid");if(version!==state.version) return;
      state.grid=grid;
      renderChart();
      if(state.grid.status==="unavailable"){el("notice").hidden=false;el("notice").textContent="Regional forecast history is unavailable. Stored asset readings are shown below.";}
    }
  } catch {
    if(version===state.version){el("notice").hidden=false;el("notice").textContent="Could not refresh the local dashboard. Check that the server is running.";}
  }
}
el("capture").addEventListener("click",async () => {
  const button=el("capture");button.disabled=true;button.textContent="Capturing…";
  try {
    const response=await fetch("/api/capture",{method:"POST",headers:{"X-Telemetry-Action":"capture"}});
    if (response.status === 409) {
      el("notice").hidden = false;
      el("notice").textContent = "Another capture is in progress. Check the reading log after the next refresh.";
      return;
    }
    if(!response.ok) throw Error(response.status);
    const row=await response.json();
    if(!isDemo()) {
      await refresh();
      if(!isDemo() && state.rows.some(r=>r.device===row.device)) {
        el("asset").value=row.device;renderOverview();
      }
    }
  } catch {
    el("notice").hidden=false;el("notice").textContent="Capture could not be confirmed. Check the reading log before trying again.";
  } finally {button.disabled=false;button.textContent="Capture reading";}
});
el("dataset").addEventListener("change",()=>refresh(true));
el("asset").addEventListener("change",renderOverview);el("series").addEventListener("change",renderChart);
el("filter").addEventListener("change",renderTable);el("recordsel").addEventListener("change",renderDetails);
el("plot").addEventListener("pointermove",e=>{
  if(!state.points.length)return;
  const box=e.target.getBoundingClientRect(),f=Math.max(0,Math.min(1,(e.clientX-box.left-40)/(box.width-60)));
  const t=state.points[0].t+f*(state.points.at(-1).t-state.points[0].t);
  state.index=state.points.reduce((best,p,i)=>Math.abs(p.t-t)<Math.abs(state.points[best].t-t)?i:best,0);drawChart();
});
el("plot").addEventListener("pointerleave",()=>{state.index=null;drawChart();});
el("plot").addEventListener("keydown",e=>{
  if(!state.points.length || !["ArrowLeft","ArrowRight"].includes(e.key))return;
  e.preventDefault();state.index=Math.max(0,Math.min(state.points.length-1,(state.index??-1)+(e.key==="ArrowRight"?1:-1)));drawChart();
});
new ResizeObserver(drawChart).observe(el("plot").parentElement);
if (new URLSearchParams(location.search).get("dataset") === "demo") el("dataset").value = "demo";
refresh(true);setInterval(()=>refresh(),60000);
