"use strict";
/* 立创EDA 器件选择器前端。
 * 在 KiCad 10 原理图编辑器“远程符号”面板中运行时，通过 window.kicad.postMessage 与 KiCad 通信
 * （协议见 KiCad 源码 eeschema/widgets/panel_remote_symbol.cpp，RPC 版本 1）。
 * 在普通浏览器中运行时，“导入到库”调用本地服务写入库文件。
 */
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = { keyword: "", page: 1, size: 20, total: 0, items: [], selected: null, view: "sym", status: null, preview: {} };

/* ------------------------------------------------------------------ KiCad RPC */
const kicad = { session: null, msgId: 0, pending: new Map(), version: "" };

function bridgeAvailable() {
  return !!(window.kicad && typeof window.kicad.postMessage === "function");
}

window.kiclient = {
  postMessage(text) {
    let msg;
    try { msg = typeof text === "string" ? JSON.parse(text) : text; } catch (e) { return; }
    if (!msg || typeof msg !== "object") return;
    if (msg.command === "NEW_SESSION" && msg.response_to === undefined) {
      kicad.session = msg.session_id;
      kicad.msgId = 0;
      kicad.version = (msg.parameters && msg.parameters.client_version) || "";
      updateConn();
      return;
    }
    if (msg.response_to !== undefined && kicad.pending.has(msg.response_to)) {
      const { resolve, reject } = kicad.pending.get(msg.response_to);
      kicad.pending.delete(msg.response_to);
      if (msg.status === "OK") resolve(msg);
      else reject(new Error(msg.error_message || msg.error_code || "KiCad 返回错误"));
    }
  },
};

function kicadSend(command, parameters, data) {
  if (!bridgeAvailable() || !kicad.session) return Promise.reject(new Error("未连接到 KiCad"));
  const id = ++kicad.msgId;
  const env = { version: 1, session_id: kicad.session, message_id: id, command, parameters: parameters || {} };
  if (data) env.data = data;
  return new Promise((resolve, reject) => {
    kicad.pending.set(id, { resolve, reject });
    setTimeout(() => {
      if (kicad.pending.has(id)) { kicad.pending.delete(id); reject(new Error("KiCad 无响应")); }
    }, 120000);
    window.kicad.postMessage(JSON.stringify(env));
  });
}

function connected() { return bridgeAvailable() && !!kicad.session; }

function updateConn() {
  const el = $("#conn");
  if (connected()) {
    el.textContent = "KiCad " + (kicad.version || "") + " 已连接";
    el.className = "conn ok";
  } else if (state.status && state.status.pcbnew) {
    el.textContent = "PCB 编辑器";
    el.className = "conn ok";
  } else {
    el.textContent = bridgeAvailable() ? "等待 KiCad…" : "浏览器模式";
    el.className = "conn";
  }
  renderResults();
}

/* ------------------------------------------------------------------ helpers */
async function api(path, opts) {
  const r = await fetch(path, opts);
  let j;
  try { j = await r.json(); } catch (e) { throw new Error("服务返回异常 (" + r.status + ")"); }
  if (!j.ok) throw new Error(j.error || "请求失败");
  return j;
}

let toastTimer = null;
/* ms = 0：一直显示，点击关闭（用于需要照着操作的提示） */
function toast(text, kind = "", ms = 4000) {
  const el = $("#toast");
  el.textContent = text + (ms === 0 ? "\n（点击关闭）" : "");
  el.className = "toast " + kind + (ms === 0 ? " sticky" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  if (ms > 0) toastTimer = setTimeout(() => (el.hidden = true), ms);
}
$("#toast").addEventListener("click", () => { $("#toast").hidden = true; });

const unitLetter = (n) => {  // KiCad 单元字母：1→A … 26→Z, 27→AA
  let s = "";
  for (; n > 0; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + ((n - 1) % 26)) + s;
  return s;
};

/* KiCad 的远程放置只会放第 1 个单元（placeOneOnly），多页器件要告诉用户如何放其余页 */
function multiUnitHint(units, symbol) {
  if (!units || units < 2) return "";
  return `\n\n该器件共 ${units} 页（单元 A–${unitLetter(units)}），KiCad 只自动放置第 1 页（A）。其余页：\n` +
    `· 放下后右键该符号 → 符号单元 → 放置单元 B/C/…；或\n` +
    `· 按 A 打开“添加符号”，选择 ${symbol}，勾选“放置所有单元”后依次放置全部页。`;
}

const img = (u) => "/api/image?url=" + encodeURIComponent(u);
const fmtPrice = (p) => "¥" + (p >= 1 ? p.toFixed(2) : p.toFixed(4).replace(/0+$/, "").replace(/\.$/, ""));
/* 外部链接一律交给本地服务用系统默认浏览器打开。
 * KiCad 远程符号面板会把 window.open 改成在面板内跳转，直接打开会让选择器页面被替换掉。 */
async function openExternal(u) {
  if (!u || !/^https?:\/\//i.test(u)) return;
  try {
    await api("/api/open_url", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: u }) });
    toast("已在系统默认浏览器中打开", "", 2000);
  } catch (e) {
    if (bridgeAvailable()) toast("无法打开浏览器：" + e.message, "err");
    else window.open(u, "_blank", "noopener");  // 普通浏览器中的兜底
  }
}

/* ------------------------------------------------------------------ theme */
const THEMES = ["auto", "light", "dark"];
const THEME_LABEL = { auto: "主题：跟随 KiCad/系统", light: "主题：浅色", dark: "主题：深色" };
const THEME_ICON = { auto: "◐", light: "☀", dark: "☾" };

function themeMode() {
  try { return THEMES.includes(localStorage.getItem("lceda.theme")) ? localStorage.getItem("lceda.theme") : "auto"; }
  catch (e) { return "auto"; }
}

function applyTheme(mode) {
  const root = document.documentElement;
  const t = mode === "auto" ? root.getAttribute("data-kicad-theme") : mode;
  if (t === "light" || t === "dark") root.setAttribute("data-theme", t); else root.removeAttribute("data-theme");
  const b = $("#btnTheme");
  b.textContent = THEME_ICON[mode];
  b.title = THEME_LABEL[mode] + "（点击切换）";
}

$("#btnTheme").addEventListener("click", () => {
  const next = THEMES[(THEMES.indexOf(themeMode()) + 1) % THEMES.length];
  try { localStorage.setItem("lceda.theme", next); } catch (e) { /* 无存储时只对本次生效 */ }
  applyTheme(next);
  toast(THEME_LABEL[next], "", 1500);
});
applyTheme(themeMode());

document.addEventListener("click", (ev) => {
  const a = ev.target.closest("a[data-external]");
  if (!a) return;
  ev.preventDefault();
  openExternal(a.href);
});

/* ------------------------------------------------------------------ 目录树 */
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* 忽略 */ } },
};
const narrow = () => window.matchMedia("(max-width: 720px)").matches;
const fmtCount = (n) => (n >= 10000 ? (n / 10000).toFixed(n >= 100000 ? 0 : 1) + "万" : String(n || ""));

/* 宽界面：目录固定在左侧，可收起（记住选择）；窄界面（KiCad 停靠面板）：目录作为浮层，默认隐藏 */
function setCatsVisible(show) {
  if (narrow()) { $("#cats").classList.toggle("open", show); return; }
  $("#cats").classList.toggle("hide", !show);
  store.set("lceda.cats", show ? "1" : "0");
}
const catsVisible = () => (narrow() ? $("#cats").classList.contains("open") : !$("#cats").classList.contains("hide"));
$("#btnCats").addEventListener("click", () => setCatsVisible(!catsVisible()));
$("#cats").classList.toggle("hide", store.get("lceda.cats", "1") !== "1");
document.addEventListener("pointerdown", (ev) => {  // 窄界面：点浮层外关闭目录
  if (narrow() && $("#cats").classList.contains("open") && !ev.target.closest("#cats, #btnCats")) {
    $("#cats").classList.remove("open");
  }
});

async function loadCatalog() {
  try {
    state.tree = (await api("/api/catalog")).tree;
    renderTree();
  } catch (e) {
    $("#catTree").innerHTML = `<div class="pad muted">目录加载失败：${esc(e.message)}<br>
      <button class="btn small" id="catRetry">重试</button></div>`;
    $("#catRetry").addEventListener("click", loadCatalog);
  }
}

function renderTree() {
  const f = $("#catFilter").value.trim().toLowerCase();
  const hit = (c) => !f || c.name.toLowerCase().includes(f) || c.name_en.toLowerCase().includes(f);
  const cur = state.cat && String(state.cat.id);
  const row = (c, kid, parent) => `<div class="crow ${kid ? "kid" : ""} ${cur === String(c.id) ? "active" : ""}"
      data-cat="${c.id}" ${parent ? `data-parent="${parent.id}"` : ""} title="${esc(c.name)}  ${esc(c.name_en)}  (${c.count})">
      ${kid ? "" : '<span class="tw" data-tw>▶</span>'}<span class="cn">${esc(c.name)}</span><span class="cc">${fmtCount(c.count)}</span></div>`;
  $("#catTree").innerHTML = (state.tree || []).map((c) => {
    const kids = hit(c) ? c.children : c.children.filter(hit);
    if (f && !hit(c) && !kids.length) return "";
    const open = f ? true : state.openCats.has(String(c.id));
    return `<div class="cnode ${open ? "open" : ""}">${row(c, false)}${open ? kids.map((k) => row(k, true, c)).join("") : ""}</div>`;
  }).join("") || '<div class="pad muted">没有匹配的目录</div>';
}

function findCat(id) {
  for (const c of state.tree || []) {
    if (String(c.id) === String(id)) return { id: c.id, name: c.name, path: c.name };
    for (const k of c.children) if (String(k.id) === String(id)) return { id: k.id, name: k.name, path: c.name + " › " + k.name };
  }
  return null;
}

$("#catTree").addEventListener("click", (ev) => {
  const r = ev.target.closest(".crow");
  if (!r) return;
  const id = r.dataset.cat;
  if (ev.target.closest("[data-tw]")) {  // 只展开/收起
    state.openCats.has(id) ? state.openCats.delete(id) : state.openCats.add(id);
    renderTree();
    return;
  }
  if (!r.dataset.parent) state.openCats.add(id);
  state.cat = findCat(id);
  renderTree();
  if (narrow()) setCatsVisible(false);
  runQuery(1);
});
$("#catFilter").addEventListener("input", renderTree);

/* ------------------------------------------------------------------ 查询（筛选/排序全部交给立创服务器） */
Object.assign(state, {
  tree: null, openCats: new Set(), cat: null, queried: false, seq: 0,
  ctxKey: null,   // 关键字+目录；变化时重新获取筛选列
  facets: [],     // 筛选列 [{key,title,values:[{name,value}]}]
  sel: {},        // 已应用的选择 {key: [value]}
  pending: {},    // 正在编辑、尚未应用的选择
  aggKey: "",     // facets/avail 对应的已应用选择
  avail: null,    // 已应用选择下仍可选的值（置灰用）
  liveAvail: null, // 未应用选择下的实时可选值（目录浏览时）
  sort: "",
});

const selCount = (s) => Object.values(s).reduce((n, v) => n + v.length, 0);
const normSel = (s) => {
  const o = {};
  Object.keys(s).sort().forEach((k) => { if (s[k] && s[k].length) o[k] = [...s[k]].sort(); });
  return JSON.stringify(o);
};

function showHint(html) {
  state.queried = false;
  state.items = [];
  $("#facetBox").hidden = true;
  $("#sortbar").hidden = true;
  $("#pager").hidden = true;
  $("#results").innerHTML = `<div class="empty">${html}</div>`;
}

async function runQuery(page = 1) {
  const kw = state.keyword;
  if (!kw && !state.cat) {
    showHint("在左侧选择目录浏览，或输入关键字搜索。");
    return;
  }
  const ctxKey = kw + "|" + (state.cat ? state.cat.id : "");
  const newCtx = ctxKey !== state.ctxKey;
  if (newCtx) { state.sel = {}; state.pending = {}; state.avail = null; state.liveAvail = null; }
  const selKey = normSel(state.sel);
  const aggs = newCtx || selKey !== state.aggKey;  // 翻页/排序不需要重新聚合
  state.page = page;
  state.size = parseInt($("#pSize").value, 10) || 20;
  const q = new URLSearchParams({ keyword: kw, page, size: state.size, aggs: aggs ? 1 : 0 });
  if (state.cat) q.set("catalog", state.cat.id);
  if (selCount(state.sel)) q.set("sel", JSON.stringify(state.sel));
  if (state.sort) q.set("sort", state.sort);
  if ($("#fStock").checked) q.set("stock", 1);
  if ($("#fDisc").checked) q.set("discount", 1);
  if ($("#pMin").value) q.set("pmin", $("#pMin").value);
  if ($("#pMax").value) q.set("pmax", $("#pMax").value);
  const seq = ++state.seq;
  $("#results").innerHTML = `<div class="empty"><span class="spin"></span> ${kw ? "搜索" : "加载"}中…</div>`;
  renderCtx();
  try {
    const j = await api("/api/search?" + q);
    if (seq !== state.seq) return;  // 已有更新的请求
    state.items = j.items;
    state.total = j.total;
    state.mode = j.mode;
    state.queried = true;
    if (newCtx) {
      state.ctxKey = ctxKey;
      state.facets = j.facets || [];
      buildFacets();
    }
    if (aggs) {
      state.aggKey = selKey;
      state.avail = selCount(state.sel) ? j.available : null;
      state.liveAvail = null;
    }
    $("#facetBox").hidden = false;
    $("#sortbar").hidden = false;
    refreshFacets();
    renderSortbar();
    renderPager();
    renderResults();
    $("#results").scrollTop = 0;
  } catch (e) {
    if (seq !== state.seq) return;
    $("#results").innerHTML = `<div class="empty">查询失败：${esc(e.message)}</div>`;
  }
}

function renderCtx() {
  const parts = [];
  if (state.keyword) parts.push(`<span class="ctag"><span>关键字：${esc(state.keyword)}</span><button data-x="kw" title="清除关键字">✕</button></span>`);
  if (state.cat) parts.push(`<span class="ctag"><span>目录：${esc(state.cat.path)}</span><button data-x="cat" title="${state.keyword ? "在全部目录中搜索" : "清除目录"}">✕</button></span>`);
  $("#ctx").innerHTML = parts.join("");
}

$("#ctx").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-x]");
  if (!b) return;
  if (b.dataset.x === "kw") { state.keyword = ""; $("#kw").value = ""; }
  else { state.cat = null; renderTree(); }
  runQuery(1);
});

/* 筛选列：结构只在关键字/目录变化时重建，点击只更新样式（保留各列的滚动位置和过滤文字） */
function buildFacets() {
  $("#facets").innerHTML = state.facets.map((f, fi) => `
    <div class="fcol" data-fi="${fi}">
      <div class="ftitle" title="${esc(f.title)}">${esc(f.title)} <span class="n"></span></div>
      ${f.values.length > 8 ? '<input class="ffilter" type="search" placeholder="过滤" autocomplete="off">' : ""}
      <div class="fvals" ${f.values.length > 8 ? "" : 'style="border-top:1px solid var(--line);border-radius:4px"'}>
        ${f.values.map((v, vi) => `<div class="fv" data-vi="${vi}" title="${esc(v.name)}">${esc(v.name)}</div>`).join("")}
      </div>
    </div>`).join("") || '<div class="muted small">该结果没有可用的筛选列</div>';
}

function refreshFacets() {
  const av = state.liveAvail || state.avail;
  document.querySelectorAll("#facets .fcol").forEach((col) => {
    const f = state.facets[col.dataset.fi];
    const pend = state.pending[f.key] || [];
    // 本列已有选择时不置灰（同列多选为“或”）；接口没有返回该列时也不置灰
    const ok = av && !pend.length && Array.isArray(av[f.key]) ? new Set(av[f.key]) : null;
    col.querySelectorAll(".fv").forEach((el) => {
      const v = f.values[el.dataset.vi].value;
      const sel = pend.includes(v);
      el.classList.toggle("sel", sel);
      el.classList.toggle("dis", !sel && !!ok && !ok.has(v));
    });
    col.querySelector(".n").textContent = pend.length ? `(${pend.length})` : "";
  });
  const chips = [];
  state.facets.forEach((f) => (state.pending[f.key] || []).forEach((v) => {
    const name = (f.values.find((x) => x.value === v) || { name: v }).name;
    const applied = (state.sel[f.key] || []).includes(v);
    chips.push(`<span class="chip ${applied ? "" : "pending"}" title="${applied ? "" : "未应用"}"><span>${esc(f.title)}: ${esc(name)}</span>` +
      `<button data-k="${esc(f.key)}" data-v="${esc(v)}" title="移除">✕</button></span>`);
  }));
  Object.keys(state.sel).forEach((k) => (state.sel[k] || []).forEach((v) => {
    if (!(state.pending[k] || []).includes(v)) {
      const f = state.facets.find((x) => x.key === k) || { title: k, values: [] };
      const name = (f.values.find((x) => x.value === v) || { name: v }).name;
      chips.push(`<span class="chip pending" title="将在应用后移除"><s>${esc(f.title)}: ${esc(name)}</s></span>`);
    }
  }));
  $("#chips").innerHTML = chips.join("");
  const dirty = normSel(state.pending) !== normSel(state.sel);
  $("#fApply").disabled = !dirty;
  $("#fClear").disabled = !selCount(state.pending) && !selCount(state.sel);
}

let liveTimer = null;
function togglePending(key, value, on) {
  const cur = new Set(state.pending[key] || []);
  if (on === undefined) on = !cur.has(value);
  on ? cur.add(value) : cur.delete(value);
  state.pending = { ...state.pending, [key]: [...cur] };
  if (!state.pending[key].length) delete state.pending[key];
  refreshFacets();
  // 目录浏览时向立创询问在这些条件下哪些值仍可选（与立创EDA一致的置灰效果）
  clearTimeout(liveTimer);
  if (state.mode === "list" && state.cat) {
    liveTimer = setTimeout(async () => {
      const snap = normSel(state.pending);
      try {
        const j = await api(`/api/available?catalog=${encodeURIComponent(state.cat.id)}&sel=${encodeURIComponent(JSON.stringify(state.pending))}`);
        if (snap === normSel(state.pending)) { state.liveAvail = selCount(state.pending) ? j.available : null; refreshFacets(); }
      } catch (e) { /* 只是提示 */ }
    }, 350);
  }
}

$("#facets").addEventListener("click", (ev) => {
  const el = ev.target.closest(".fv");
  if (!el || el.classList.contains("dis")) return;
  const f = state.facets[el.closest(".fcol").dataset.fi];
  togglePending(f.key, f.values[el.dataset.vi].value);
});
$("#facets").addEventListener("dblclick", (ev) => {  // 双击：选中并立即应用
  const el = ev.target.closest(".fv");
  if (!el || el.classList.contains("dis")) return;
  const f = state.facets[el.closest(".fcol").dataset.fi];
  togglePending(f.key, f.values[el.dataset.vi].value, true);
  applyFilters();
});
$("#facets").addEventListener("input", (ev) => {
  if (!ev.target.classList.contains("ffilter")) return;
  const t = ev.target.value.trim().toLowerCase();
  ev.target.closest(".fcol").querySelectorAll(".fv").forEach((el) => {
    el.hidden = !!t && !el.textContent.toLowerCase().includes(t);
  });
});
$("#chips").addEventListener("click", (ev) => {
  const b = ev.target.closest("button[data-k]");
  if (b) togglePending(b.dataset.k, b.dataset.v, false);
});

function applyFilters() {
  clearTimeout(liveTimer);
  state.sel = JSON.parse(JSON.stringify(state.pending));
  runQuery(1);
}
$("#fApply").addEventListener("click", applyFilters);
$("#fClear").addEventListener("click", () => {
  state.pending = {};
  state.liveAvail = null;
  if (selCount(state.sel)) applyFilters(); else refreshFacets();
});

function setFacetsOpen(open, save = true) {
  $("#facetWrap").hidden = !open;
  $("#btnFacets").textContent = open ? "筛选 ▴" : "筛选 ▾";
  if (save) store.set("lceda.facets", open ? "1" : "0");
}
$("#btnFacets").addEventListener("click", () => setFacetsOpen($("#facetWrap").hidden));
setFacetsOpen(store.get("lceda.facets", "1") === "1", false);

/* 排序栏：价格 ↑→↓→默认；库存 ↓→↑→默认；销量 ↓→默认 */
const SORT_CYCLE = { price: ["price_asc", "price_desc"], stock: ["stock_desc", "stock_asc"], sales: ["sales_desc"] };
function renderSortbar() {
  document.querySelectorAll(".sbtn").forEach((b) => {
    const cyc = SORT_CYCLE[b.dataset.s];
    const on = cyc.includes(state.sort);
    b.classList.toggle("on", on);
    b.querySelector("i").textContent = on ? (state.sort.endsWith("asc") ? "↑" : "↓") : "⇅";
  });
  $("#count").textContent = state.total;
}
document.querySelectorAll(".sbtn").forEach((b) => b.addEventListener("click", () => {
  const cyc = SORT_CYCLE[b.dataset.s];
  const i = cyc.indexOf(state.sort);
  state.sort = i < 0 ? cyc[0] : (cyc[i + 1] || "");
  runQuery(1);
}));
$("#priceForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const a = parseFloat($("#pMin").value), b = parseFloat($("#pMax").value);
  if (!isNaN(a) && !isNaN(b) && a > b) { toast("价格区间下限大于上限"); return; }
  runQuery(1);
});
["#fStock", "#fDisc"].forEach((s) => $(s).addEventListener("change", () => runQuery(1)));

function renderPager() {
  $("#pager").hidden = false;
  const pages = Math.max(1, Math.ceil(state.total / state.size));
  $("#pPage").value = state.page;
  $("#pPage").max = pages;
  $("#pTotal").textContent = `总计 ${state.total} 条 | ${pages} 页`;
  $("#pPrev").disabled = state.page <= 1;
  $("#pNext").disabled = state.page >= pages;
}

function renderResults() {
  if (!state.queried) return;
  const list = state.items;
  if (!list.length) {
    $("#results").innerHTML = state.keyword && state.cat
      ? `<div class="empty">在「${esc(state.cat.name)}」中没有找到“${esc(state.keyword)}”。
         <a href="#" id="searchAll">在全部目录中搜索</a></div>`
      : '<div class="empty">没有符合条件的器件</div>';
    const a = $("#searchAll");
    if (a) a.addEventListener("click", (e) => { e.preventDefault(); state.cat = null; renderTree(); runQuery(1); });
    return;
  }
  const pcb = state.status && state.status.pcbnew;
  $("#results").innerHTML = list.map((it) => {
    const cls = /basic/i.test(it.jlc_class) ? "basic" : it.jlc_class ? "ext" : "";
    const clsText = /basic/i.test(it.jlc_class) ? "基础库" : it.jlc_class ? "扩展库" : "";
    const prices = it.prices.slice(0, 5).map((p) =>
      `<div class="tier"><span class="q">${p.qty}+:</span><span class="p">${fmtPrice(p.price)}</span></div>`).join("");
    const ds = it.datasheet || it.pdf;
    const dis = it.has_device ? "" : "disabled";
    let buttons = "";
    if (connected()) {
      buttons = `<button class="btn orange" data-act="place" ${dis}>放置</button>
                 <button class="btn" data-act="download" ${dis} title="只下载到库，不放置">下载</button>`;
    } else if (pcb) {
      buttons = `<button class="btn orange" data-act="pcb" ${dis}>放置到PCB</button>
                 <button class="btn" data-act="import" ${dis}>导入到库</button>`;
    } else {
      buttons = `<button class="btn orange" data-act="import" ${dis}>导入到库</button>`;
    }
    return `<div class="card ${state.selected === it.code ? "sel" : ""}" data-code="${esc(it.code)}">
      ${it.images.length ? `<img class="img" loading="lazy" src="${img(it.images[0])}" alt="" data-act="preview">`
                         : '<div class="noimg">无图片</div>'}
      <div class="mid">
        <div class="t1">
          <span class="mpn" data-act="preview" title="预览符号和封装">${esc(it.model || it.code)}</span>
          ${it.catalog ? `<span class="tag">${esc(it.catalog)}</span>` : ""}
          ${clsText ? `<span class="tag ${cls}">${clsText}</span>` : ""}
          ${it.has_device ? "" : '<span class="tag warn">无器件模型</span>'}
        </div>
        <div class="kv">
          <div><span>封装：</span>${esc(it.package)}</div>
          <div><span>编号：</span>${esc(it.code)}</div>
          <div><span>品牌：</span>${esc(it.brand)}</div>
          <div><span>立创元件名：</span>${esc(it.name)}</div>
        </div>
        <div class="desc" title="${esc(it.description)}">${it.description ? "描述：" + esc(it.description) : ""}</div>
        <div class="links">
          ${ds ? `<a href="${esc(ds)}" data-act="ds" title="在系统浏览器中打开">数据手册</a>` : ""}
          ${it.product_url ? `<a href="${esc(it.product_url)}" data-act="mall" title="在系统浏览器中打开">商城页面</a>` : ""}
        </div>
      </div>
      <div class="side">
        <div class="prices">${prices || '<span class="muted">暂无价格</span>'}</div>
        <div class="stock">商城库存：<b>${it.stock}</b></div>
        ${it.package_number ? `<div class="stock"><b>${it.package_number}</b>${esc(it.stock_unit)}/${esc(it.package_unit)}</div>` : ""}
        <div class="actions">${buttons}</div>
      </div>
    </div>`;
  }).join("");
}

/* ------------------------------------------------------------------ actions */
function itemByCode(code) { return state.items.find((i) => i.code === code); }

async function showPreview(code) {
  if (state.selected !== code) state.unit = 0;
  state.selected = code;
  document.querySelectorAll(".card").forEach((c) => c.classList.toggle("sel", c.dataset.code === code));
  const it = itemByCode(code);
  if ($("#detail").hidden) { $("#detail").hidden = false; restoreDetailSize(); }
  $("#dTitle").textContent = (it && it.model) || code;
  $("#dView").innerHTML = '<span class="spin"></span>';
  $("#dInfo").innerHTML = "";
  try {
    const p = state.preview[code] || (state.preview[code] = await api("/api/preview/" + encodeURIComponent(code)));
    if (state.selected !== code) return;
    renderPreview(p);
  } catch (e) {
    $("#dView").innerHTML = `<div class="muted" style="padding:12px">${esc(e.message)}</div>`;
  }
}

function renderPreview(p) {
  const n = p.symbol_svgs.length;
  state.unit = Math.min(Math.max(state.unit || 0, 0), n - 1);
  const pager = $("#dPages");
  if (state.view === "sym" && n > 1) {
    pager.hidden = false;
    pager.innerHTML = p.symbol_svgs.map((_, i) =>
      `<button class="dpage ${i === state.unit ? "active" : ""}" data-u="${i}" title="第 ${i + 1} 页 (单元 ${unitLetter(i + 1)})">${i + 1}</button>`).join("");
  } else {
    pager.hidden = true;
  }
  $("#dView").innerHTML = state.view === "sym" ? p.symbol_svgs[state.unit] : p.footprint_svg;
  initZoom();
  const i = p.info;
  $("#dInfo").innerHTML = `
    <div><b>${esc(i.title)}</b> (${esc(i.code)})</div>
    <div class="muted">${esc(i.description)}</div>
    <div>符号：${p.units > 1 ? `<b>${p.units} 页</b>（单元 A–${unitLetter(p.units)}）` : "1 页"}，${p.pins} 个引脚，位号前缀 ${esc(i.prefix)}</div>
    <div>封装：${esc(p.footprint)}，${p.pads} 个焊盘，${p.has_3d ? "含 3D 模型" : "无 3D 模型"}</div>
    <div>制造商：${esc(i.manufacturer)}</div>`;
}

async function doPlace(code, mode, btn) {
  const old = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = '<span class="spin"></span>';
  try {
    const want3d = !(state.status && state.status.config && state.status.config.include_3d === false);
    if (mode === "place" || mode === "download") {
      const pay = await api(`/api/kicad10/${encodeURIComponent(code)}?3d=${want3d ? 1 : 0}`);
      await kicadSend(mode === "place" ? "PLACE_COMPONENT" : "DL_COMPONENT", { library: pay.library }, pay.data);
      const extra = pay.notes.length ? "\n" + pay.notes.join("\n") : "";
      const hint = mode === "place" ? multiUnitHint(pay.units, pay.symbol) : "";
      const pages = pay.units > 1 ? `（共 ${pay.units} 页）` : "";
      toast((mode === "place" ? "已导入，请在原理图中点击放置：" : "已下载到库：") + pay.symbol + pages + extra + hint,
        "ok", hint ? 0 : 6000);
    } else if (mode === "import") {
      const r = await api("/api/import/" + encodeURIComponent(code), { method: "POST" });
      toast(`已导入 ${r.symbol}${r.units > 1 ? `（共 ${r.units} 页，单元 A–${unitLetter(r.units)}）` : ""}\n封装 ${r.footprint}${r.model ? "\n3D " + r.model : ""}` +
        (r.tables_changed ? "\n已注册库表，首次使用需重启 KiCad" : "") +
        (r.notes.length ? "\n" + r.notes.join("\n") : ""), "ok", 8000);
    } else if (mode === "pcb") {
      const r = await api("/api/place_pcb/" + encodeURIComponent(code), { method: "POST" });
      toast(r.placed || ("已放置 " + r.footprint), "ok", 6000);
    }
  } catch (e) {
    toast("失败：" + e.message, "err", 8000);
  } finally {
    btn.disabled = false;
    btn.innerHTML = old;
  }
}

$("#results").addEventListener("click", (ev) => {
  const t = ev.target.closest("[data-act]");
  const card = ev.target.closest(".card");
  if (!t || !card) return;
  ev.preventDefault();
  const code = card.dataset.code;
  const it = itemByCode(code);
  switch (t.dataset.act) {
    case "preview": showPreview(code); break;
    case "ds": openExternal(it.datasheet || it.pdf); break;
    case "mall": openExternal(it.product_url); break;
    default: doPlace(code, t.dataset.act, t);
  }
});

/* ------------------------------------------------------------------ 预览缩放/平移
 * 预览 SVG 自带 viewBox，缩放与平移直接修改 viewBox，任意倍数都保持矢量清晰。 */
const zoom = { svg: null, fit: null, vb: null };
const MIN_ZOOM = 0.2, MAX_ZOOM = 400;

function initZoom() {
  const svg = $("#dView svg");
  zoom.svg = svg;
  if (!svg || !svg.viewBox || !svg.viewBox.baseVal) { $("#zPct").textContent = "—"; return; }
  const v = svg.viewBox.baseVal;
  zoom.fit = [v.x, v.y, v.width, v.height];
  zoom.vb = [...zoom.fit];
  setViewBox();
}

function setViewBox() {
  if (!zoom.svg) return;
  zoom.svg.setAttribute("viewBox", zoom.vb.join(" "));
  $("#zPct").textContent = Math.round((zoom.fit[2] / zoom.vb[2]) * 100) + "%";
}

/* 屏幕坐标 → SVG 坐标（考虑 preserveAspectRatio 的留白） */
function svgPoint(cx, cy) {
  const m = zoom.svg.getScreenCTM();
  if (!m) return null;
  const pt = zoom.svg.createSVGPoint();
  pt.x = cx; pt.y = cy;
  return pt.matrixTransform(m.inverse());
}

function zoomBy(f, cx, cy) {
  if (!zoom.svg) return;
  const [x, y, w, h] = zoom.vb;
  const lv = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, zoom.fit[2] / (w / f)));  // 限制缩放倍数
  f = (lv * w) / zoom.fit[2];
  let p = cx === undefined ? null : svgPoint(cx, cy);
  if (!p) p = { x: x + w / 2, y: y + h / 2 };  // 按钮：以视图中心缩放
  zoom.vb = [p.x - (p.x - x) / f, p.y - (p.y - y) / f, w / f, h / f];
  setViewBox();
}

function zoomFit() {
  if (!zoom.svg) return;
  zoom.vb = [...zoom.fit];
  setViewBox();
}

const dView = $("#dView");
dView.addEventListener("wheel", (ev) => {
  if (!zoom.svg) return;
  ev.preventDefault();
  const dy = ev.deltaMode === 1 ? ev.deltaY * 33 : ev.deltaY;  // 行模式滚轮换算成像素
  zoomBy(Math.exp(-dy * 0.0018), ev.clientX, ev.clientY);
}, { passive: false });

let panStart = null;
dView.addEventListener("pointerdown", (ev) => {
  if (!zoom.svg || ev.button !== 0) return;
  const m = zoom.svg.getScreenCTM();
  if (!m) return;
  panStart = { x: ev.clientX, y: ev.clientY, vb: [...zoom.vb], k: 1 / m.a };  // k：每像素对应的 SVG 单位
  dView.setPointerCapture(ev.pointerId);
  dView.classList.add("pan");
});
dView.addEventListener("pointermove", (ev) => {
  if (!panStart) return;
  const { x, y, vb, k } = panStart;
  zoom.vb = [vb[0] - (ev.clientX - x) * k, vb[1] - (ev.clientY - y) * k, vb[2], vb[3]];
  setViewBox();
});
const endPan = () => { panStart = null; dView.classList.remove("pan"); };
dView.addEventListener("pointerup", endPan);
dView.addEventListener("pointercancel", endPan);
dView.addEventListener("dblclick", zoomFit);
$("#zIn").addEventListener("click", () => zoomBy(1.4));
$("#zOut").addEventListener("click", () => zoomBy(1 / 1.4));
$("#zFit").addEventListener("click", zoomFit);

/* ------------------------------------------------------------------ 预览面板宽度 / 预览高度拖动调整（记住尺寸） */
function dragResize(handle, axis, onMove, onDone) {
  handle.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0) return;
    ev.preventDefault();
    const start = { x: ev.clientX, y: ev.clientY };
    handle.setPointerCapture(ev.pointerId);
    handle.classList.add("drag");
    document.body.classList.add("resizing", axis);
    const move = (e) => onMove(e.clientX - start.x, e.clientY - start.y, start);
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      handle.removeEventListener("pointercancel", up);
      handle.classList.remove("drag");
      document.body.classList.remove("resizing", axis);
      onDone();
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up);
  });
}

const detail = $("#detail");
function clampDetailWidth(w) {
  const room = $("#main").clientWidth - 360;  // 给结果列表至少留 360px
  return Math.round(Math.max(260, Math.min(w, room)));
}
function applyDetailWidth(w) { if (w) detail.style.width = clampDetailWidth(w) + "px"; }
let dragW0 = 0;
$("#dSplit").addEventListener("pointerdown", () => { dragW0 = detail.getBoundingClientRect().width; });
dragResize($("#dSplit"), "col",
  (dx) => applyDetailWidth(dragW0 - dx),  // 面板在右侧：向左拖变宽
  () => store.set("lceda.detailW", String(Math.round(detail.getBoundingClientRect().width))));
$("#dSplit").addEventListener("dblclick", () => { detail.style.width = ""; store.set("lceda.detailW", ""); });

const dInfo = $("#dInfo");
let dragH0 = 0;
$("#dHSplit").addEventListener("pointerdown", () => { dragH0 = dInfo.getBoundingClientRect().height; });
function applyInfoHeight(h) {
  if (!h) return;
  const room = detail.clientHeight - 200;  // 预览区至少留出空间
  dInfo.style.maxHeight = "none";
  dInfo.style.height = Math.round(Math.max(30, Math.min(h, room))) + "px";
}
dragResize($("#dHSplit"), "row",
  (dx, dy) => applyInfoHeight(dragH0 - dy),  // 向上拖：预览变矮、信息区变高
  () => store.set("lceda.infoH", String(Math.round(dInfo.getBoundingClientRect().height))));
$("#dHSplit").addEventListener("dblclick", () => {
  dInfo.style.height = ""; dInfo.style.maxHeight = ""; store.set("lceda.infoH", "");
});

function restoreDetailSize() {
  applyDetailWidth(parseInt(store.get("lceda.detailW", ""), 10) || 0);
  applyInfoHeight(parseInt(store.get("lceda.infoH", ""), 10) || 0);
}
window.addEventListener("resize", () => {
  if (!detail.hidden && detail.style.width) applyDetailWidth(parseInt(detail.style.width, 10));
});

/* ------------------------------------------------------------------ settings */
async function loadStatus() {
  try {
    state.status = await api("/api/status");
    const cfg = state.status.config;
    if (cfg.page_size) $("#pSize").value = String(cfg.page_size);
  } catch (e) { state.status = null; }
  updateConn();
}

$("#btnSettings").addEventListener("click", async () => {
  await loadStatus();
  const s = state.status || { config: {}, kicad_versions: [], remote: {} };
  $("#sDir").value = s.config.library_dir || "";
  $("#sNick").value = s.config.nickname || "LCEDA";
  $("#s3d").checked = s.config.include_3d !== false;
  $("#sVer").innerHTML = '<option value="">自动（最新）</option>' +
    (s.kicad_versions || []).map((v) => `<option>${esc(v)}</option>`).join("");
  $("#sVer").value = s.config.kicad_version || "";
  const r = s.remote || {};
  $("#sRemote").textContent = `${r.destination_dir || "?"}  前缀 ${r.library_prefix || "remote"}` +
    `  (${r.add_to_global_table ? "全局库表" : "工程库表"})`;
  $("#settings").showModal();
});

$("#settings").addEventListener("close", async () => {
  if ($("#settings").returnValue !== "ok") return;
  try {
    await api("/api/settings", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ library_dir: $("#sDir").value.trim(), nickname: $("#sNick").value.trim(),
        kicad_version: $("#sVer").value, include_3d: $("#s3d").checked }),
    });
    toast("设置已保存", "ok");
    loadStatus();
  } catch (e) { toast("保存失败：" + e.message, "err"); }
});

/* ------------------------------------------------------------------ wiring */
$("#searchForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const kw = $("#kw").value.trim();
  if (kw.length === 1 || (!kw && !state.cat)) { toast("至少输入 2 个字符，或在左侧选择目录"); return; }
  // 与立创EDA一致：搜索框在全部目录中搜索，之后可用“类目”筛选列或点左侧目录缩小范围
  if (kw && kw !== state.keyword && state.cat) { state.cat = null; renderTree(); }
  state.keyword = kw;
  runQuery(1);
});
const pages = () => Math.max(1, Math.ceil(state.total / state.size));
$("#pPrev").addEventListener("click", () => runQuery(Math.max(1, state.page - 1)));
$("#pNext").addEventListener("click", () => runQuery(Math.min(pages(), state.page + 1)));
$("#pPage").addEventListener("change", () =>
  runQuery(Math.min(pages(), Math.max(1, parseInt($("#pPage").value, 10) || 1))));
$("#pSize").addEventListener("change", () => state.queried && runQuery(1));
$("#dClose").addEventListener("click", () => { $("#detail").hidden = true; state.selected = null; renderResults(); });
$("#dPages").addEventListener("click", (ev) => {
  const b = ev.target.closest("[data-u]");
  const p = b && state.selected && state.preview[state.selected];
  if (!p) return;
  state.unit = parseInt(b.dataset.u, 10);
  renderPreview(p);
});
document.querySelectorAll(".dtab").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".dtab").forEach((x) => x.classList.toggle("active", x === b));
  state.view = b.dataset.v;
  const p = state.selected && state.preview[state.selected];
  if (p) renderPreview(p);
}));

loadStatus();
loadCatalog();
// KiCad 在页面加载完成后发送 NEW_SESSION；若桥接存在但迟迟没有会话，界面显示“等待 KiCad…”
setTimeout(updateConn, 1500);
