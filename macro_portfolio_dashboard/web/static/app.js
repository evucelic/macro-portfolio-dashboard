"use strict";
(() => {
  const tg = window.Telegram && window.Telegram.WebApp;
  const initData = tg && tg.initData ? tg.initData : "";
  const demo = "demo" in document.documentElement.dataset;
  const $ = (id) => document.getElementById(id);
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const state = { view: "home", data: {}, open: {}, ranges: {}, horizon: "m1", group: "Indices", pf: { range: "MAX", on: [] } };
  const LAST_VISIT = "bs.lastVisit";

  function theme() {
    const dark = tg && tg.colorScheme ? tg.colorScheme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    if (initData) try { tg.setHeaderColor(css("--ground")); tg.setBackgroundColor(css("--ground")); tg.setBottomBarColor(css("--ground")); } catch (e) { /* old client */ }
  }
  theme();
  if (initData) {
    tg.ready(); tg.expand();
    try { if (tg.isVersionAtLeast("7.7")) tg.disableVerticalSwipes(); } catch (e) { /* old client */ }
    tg.onEvent("themeChanged", () => { theme(); rerender(); });
  }

  // formatting: true minus signs, a sign on every change, units always
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (v, d) => Math.abs(v).toLocaleString("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d });
  const minus = (v) => (v < 0 ? "−" : "");
  const sign = (v) => (v < 0 ? "−" : "+");
  const eur = (v, d = 0) => v == null ? "—" : minus(v) + "€" + fmt(v, d);
  const eurS = (v, d = 0) => v == null ? "—" : sign(v) + "€" + fmt(v, d);
  const pct = (v, d = 1) => v == null ? "—" : sign(v) + fmt(v * 100, d) + "%";
  const pctU = (v, d = 0) => v == null ? "—" : minus(v) + fmt(v * 100, d) + "%";
  const pp = (v, d = 1) => v == null ? "—" : sign(v) + fmt(v * 100, d) + " pp";
  const num = (v, d = 2) => v == null ? "—" : minus(v) + fmt(v, d);
  const numS = (v, d = 2) => v == null ? "—" : sign(v) + fmt(v, d);
  const dir = (v) => v == null || v === 0 ? "" : v > 0 ? "up" : "down";
  const col = (v, text) => `<span class="${dir(v)}">${text}</span>`;
  const date = (s) => new Date(String(s).slice(0, 10) + "T00:00:00");
  const day = (s, y = true) => s ? date(s).toLocaleDateString("en-GB", y ? { day: "numeric", month: "short", year: "2-digit" } : { day: "numeric", month: "short" }) : "—";
  const wday = (s) => date(s).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  const month = (s) => date(s).toLocaleDateString("en-GB", { month: "short" });
  const daysUntil = (s) => Math.round((date(s) - new Date(new Date().toDateString())) / 864e5);
  const inTime = (s) => { const n = daysUntil(s); return n <= 0 ? "today" : n < 60 ? `${n} d` : `${Math.round(n / 30.44)} mo`; };
  const ago = (iso) => { const m = Math.round((Date.now() - new Date(iso)) / 6e4); return m < 60 ? m + " min" : m < 1440 ? Math.round(m / 60) + " h" : Math.round(m / 1440) + " d"; };
  const keur = (v) => Math.abs(v) < 50 ? "€0" : minus(v) + "€" + fmt(v / 1000, 1) + "k";
  const price = (v, unit) => v == null ? "—" : `${num(v, Math.abs(v) >= 1000 ? 0 : 2)}${unit ? " " + esc(unit) : ""}`;
  const hline = (h) => `<span class="hl">${link(h.title, h.url)}</span>`;
  const link = (title, url) => url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(title)}</a>` : esc(title);
  const src = (s) => esc(String(s || "").replace(/_/g, " "));
  const sec = (title, meta, body, attrs = "") => `<section class="sec" ${attrs}><div class="sh"><h2>${title}</h2>${meta ? `<span class="meta">${meta}</span>` : ""}</div>${body}</section>`;
  const issues = (list) => (list || []).length ? sec("Data", "", list.map((i) => `<p class="issue">${esc(i)}</p>`).join("")) : "";

  function toast(text) { const t = $("toast"); t.textContent = text; t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 3500); }
  function gate(html) { document.querySelector("main").innerHTML = `<div class="gate">${html}</div>`; document.querySelector(".tabs").hidden = true; }
  const haptic = () => { if (initData && tg.HapticFeedback) try { tg.HapticFeedback.selectionChanged(); } catch (e) { /* old client */ } };

  class Expired extends Error {}
  async function api(path, body) {
    if (demo) {   // no server: web/demo.py wrote each reply into a file named after its request
      if (body) throw new Error("Not in the demo");
      path = decodeURIComponent(path).replace(/[^\w.-]/g, "_") + ".json";
    }
    const response = await fetch("api/" + path, {
      method: body ? "POST" : "GET", cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer",
      headers: { Accept: "application/json", Authorization: "tma " + initData, ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
    const payload = await response.json().catch(() => ({ error: "bad reply" }));
    if (response.status === 401) {
      gate(`<p>${payload.error === "expired" ? "This session is older than six hours." : "Not signed in."}</p><button class="btn" id="reopen">Close and reopen</button>`);
      const b = $("reopen"); if (b) b.onclick = () => tg && tg.close();
      throw new Expired("expired");
    }
    if (!response.ok) throw new Error(payload.error || "Request failed");
    if (!body) try { sessionStorage.setItem("bs." + path, JSON.stringify(payload)); } catch (e) { /* full */ }
    return payload;
  }
  async function load(path) {
    try { return await api(path); } catch (error) {
      if (error instanceof Expired) throw error;
      const cached = sessionStorage.getItem("bs." + path);
      toast(error.message + (cached ? ", showing the last copy" : ""));
      if (cached) return JSON.parse(cached);
      throw error;
    }
  }
  const post = async (path, body) => { const r = await api(path, body); sessionStorage.clear(); state.data = {}; return r; };

  // navigation: each view fetches once, then redraws from what it has
  const VIEWS = { home: [() => load("home"), drawHome], markets: [() => load("markets"), drawMarkets],
    portfolio: [() => load("portfolio?range=" + state.pf.range), drawPortfolio], goals: [() => load("goals"), drawGoals] };
  async function show(view, fresh = true) {
    state.view = view;
    document.querySelectorAll(".view").forEach((el) => (el.hidden = el.id !== "view-" + view));
    document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === view)));
    const root = $("view-" + view);
    if (!root.innerHTML) root.innerHTML = '<div class="skeleton" aria-label="Loading"></div>';
    try {
      if (fresh || !state.data[view]) state.data[view] = await VIEWS[view][0]();
      VIEWS[view][1](root, state.data[view]);
    } catch (e) { if (!(e instanceof Expired)) root.innerHTML = `<p class="empty">${esc(e.message)}</p>`; }
  }
  function rerender() { if (state.data[state.view]) VIEWS[state.view][1]($("view-" + state.view), state.data[state.view]); }
  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => { haptic(); window.scrollTo(0, 0); show(b.dataset.view); }));
  let lastWidth = innerWidth;
  addEventListener("resize", () => { if (Math.abs(innerWidth - lastWidth) > 20) { lastWidth = innerWidth; clearTimeout(rerender.t); rerender.t = setTimeout(rerender, 150); } });
  const on = (root, sel, ev, fn) => root.querySelectorAll(sel).forEach((el) => el.addEventListener(ev, (e) => fn(el, e)));
  const width = (el) => Math.max(260, Math.min(608, (el && el.clientWidth) || document.querySelector("main").clientWidth - 32));

  function sheet(title, html, bind) {
    const s = $("sheet");
    s.innerHTML = `<div class="panel" role="dialog" aria-modal="true" aria-label="${esc(title)}"><div class="sh"><h2>${esc(title)}</h2><button class="x" data-close aria-label="Close"><svg viewBox="0 0 16 16"><path d="M3 3l10 10M13 3 3 13"/></svg></button></div>${html}</div>`;
    s.hidden = false;
    const close = () => { s.hidden = true; s.innerHTML = ""; document.removeEventListener("keydown", key); };
    const key = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", key);
    s.onclick = (e) => { if (e.target === s) close(); };
    on(s, "[data-close]", "click", close);
    if (bind) bind(s.querySelector(".panel"), close);
    const first = s.querySelector("input, .btn"); if (first) first.focus({ preventScroll: true });
    return close;
  }

  // ---------------- one chart grammar ----------------
  const scale = (lo, hi, a, b) => (v) => hi === lo ? (a + b) / 2 : a + (v - lo) / (hi - lo) * (b - a);
  const pathOf = (vals, x, y) => { let d = "", pen = false;
    vals.forEach((v, i) => { if (v == null || !isFinite(v)) { pen = false; return; } d += (pen ? "L" : "M") + x(i).toFixed(1) + " " + y(v).toFixed(1); pen = true; });
    return d; };

  // a word-sized line: min and max as grey dots, the last value as an ink dot
  function spark(pts, { w = 96, h = 24, bars = false } = {}) {
    const vals = (pts || []).map((p) => p[1]);
    if (vals.length < 2) return `<svg class="spark" viewBox="0 0 ${w} ${h}" aria-hidden="true"></svg>`;
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (bars) { lo = Math.min(0, lo); hi = Math.max(0, hi); }
    const y = scale(hi, lo, 3, h - 3), n = vals.length;
    if (bars) {
      const bw = w / n, z = y(0);
      return `<svg class="spark" viewBox="0 0 ${w} ${h}" aria-hidden="true">${vals.map((v, i) => `<rect class="bar ${v >= 0 ? "up" : "down"}" x="${(i * bw + .5).toFixed(1)}" width="${Math.max(1, bw - 1).toFixed(1)}" y="${Math.min(z, y(v)).toFixed(1)}" height="${Math.max(1, Math.abs(y(v) - z)).toFixed(1)}"/>`).join("")}</svg>`;
    }
    const x = (i) => i / (n - 1) * w, imin = vals.indexOf(Math.min(...vals)), imax = vals.indexOf(Math.max(...vals));
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" aria-hidden="true"><path class="ln thin" d="${pathOf(vals, x, y)}"/>
      <circle class="dot ext" cx="${x(imin)}" cy="${y(vals[imin])}" r="1.6"/><circle class="dot ext" cx="${x(imax)}" cy="${y(vals[imax])}" r="1.6"/>
      <circle class="dot" cx="${x(n - 1)}" cy="${y(vals[n - 1])}" r="2.2"/></svg>`;
  }

  /* chart(box, cfg): a readout line, the plot, an optional headline line. Dragging a finger along it moves a crosshair;
     the readout follows it and falls back to the latest values when the finger lifts.
     cfg: x [dates], lines [{v, cls}], area, band [lo, hi], bars [v], zero, guide, marks {date: [headline]}, dots {date: label},
          h, yfmt, read(i) -> html, xlabels [left, right] */
  function chart(box, cfg) {
    const x0 = cfg.x || [];
    const n = x0.length;
    if (n < 2) { box.innerHTML = '<p class="empty">Not enough history yet.</p>'; return; }
    const W = width(box), H = cfg.h || 180, R = 52, T = 8, B = 20, PW = W - R;
    const vals = [...(cfg.lines || []).flatMap((l) => l.v), ...(cfg.band ? [...cfg.band[0], ...cfg.band[1]] : []), ...(cfg.bars || []),
      ...(cfg.guide != null ? [cfg.guide] : []), ...(cfg.zero || cfg.bars ? [0] : [])].filter((v) => v != null && isFinite(v));
    const dlo = Math.min(...vals), dhi = Math.max(...vals);
    let lo = dlo, hi = dhi; const pad = (hi - lo) * .06 || Math.abs(hi) * .05 || 1;
    if (!cfg.bars) { lo -= pad; hi += pad; }
    if (cfg.floor != null) lo = Math.max(lo, cfg.floor);
    const x = (i) => n === 1 ? PW / 2 : (cfg.bars ? (i + .5) / n : i / (n - 1)) * PW, y = scale(hi, lo, T, H - B);
    const yfmt = cfg.yfmt || ((v) => num(v, 2));
    let g = "";
    [lo + (hi - lo) * .25, lo + (hi - lo) * .75].forEach((v) => { g += `<line class="grid" x1="0" x2="${PW}" y1="${y(v).toFixed(1)}" y2="${y(v).toFixed(1)}"/>`; });
    if (cfg.zero || cfg.bars) g += `<line class="zero" x1="0" x2="${PW}" y1="${y(0).toFixed(1)}" y2="${y(0).toFixed(1)}"/>`;
    if (cfg.band) {
      const [a, b] = cfg.band;
      const d = a.map((v, i) => (i ? "L" : "M") + x(i).toFixed(1) + " " + y(b[i]).toFixed(1)).join("") + a.slice().reverse().map((v, k) => "L" + x(n - 1 - k).toFixed(1) + " " + y(v).toFixed(1)).join("") + "Z";
      g += `<path class="band" d="${d}"/>`;
    }
    if (cfg.guide != null) g += `<line class="goal" x1="0" x2="${PW}" y1="${y(cfg.guide).toFixed(1)}" y2="${y(cfg.guide).toFixed(1)}"/>`;
    if (cfg.bars) {
      const bw = PW / n;
      g += cfg.bars.map((v, i) => v == null || v === 0 ? "" : `<rect class="bar ${v >= 0 ? "up" : "down"}" x="${(i * bw + 1).toFixed(1)}" width="${Math.max(1, bw - 2).toFixed(1)}" y="${Math.min(y(0), y(v)).toFixed(1)}" height="${Math.max(1, Math.abs(y(v) - y(0))).toFixed(1)}"/>`).join("");
    }
    (cfg.lines || []).forEach((l, k) => {
      const d = pathOf(l.v, x, y);
      if (k === 0 && cfg.area) {
        const first = l.v.findIndex((v) => v != null), last = l.v.length - 1 - [...l.v].reverse().findIndex((v) => v != null);
        g += `<path class="area" d="${d}L${x(last).toFixed(1)} ${H - B}L${x(first).toFixed(1)} ${H - B}Z"/>`;
      }
      if (l.split != null) {   // a line drawn red where it is below another series, e.g. value under paid-in
        const under = l.v.map((v, i) => v != null && l.split[i] != null && v < l.split[i] ? v : null);
        const runs = under.map((v, i) => v != null ? v : (under[i - 1] != null || under[i + 1] != null) ? l.v[i] : null);
        g += `<path class="ln ${l.cls || ""}" d="${d}"/><path class="ln down" d="${pathOf(runs, x, y)}"/>`;
      } else g += `<path class="ln ${l.cls || ""}" d="${d}"/>`;
    });
    const main = cfg.lines && cfg.lines[0] ? cfg.lines[0].v : cfg.bars;
    if (cfg.dots) x0.forEach((t, i) => { if (cfg.dots[t] && main[i] != null) g += `<circle class="dot" cx="${x(i).toFixed(1)}" cy="${y(main[i]).toFixed(1)}" r="3.2"/>`; });
    if (cfg.marks) x0.forEach((t, i) => { if (cfg.marks[t]) g += `<line class="tick ${cfg.marks[t].some((m) => m.tier === 1) ? "big" : ""}" x1="${x(i).toFixed(1)}" x2="${x(i).toFixed(1)}" y1="${H - B + 3}" y2="${H - B + 8}"/>`; });
    const lastI = main ? main.length - 1 - [...main].reverse().findIndex((v) => v != null) : n - 1;
    if (main && !cfg.bars && main[lastI] != null) g += `<circle class="dot" cx="${x(lastI).toFixed(1)}" cy="${y(main[lastI]).toFixed(1)}" r="3.2"/>`;
    const labels = [];
    if (main && main[lastI] != null && cfg.endLabel !== false) labels.push([y(main[lastI]), yfmt(main[lastI]), "end"]);
    labels.push([y(dhi) + 4, yfmt(dhi), "edge"], [y(Math.max(dlo, lo)), yfmt(Math.max(dlo, lo)), "edge"]);
    const placed = [];
    labels.forEach(([yy, t, k]) => { if (placed.every((p) => Math.abs(p - yy) > 14)) { placed.push(yy); g += `<text x="${PW + 6}" y="${(yy + 4).toFixed(1)}" ${k === "end" ? 'style="fill:var(--ink)"' : ""}>${esc(t)}</text>`; } });
    const [xl, xr] = cfg.xlabels || [day(x0[0]), day(x0[n - 1])];
    g += `<text x="0" y="${H - 3}">${esc(xl)}</text><text x="${PW}" y="${H - 3}" text-anchor="end">${esc(xr)}</text>`;
    box.innerHTML = `${cfg.onRead ? "" : '<div class="readout"></div>'}<svg viewBox="0 0 ${W} ${H}" style="height:${H}px" role="img" aria-label="${esc(cfg.label || "chart")}">${g}<g class="xhair" visibility="hidden"><line class="xh" y1="${T - 4}" y2="${H - B}"/></g><rect x="0" y="0" width="${PW}" height="${H}" fill="transparent"/></svg>${cfg.marks ? '<div class="headline"></div>' : ""}`;
    const svg = box.querySelector("svg"), out = box.querySelector(".readout"), hl = box.querySelector(".headline"), xh = svg.querySelector(".xhair");
    const read = cfg.read || ((i) => `<span>${day(x0[i])}</span><b>${esc(yfmt(main[i]))}</b>`);
    const say = (i) => {
      if (out) out.innerHTML = read(i);
      if (cfg.onRead) cfg.onRead(i, !!say.live);
      if (hl) { const m = cfg.marks[x0[i]]; hl.innerHTML = m && say.live ? m.slice(0, 1).map(hline).join("") : ""; }
    };
    const rest = () => { say.live = false; xh.setAttribute("visibility", "hidden"); say(cfg.restAt != null ? cfg.restAt : lastI); };
    const at = (e) => {
      const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) / r.width * W;
      const i = Math.max(0, Math.min(n - 1, Math.round(cfg.bars ? px / PW * n - .5 : px / PW * (n - 1))));
      xh.setAttribute("visibility", "visible");
      let dots = `<line class="xh" x1="${x(i)}" x2="${x(i)}" y1="${T - 4}" y2="${H - B}"/>`;
      (cfg.lines || []).forEach((l) => { if (l.v[i] != null) dots += `<circle class="xd" cx="${x(i)}" cy="${y(l.v[i])}" r="4.5"/>`; });
      xh.innerHTML = dots;
      if (at.last !== i || !say.live) { at.last = i; say.live = true; say(i); }
    };
    svg.addEventListener("pointerdown", (e) => { at(e); });
    svg.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse" || e.buttons || e.pressure > 0) at(e); });
    svg.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") rest(); });
    svg.addEventListener("pointerup", (e) => { if (e.pointerType !== "mouse") setTimeout(rest, 1200); });
    svg.addEventListener("pointercancel", rest);
    rest();
  }

  // series points onto one axis of dates
  const axis = (pts) => (pts || []).map((p) => p[0]);
  const along = (x, pts) => { const m = new Map((pts || []).map((p) => [p[0], p[1]])); let last = null; return x.map((t) => m.has(t) ? (last = m.get(t)) : null); };
  const alongFilled = (x, pts) => { const m = new Map((pts || []).map((p) => [p[0], p[1]])); let last = null; return x.map((t) => (m.has(t) ? (last = m.get(t)) : last)); };
  const byDay = (markers) => { const o = {}; (markers || []).forEach((m) => (o[m.t] = o[m.t] || []).push(m)); return o; };

  const seg = (name, options, current) => `<div class="seg" role="radiogroup" data-seg="${name}">${options.map(([k, l]) => `<button role="radio" data-k="${k}" aria-checked="${k === current}">${l}</button>`).join("")}</div>`;

  // a price series in its own currency, its headlines ticked under it
  async function seriesChart(box, id, range, { h = 240 } = {}) {
    box.innerHTML = '<div class="skeleton" style="height:' + h + 'px"></div>';
    const s = await load(`series?id=${encodeURIComponent(id)}&range=${range}`);
    if (s.missing) { box.innerHTML = `<p class="empty">${esc(s.reason || "No data")}</p>`; return; }
    const x = axis(s.points), v = s.points.map((p) => p[1]);
    const unit = s.kind === "price" ? s.unit : "";
    chart(box, { x, h, lines: [{ v, cls: "" }], marks: s.kind === "price" ? byDay(s.markers) : null, label: s.name,
      yfmt: (val) => num(val, Math.abs(val) >= 1000 ? 0 : 2),
      read: (i) => `<span>${wday(x[i])}</span><span><b>${price(v[i], unit)}</b>${i ? ` <span class="${dir(v[i] - v[i - 1])}">${pct(v[i] / v[i - 1] - 1, 2)}</span>` : ""}</span>` });
  }

  // ---------------- readings ----------------
  const SIGNED = { margin_debt: 1, market_dip: 1, yield_curve: 1 };
  const reading = (r, v) => v == null ? "—" : r.unit === "%" ? (SIGNED[r.id] ? pct(v, 1) : pctU(v, 0)) : r.unit === "pp" ? (SIGNED[r.id] ? numS(v, 2) : num(v, 2)) + " pp" : num(v, v >= 100 ? 0 : 1);
  const readingChange = (r) => r.change == null ? "" : `${r.unit === "%" && r.over !== "1y" ? pp(r.change, 1) : r.unit === "%" ? pct(r.change, 0) : r.unit === "pp" ? numS(r.change, 2) : numS(r.change, 1)} <span>${esc(r.over || "")}</span>`;

  function readingRow(r, open) {
    if (r.missing) return `<button class="reading missing" disabled><span class="nm">${esc(r.name)}</span><span class="vd"><span class="v">no data</span></span></button>`;
    return `<button class="reading" data-reading="${esc(r.id)}" aria-expanded="${!!open}"><span class="nm">${esc(r.name)}</span>${spark(r.points, { w: width(), h: 36, bars: r.kind === "bars" })}
      <span class="vd"><span class="v">${reading(r, r.value)}</span><span class="d">${readingChange(r)}</span></span></button>${open ? `<div class="opened" id="open-${esc(r.id)}"></div>` : ""}`;
  }

  async function openReading(box, r, fed) {
    const range = state.ranges["r:" + r.id] || "1Y";
    const ranges = r.id === "margin_debt" ? [["2Y", "2 years"], ["MAX", "All"]] : [["1Y", "1Y"], ["5Y", "5Y"], ["MAX", "All"]];
    const facts = r.facts || [];
    box.innerHTML = `${r.id === "fed" && fed && (fed.meetings || []).length ? `<div class="readout" id="fed-read"></div>${fedColumns(fed)}` : ""}${seg("r:" + r.id, ranges, r.id === "margin_debt" && range === "1Y" ? "2Y" : range)}<div class="chart"></div>
      <div class="facts">${facts.map((f) => `<span>${esc(f)}</span>`).join("")}</div>`;
    on(box, "[data-seg] button", "click", (el) => { state.ranges["r:" + r.id] = el.dataset.k; haptic(); openReading(box, r, fed); });
    const fs = box.querySelector("svg[data-step]");
    if (fs) {
      const ms = fed.meetings, out = $("fed-read"), step = Number(fs.dataset.step), W = fs.viewBox.baseVal.width;
      const sayM = (k) => { const m = ms[k]; out.innerHTML = `<span>${day(m.date)}</span><span><span class="k">lower <b>${pctU(m.cut)}</b></span><span class="k">same <b>${pctU(m.hold)}</b></span><span class="k">higher <b>${pctU(m.hike)}</b></span></span>`; };
      const pick = (e) => { const b = fs.getBoundingClientRect(); sayM(Math.max(0, Math.min(ms.length - 1, Math.floor((e.clientX - b.left) / b.width * W / step)))); };
      fs.addEventListener("pointerdown", pick);
      fs.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse" || e.buttons) pick(e); });
      sayM(Math.min(1, ms.length - 1));
    }
    const plot = box.querySelector(".chart");
    let pts = r.points;
    if (!(range === "1Y" || (r.id === "margin_debt" && range === "2Y"))) {
      const s = await load(`series?id=r:${r.id}&range=${range}`);
      pts = s.points || [];
    }
    const x = axis(pts), v = pts.map((p) => p[1]);
    const f = (val) => reading(r, val);
    const row = box.previousElementSibling, vEl = row && row.querySelector(".v"), dEl = row && row.querySelector(".d");
    const rest = vEl ? [vEl.innerHTML, dEl.innerHTML] : null;
    const when = (i) => r.kind === "bars" ? `${month(x[i])} ${x[i].slice(0, 4)}` : day(x[i]);
    const onRead = (i, live) => { if (rest) { vEl.innerHTML = live ? f(v[i]) : rest[0]; dEl.innerHTML = live ? when(i) : rest[1]; } };
    if (r.kind === "bars") chart(plot, { x, bars: v, h: 200, yfmt: f, label: r.name, onRead, xlabels: [month(x[0]) + " " + x[0].slice(2, 4), month(x[x.length - 1]) + " " + x[x.length - 1].slice(2, 4)] });
    else chart(plot, { x, lines: [{ v }], h: 230, yfmt: f, zero: SIGNED[r.id], label: r.name, onRead, marks: (state.data.markets || {}).days || {} });
  }

  // Fed meetings as columns: lower at the bottom, same, higher on top
  function fedColumns(f) {
    const ms = f.meetings || [];
    if (!ms.length) return "";
    const W = width(), h = 168, T = 22, B = 34, gap = 16, cw = Math.min(70, (W - 110 - gap * (ms.length - 1)) / ms.length), H = h - T - B;
    const cols = ms.map((m, i) => {
      const x = i * (cw + gap), b = T + H;
      const seg_ = (y0, frac, cls) => frac > .005 ? `<rect class="bar ${cls}" x="${x}" width="${cw}" y="${(y0 - frac * H).toFixed(1)}" height="${Math.max(1, frac * H - 1.5).toFixed(1)}"/>` : "";
      return `${seg_(b, m.cut || 0, "up")}${seg_(b - (m.cut || 0) * H, m.hold || 0, "ink")}${seg_(b - ((m.cut || 0) + (m.hold || 0)) * H, m.hike || 0, "down")}
        <text x="${x + cw / 2}" y="13" text-anchor="middle" style="fill:var(--ink);font-weight:600">${pctU(m.cut)}</text>
        <text x="${x + cw / 2}" y="${h - 17}" text-anchor="middle">${esc(m.horizon.replace("Next meeting", "Next").replace("In 6 months", "6 mo").replace("In a year", "1 y"))}</text>
        <text x="${x + cw / 2}" y="${h - 3}" text-anchor="middle">${day(m.date, false)}</text>`;
    }).join("");
    const lx = ms.length * (cw + gap) + 4;
    const key = [["up", "lower"], ["ink", "same"], ["down", "higher"]].map(([c, l], i) => `<rect class="bar ${c}" x="${lx}" y="${T + 4 + i * 20}" width="10" height="10"/><text x="${lx + 16}" y="${T + 13 + i * 20}">${l}</text>`).join("");
    return `<svg viewBox="0 0 ${W} ${h}" style="height:${h}px;display:block;width:100%;margin-top:2px;touch-action:pan-y" data-step="${cw + gap}" role="img" aria-label="rate odds by meeting">${cols}${key}</svg>`;
  }

  // ---------------- home ----------------
  function buyRows(b) {
    const orders = {};
    ((b.chosen || {}).orders || []).forEach((o) => (orders[o.symbol] = o));
    return (b.mix || []).map((m) => { const o = orders[m.symbol];
      return `<div class="fund"><b>${esc(m.symbol)}</b><div class="track" title="now ${pctU(m.weight, 1)}, target ${pctU(m.target, 1)}"><span style="width:${(Math.min(1, m.weight) * 100).toFixed(1)}%"></span><i style="left:${(Math.min(1, m.target || 0) * 100).toFixed(1)}%"></i></div>
        <div class="act ${o ? "" : "none"}">${o ? `+${o.quantity} sh<span class="dim">${eur(o.total)}</span>` : "—"}</div></div>`; }).join("");
  }

  const badShare = (g) => g.p10_euros == null || !g.amount ? null : ((g.claimed || 0) + g.p10_euros) / g.amount;
  const goalTrack = (g) => { const b = badShare(g);
    return `<div class="track"><span style="width:${Math.min(100, (g.funded || 0) * 100).toFixed(1)}%"></span>${b != null ? `<i class="${b < 1 ? "down" : ""}" style="left:${Math.min(100, Math.max(0, b * 100)).toFixed(1)}%"></i>` : ""}</div>`; };

  function drawHome(root, o) {
    const last = localStorage.getItem(LAST_VISIT);
    const p = o.portfolio;
    $("asof").textContent = new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }) + (p && p.priced ? `, prices from ${day(p.priced, false)}` : "");
    let html = "";
    if (p) {
      html += `<section class="sec hero"><div class="row"><div class="value">${eur(p.total)}</div><div class="day num">${p.day_eur != null ? `${col(p.day_eur, eurS(p.day_eur))} ${col(p.day, pct(p.day, 2))}` : ""}</div></div>
        <div class="chart" id="home-chart"></div>
        <div class="facts"><span>Week<b>${pct(p.week)}</b></span><span>YTD<b>${pct(p.ytd)}</b></span><span>Since start<b>${pct(p.twr)}</b></span><span>Gain<b>${eurS(p.gain)}</b></span></div></section>`;
    } else html += sec("Portfolio", "", '<p class="empty">IBKR is not connected yet.</p>');
    if (o.buy) {
      const c = o.buy.chosen;
      html += sec(o.buy.basis === "cash" ? "Buy" : "Next buy", `${eur(o.buy.amount)} ${o.buy.basis === "cash" ? "cash" : "usual deposit"}`, `${buyRows(o.buy)}
        <div class="row dim" style="margin-top:6px"><span></span><span>${c ? `fees ${eur(c.fees, 2)}, ${eur(c.left)} left` : "less than one share"}</span></div>
        <form class="inline" id="buy-form"><label style="flex:1"><input id="buy-amount" aria-label="Other amount in euros" type="number" inputmode="decimal" min="1" step="1" placeholder="${Math.round(o.buy.amount)}"></label><button class="btn quiet">Plan</button></form>`);
    }
    const tape = o.tape || [];
    const cellW = Math.floor((width() - 20) / 2);
    if (tape.length) html += sec("Markets", `<button class="link" data-go="markets">All</button>`, `<div class="tape">${tape.map((r) => `<button class="cell" data-go="markets" data-open="${esc(r.id)}">
      <span class="nm">${esc(r.name)}</span>${r.missing ? '<span class="v dim">no data</span>' : `<span class="row"><span class="v">${reading(r, r.value)}</span><span class="d">${readingChange(r)}</span></span>${spark(r.points, { w: cellW, h: 34, bars: r.kind === "bars" })}`}</button>`).join("")}</div>`);
    if ((o.goals || []).length) {
      html += sec("Goals", `<button class="link" data-go="goals">All</button>`, o.goals.map((g) => { const b = badShare(g);
        return `<div class="fund" data-go="goals" style="grid-template-columns:1fr;gap:4px;padding:8px 0;cursor:pointer"><div class="row"><span>${esc(g.name)} <span class="dim">${eur(g.amount)}</span></span><span class="dim">${g.sell_day ? `sell ${day(g.sell_day)}` : "no sell day"}</span></div>
          ${goalTrack(g)}<div class="row dim"><span>${pctU(g.funded)} funded${b != null ? `, bad case <span class="${b < 1 ? "down" : ""}">${pctU(b)}</span>` : ""}</span><span>${g.sell_day ? "in " + inTime(g.sell_day) : ""}</span></div></div>`; }).join(""));
    }
    const t = o.tax;
    if (t) html += sec("Tax", "", `<div class="kv" data-go="portfolio"><span>If sold today</span><span>${eur(t.if_sold_today)}</span>
      <span>Next tax-free</span><span>${t.next_free ? `${day(t.next_free.day)}, ${esc(t.next_free.symbol)} ${eur(t.next_free.gain)}` : "all free"}</span>
      <span>Realised ${new Date().getFullYear()}</span><span>${eur(t.realised_this_year)}</span></div>`);
    if ((o.moves || []).length) {
      html += sec("Unusual days", "your funds", o.moves.slice(0, 4).map((m) => `<div class="dayrow"><span class="when"><b>${esc(m.name)}</b>${day(m.t, false)}</span>
        <span><span class="${dir(m.r)}" style="font-weight:600">${pct(m.r, 2)}</span> <span class="dim">${numS(m.z, 1)}σ</span>${m.headlines.map(hline).join("") || '<span class="dim" style="display:block">no news found</span>'}</span></div>`).join(""));
    }
    const news = o.news || [];
    if (news.length) html += sec("Headlines", "", `<ul class="list">${news.map((n) => `<li>${last && n.published > last ? '<span class="new" aria-label="new"></span>' : ""}${link(n.title, n.url)}<div class="meta">${src(n.source)}, ${ago(n.published)} ago</div></li>`).join("")}</ul>`);
    html += issues(o.issues);
    root.innerHTML = html;
    if (p && (p.spark || []).length > 1) {
      const x = axis(p.spark), v = p.spark.map((q) => q[1]), paid = alongFilled(x, p.paid_spark);
      chart($("home-chart"), { x, h: 180, area: true, lines: [{ v, cls: "", split: paid }, { v: paid, cls: "paid" }], yfmt: keur, label: "value and paid in, 1 year",
        read: (i) => `<span>${day(x[i])}</span><span><span class="k">value <b>${eur(v[i])}</b></span><span class="k">paid in <b>${eur(paid[i])}</b></span></span>` });
    }
    on(root, "[data-go]", "click", (el, e) => { if (e.target.closest("form, a")) return; if (el.dataset.open) state.open["r:" + el.dataset.open] = true; haptic(); window.scrollTo(0, 0); show(el.dataset.go); });
    const form = $("buy-form");
    if (form) form.onsubmit = (e) => { e.preventDefault(); buyPlan(Number($("buy-amount").value) || o.buy.amount); };
    localStorage.setItem(LAST_VISIT, new Date().toISOString());
  }

  async function buyPlan(amount) {
    try {
      const r = await api("calc/buy", { amount });
      const c = r.chosen;
      sheet(`Buy for ${eur(amount)}`, c ? `<table class="t"><thead><tr><th>Fund</th><th class="num">Shares</th><th class="num">Price</th><th class="num">Cost</th></tr></thead><tbody>
        ${c.orders.map((o) => `<tr><td>${esc(o.symbol)}</td><td class="num">${o.quantity}</td><td class="num">${num(o.price)} ${esc(o.currency)}</td><td class="num">${eur(o.total, 2)}</td></tr>`).join("")}</tbody></table>
        <div class="kv"><span>Fees</span><span>${eur(c.fees, 2)} (${pctU(c.fee_share, 2)})</span><span>Left over</span><span>${eur(c.left, 2)}</span><span>Largest gap to target after</span><span>${fmt(c.off_mix * 100, 1)} pp</span></div>`
        : '<p class="empty">Less than one share.</p>');
    } catch (e) { if (!(e instanceof Expired)) toast(e.message); }
  }

  // ---------------- markets ----------------
  const HORIZONS = [["d1", "1D"], ["w1", "1W"], ["m1", "1M"], ["m3", "3M"], ["ytd", "YTD"], ["y1", "1Y"]];
  // colour by size: the move over 20% annual volatility scaled to the period, capped at one such move
  const heatFill = (r, t) => { const k = Math.min(1, Math.abs(r) / (.2 * Math.sqrt(t || 1)));
    return `color-mix(in oklab, var(${r >= 0 ? "--up" : "--down"}) ${Math.round(6 + 49 * k)}%, var(--ground))`; };

  function drawMarkets(root, m) {
    let html = "";
    const readings = m.readings || [];
    if (readings.length) html += sec("Indicators", "", readings.map((r) => readingRow(r, state.open["r:" + r.id])).join(""));
    html += earningsBlock(m.earnings);
    if (m.story && !m.story.missing) {
      const range = state.ranges.story || "3M";
      html += sec("S&P 500", "USD", `${seg("story", [["1M", "1M"], ["3M", "3M"], ["1Y", "1Y"], ["5Y", "5Y"]], range)}<div class="chart" id="story"></div>
        ${(m.headline_days || []).slice(0, 8).map((d) => `<div class="dayrow"><span class="when"><b>${day(d.t, false)}</b>${d.r != null ? col(d.r, pct(d.r, 1)) : daysUntil(d.t) > 0 ? "next session" : ""}</span><span>${d.headlines.slice(0, 2).map(hline).join("")}</span></div>`).join("")}`);
    }
    html += returnsBlock(m);
    if ((m.fx || []).length) {
      const k = state.horizon === "all" ? "m1" : state.horizon;
      const hi = Math.max(...m.fx.map((f) => Math.abs(f.cells[k] || 0))) || 1;
      html += sec("Euro", HORIZONS.find((h) => h[0] === k)[1], `${m.fx.map((f) => rankRow({ id: f.id, name: f.name, v: f.cells[k], hi, right: num(f.last, f.last >= 100 ? 1 : 4) })).join("")}`);
    }
    if ((m.news || []).length) html += sec("Headlines", "3 days", `<ul class="list">${m.news.map((n) => `<li>${link(n.title, n.url)}<div class="meta">${src(n.source)}, ${ago(n.published)} ago${n.region && n.region !== "global" ? ", " + esc(n.region) : ""}</div></li>`).join("")}</ul>`);
    root.innerHTML = html;

    readings.forEach((r) => { const box = $("open-" + r.id); if (box) openReading(box, r, m.fed); });
    on(root, "[data-reading]", "click", (el) => { const k = "r:" + el.dataset.reading; state.open[k] = !state.open[k]; haptic(); drawMarkets(root, m); });
    on(root, "[data-ind]", "click", (el) => { const k = "i:" + el.dataset.ind; state.open[k] = !state.open[k]; haptic(); drawMarkets(root, m); });
    on(root, "[data-row]", "click", (el) => { const k = "x:" + el.dataset.row; const was = state.open[k]; Object.keys(state.open).filter((o) => o.startsWith("x:")).forEach((o) => delete state.open[o]); state.open[k] = !was; haptic(); drawMarkets(root, m); });
    on(root, "[data-seg] button", "click", (el) => {
      const which = el.parentElement.dataset.seg; haptic();
      if (which === "story") state.ranges.story = el.dataset.k; else if (which === "horizon") state.horizon = el.dataset.k;
      else if (which.startsWith("r:")) return;
      drawMarkets(root, m);
    });
    on(root, "[data-group]", "click", (el) => { state.group = el.dataset.group; haptic(); drawMarkets(root, m); });
    if (m.story && !m.story.missing) {
      const range = state.ranges.story || "3M";
      if (range === "3M") { const s = m.story, x = axis(s.points), v = s.points.map((q) => q[1]);
        chart($("story"), { x, h: 250, lines: [{ v }], marks: byDay(s.markers), label: "S&P 500", yfmt: (val) => num(val, 0),
          read: (i) => `<span>${wday(x[i])}</span><span><b>${num(v[i], 0)}</b>${i ? ` <span class="${dir(v[i] - v[i - 1])}">${pct(v[i] / v[i - 1] - 1, 2)}</span>` : ""}</span>` }); }
      else seriesChart($("story"), "y:^GSPC", range);
    }
    root.querySelectorAll("[data-chartid]").forEach((box) => seriesChart(box, box.dataset.chartid, "1Y", { h: 170 }));
  }

  function earningsBlock(e) {
    if (!e || !(e.industries || []).length) return "";
    const inds = e.industries;
    const gs = inds.map((i) => i.growth).filter((g) => g != null);
    const lo = Math.min(-.1, ...gs), hi = Math.max(.1, ...gs), at = (g) => ((g - lo) / (hi - lo) * 100).toFixed(1);
    const head = `<div class="ind head" style="--z:${at(0)}%"><span></span><span></span><span class="num" style="font-weight:400">+1y EPS</span><span class="rev">90d rev</span></div>`;
    const rows = inds.map((i) => { const open = state.open["i:" + i.key], thin = i.coverage != null && i.coverage < .6;
      return `<button class="ind" data-ind="${esc(i.key)}" aria-expanded="${!!open}"><span class="nm">${esc(i.name)}</span>
        <span class="axis" style="--z:${at(0)}%">${i.growth != null ? `<i class="${thin ? "thin" : dir(i.growth)}" style="left:${at(i.growth)}%"></i>` : ""}</span>
        <span class="num ${dir(i.growth)}">${i.growth == null ? "—" : pct(i.growth, 0)}</span><span class="rev ${dir(i.revision)}">${i.revision == null ? "—" : pct(i.revision, 1)}</span></button>
        ${open ? companies(i) : ""}`; }).join("");
    const key = inds.some((i) => i.coverage != null && i.coverage < .6) ? '<p class="note">○ under 60% of companies with estimates</p>' : "";
    return sec("Earnings estimates", `${e.stale ? "stale, " : ""}${e.asof ? day(e.asof) : ""}`, head + rows + key);
  }

  function companies(i) {
    const list = i.companies || [];
    const meta = [i.covered != null && `${num(i.covered, 0)} of ${num(i.sampled, 0)} companies with estimates`, i.growth_0y != null && `this year ${pct(i.growth_0y, 0)}`].filter(Boolean).join(", ");
    if (!list.length) return `<div class="opened"><p class="dim">${meta || "No company detail in this refresh."}</p></div>`;
    return `<div class="opened"><table class="t"><thead><tr><th>Company</th><th class="num">+1y</th><th class="num" title="analysts raising / cutting in 30 days">30d ↑/↓</th><th class="num">90d rev</th></tr></thead><tbody>
      ${list.map((c) => `<tr><td>${esc(c.name)}<span class="sub">${esc(c.symbol)}${c.weight != null ? ", " + pctU(c.weight, 0) : ""}${c.analysts != null ? `, ${num(c.analysts, 0)} an.` : ""}</span></td>
        <td class="num ${dir(c.growth)}">${c.growth == null ? "—" : pct(c.growth, 0)}</td><td class="num">${c.up == null ? "—" : `${num(c.up, 0)}/${num(c.down || 0, 0)}`}</td>
        <td class="num ${dir(c.revision)}">${c.revision == null ? "—" : pct(c.revision, 1)}</td></tr>`).join("")}</tbody></table>${meta ? `<p class="note">${meta}</p>` : ""}</div>`;
  }

  function rankRow(r) {
    const w = Math.abs(r.v || 0) / r.hi * 50;
    const open = state.open["x:" + r.id];
    return `<button class="rank" data-row="${esc(r.id)}" aria-expanded="${!!open}"><span class="nm">${esc(r.name)}</span>
      <span class="bar0">${r.v != null ? `<i class="${dir(r.v)}" style="${r.v >= 0 ? "left:50%" : `left:${(50 - w).toFixed(1)}%`};width:${Math.max(.8, w).toFixed(1)}%"></i>` : ""}</span>
      <span class="num ${dir(r.v)}">${pct(r.v, Math.abs(r.v || 0) < .1 ? 1 : 0)}</span><span class="vol">${r.right ?? ""}</span></button>${open ? `<div class="opened"><div class="chart" data-chartid="${esc(r.id)}"></div>${r.days || ""}</div>` : ""}`;
  }

  function bigDays(row, days) {
    const picked = (row.strip || []).filter(([t, , z]) => Math.abs(z || 0) >= 1.5 || (days[t] || []).length)
      .sort((a, b) => Math.abs(b[2] || 0) - Math.abs(a[2] || 0)).slice(0, 4).sort((a, b) => (a[0] < b[0] ? 1 : -1));
    return picked.map(([t, r]) => `<div class="dayrow"><span class="when"><b>${day(t, false)}</b>${col(r, pct(r, 1))}</span><span>${(days[t] || []).slice(0, 2).map(hline).join("") || '<span class="dim">no news found</span>'}</span></div>`).join("");
  }

  function returnsBlock(m) {
    const groups = m.returns || [];
    if (!groups.length) return "";
    if (!groups.some((g) => g.group === state.group)) state.group = groups[0].group;
    const rows = groups.find((g) => g.group === state.group).rows;
    const k = state.horizon;
    const chips = `<div class="chips">${groups.map((g) => `<button data-group="${esc(g.group)}" aria-pressed="${g.group === state.group}">${esc(g.group)}</button>`).join("")}</div>`;
    const horizon = seg("horizon", [...HORIZONS, ["all", "All"]], k);
    let body;
    if (k === "all") {
      body = `<table class="heat"><thead><tr><th></th>${HORIZONS.map(([, l]) => `<th>${l}</th>`).join("")}</tr></thead><tbody>
        ${rows.map((r) => `<tr><td class="nm">${esc(r.name)}</td>${HORIZONS.map(([key]) => { const v = r.cells[key];
          return v == null ? "<td></td>" : `<td style="background:${heatFill(v, m.years[key])}">${minus(v) || "+"}${Math.abs(v * 100).toFixed(Math.abs(v) < .1 ? 1 : 0)}</td>`; }).join("")}</tr>`).join("")}</tbody></table>`;
    } else {
      const sorted = rows.slice().sort((a, b) => (b.cells[k] ?? -9) - (a.cells[k] ?? -9));
      const hi = Math.max(...rows.map((r) => Math.abs(r.cells[k] || 0))) || 1;
      body = `<div class="rank head"><span></span><span></span><span class="num" style="font-weight:400">${HORIZONS.find((h) => h[0] === k)[1]}</span><span class="vol">vol</span></div>
        ${sorted.map((r) => rankRow({ id: r.id, name: r.name, v: r.cells[k], hi, right: r.vol != null ? pctU(r.vol, 0) : "", days: bigDays(r, m.days || {}) })).join("")}`;
    }
    return sec("Returns", "", chips + horizon + body);
  }

  // ---------------- portfolio ----------------
  const OVERLAY = ["c2", "c3"];
  function drawPortfolio(root, p) {
    const pf = state.pf;
    if (!p.connected) { root.innerHTML = '<p class="empty">IBKR is not connected yet.</p>'; return; }
    const comps = p.comparisons || [];
    const funds = p.funds || [];
    const fxGain = funds.reduce((a, f) => a + (f.fx_gain || 0), 0);
    const colorOf = (name) => { const o = pf.on.find((c) => c.name === name); return o ? o.cls : null; };
    root.innerHTML = `
      <section class="sec hero"><div class="row"><div class="value">${eur(p.total)}</div><div class="day num dim">cash ${eur(p.cash)}<span class="dim">IBKR to ${day(p.asof)}</span></div></div>
        <div class="facts"><span>Gain<b>${col(p.gain, eurS(p.gain))}</b></span><span>Return<b>${pct(p.twr)}</b></span><span>YTD<b>${pct(p.ytd)}</b></span><span>EUR/USD<b>${col(fxGain, eurS(fxGain))}</b></span></div>
        ${seg("pf", [["1Y", "1Y"], ["YTD", "YTD"], ["MAX", "All"]], pf.range)}<div class="chart" id="pf-chart"></div></section>
      ${funds.length ? sec("Funds", "", funds.map((f) => `<button class="fund" data-fund="${esc(f.symbol)}" aria-expanded="${!!state.open["f:" + f.symbol]}" style="grid-template-columns:minmax(0,1fr) 110px 92px"><span><b>${esc(f.symbol)}</b> <span class="dim">${pctU(f.weight, 0)}</span><span class="dim" style="display:block;line-height:1.2">${esc(f.name)}</span></span>
          <span title="1 year in ${esc(f.currency)}">${spark(f.spark, { w: 110, h: 32 })}<span class="dim" style="display:block;text-align:right">${pct(f.local_1y, 0)} ${esc(f.currency)}</span></span>
          <span class="act">${eur(f.value)}<span class="dim">${col(f.gain, eurS(f.gain))}${f.currency !== "EUR" ? `<span style="display:block">FX ${col(f.fx_gain, eurS(f.fx_gain))}</span>` : ""}</span></span></button>${state.open["f:" + f.symbol] ? `<div class="opened"><div class="chart" data-chartid="h:${esc(f.symbol)}"></div></div>` : ""}`).join("")) : ""}
      ${comps.length ? sec("If you'd bought other funds", "", (() => { const hi = Math.max(...comps.map((c) => Math.abs(c.vs_you))) || 1;
          const all = state.open["o:comps"], shown = all ? comps : comps.filter((c, i) => i < 6 || colorOf(c.name));
          return shown.map((c) => { const k = colorOf(c.name), w = Math.abs(c.vs_you) / hi * 50;
            return `<button class="rank" data-comp="${esc(c.name)}" aria-pressed="${!!k}" style="grid-template-columns:minmax(0,1fr) minmax(0,.8fr) 70px"><span class="nm">${k ? `<i class="swatch" style="background:var(--${k})"></i>` : ""}${esc(c.name)}</span>
              <span class="bar0"><i class="${dir(c.vs_you)}" style="${c.vs_you >= 0 ? "left:50%" : `left:${(50 - w).toFixed(1)}%`};width:${Math.max(.8, w).toFixed(1)}%"></i></span><span class="num ${dir(c.vs_you)}">${eurS(c.vs_you)}</span></button>`; }).join("") +
            (comps.length > 6 ? `<button class="opener" data-opener="comps" aria-expanded="${!!all}">${all ? "Fewer" : "All funds"}<span class="dim">${comps.length}</span></button>` : ""); })()) : ""}
      ${mixBlock(p)}
      ${rebalanceBlock(p)}
      ${taxBlock(p)}
      ${tradesBlock(p)}
      ${issues(p.issues)}`;
    on(root, "[data-seg] button", "click", async (el) => { pf.range = el.dataset.k; haptic(); state.data.portfolio = await load("portfolio?range=" + pf.range); drawPortfolio(root, state.data.portfolio); });
    on(root, "[data-comp]", "click", (el) => {
      const n = el.dataset.comp; haptic();
      if (pf.on.some((c) => c.name === n)) pf.on = pf.on.filter((c) => c.name !== n);
      else { const free = OVERLAY.find((c) => !pf.on.some((o) => o.cls === c)); pf.on = free ? [...pf.on, { name: n, cls: free }] : [pf.on[1], { name: n, cls: pf.on[0].cls }]; }
      drawPortfolio(root, p);
    });
    on(root, "[data-opener]", "click", (el) => { const k = "o:" + el.dataset.opener; state.open[k] = !state.open[k]; haptic(); drawPortfolio(root, p); });
    on(root, "[data-fund]", "click", (el) => { const k = "f:" + el.dataset.fund; state.open[k] = !state.open[k]; haptic(); drawPortfolio(root, p); });
    root.querySelectorAll("[data-chartid]").forEach((box) => seriesChart(box, box.dataset.chartid, "1Y", { h: 170 }));
    const edit = $("edit-target"); if (edit) edit.onclick = () => editTargets(p);
    if ((p.value || []).length > 1) {
      const x = axis(p.value), v = p.value.map((q) => q[1]), paid = alongFilled(x, p.paid);
      const shown = comps.filter((c) => colorOf(c.name));
      const lines = [{ v, split: paid }, { v: paid, cls: "paid" }, ...shown.map((c) => ({ v: alongFilled(x, c.points), cls: colorOf(c.name) + " thin", name: c.name }))];
      const buys = {};
      (p.trades || []).filter((t) => t.shares > 0).forEach((t) => { const d = x.find((q) => q >= t.day); if (d) (buys[d] = buys[d] || []).push(t); });
      chart($("pf-chart"), { x, h: 260, area: true, lines, dots: buys, floor: 0, yfmt: keur, label: "value and paid in",
        read: (i) => `<span>${day(x[i])}</span><span><span class="k">you <b>${eur(v[i])}</b></span><span class="k">paid <b>${eur(paid[i])}</b></span>${shown.map((c, k) => `<span class="k"><i class="sw" style="--c:var(--${colorOf(c.name)})"></i><b>${eur(lines[2 + k].v[i])}</b></span>`).join("")}${buys[x[i]] ? `<span class="k">bought ${buys[x[i]].map((b) => `${num(b.shares, 0)} ${esc(b.symbol)}`).join(" + ")}</span>` : ""}</span>` });
    }
    const box = $("free-chart");
    if (box) {
      const [fx_, fv] = freeColumns(p.free_calendar || []);
      chart(box, { x: fx_, bars: fv, h: 150, yfmt: (val) => eur(val), label: "gain turning tax-free per month", endLabel: false, restAt: fv.findIndex((q) => q > 0),
        xlabels: [month(fx_[0]) + " " + fx_[0].slice(2, 4), month(fx_[23]) + " " + fx_[23].slice(2, 4)],
        read: (i) => `<span>tax-free from ${month(fx_[i])} ${fx_[i].slice(0, 4)}</span><b>${eur(fv[i])}</b>` });
    }
  }

  function mixBlock(p) {
    const rows = (p.allocation || []).filter((r) => r.value > 0 || r.target);
    if (!rows.length) return "";
    const off = (r) => r.target == null ? "" : `${sign(r.weight - r.target)}${fmt(Math.abs(r.weight - r.target) * 100, 1)} pp`;
    const pending = (p.allocation || []).filter((r) => r.symbol !== "CASH" && r.target && !r.value);
    return sec("Mix", '<button class="link" id="edit-target">Edit target</button>', rows.map((r) => `<div class="fund"><b>${r.symbol === "CASH" ? "Cash" : esc(r.symbol)}</b>
      <div class="track"><span class="${r.symbol === "CASH" ? "cash" : ""}" style="width:${(Math.min(1, r.weight) * 100).toFixed(1)}%"></span>${r.target != null ? `<i style="left:${(Math.min(1, r.target) * 100).toFixed(1)}%"></i>` : ""}</div>
      <div class="act">${pctU(r.weight)}<span class="dim">${r.target != null ? `target ${pctU(r.target)} (${off(r)})` : ""}</span></div></div>`).join("") +
      (pending.length ? `<p class="note">Not held yet: ${pending.map((r) => esc(r.symbol)).join(", ")}</p>` : ""));
  }

  function rebalanceBlock(p) {
    const rows = ((p.rebalance || {}).rows || []).filter((r) => r.shares);
    if (!rows.length) return "";
    const monthly = p.rebalance.monthly_deposit;
    return sec("Over target", monthly ? `${eur(monthly)} a month in` : "", `<table class="t">
      <thead><tr><th>Sell</th><th class="num">Costs now</th><th class="num" title="the relative fall that would pay for selling now">Break-even</th><th class="num" title="share of past windows it trailed the rest by more than break-even">Past odds</th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td>${r.shares} ${esc(r.symbol)}<span class="sub">${eur(r.proceeds)} (${pp(r.weight - r.target, 1)})</span></td>
        <td class="num">${eur(r.cost)}<span class="sub">${r.free_day ? "tax-free " + day(r.free_day) : r.tax > .005 ? "tax " + eur(r.tax) : "no tax"}</span></td>
        <td class="num">${r.break_even != null ? pctU(r.break_even, 2) : "—"}<span class="sub">${r.deposit_months != null ? "deposits " + Math.max(1, Math.round(r.deposit_months)) + " mo" : ""}</span></td>
        <td class="num">${r.odds ? pctU(r.odds.share_worse) : "—"}<span class="sub">${r.odds ? "n≈" + r.odds.independent : ""}</span></td></tr>`).join("")}</tbody></table>`);
  }

  function freeColumns(cal) {
    const months = {};
    cal.forEach((r) => { const k = r.day.slice(0, 7); months[k] = (months[k] || 0) + r.gain; });
    const now = new Date(), keys = [];
    for (let i = 0; i < 24; i++) { const d = new Date(now.getFullYear(), now.getMonth() + i, 1); keys.push(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`); }
    return [keys.map((k) => k + "-01"), keys.map((k) => Math.max(0, months[k] || 0))];
  }

  function taxBlock(p) {
    const cal = p.free_calendar || [];
    const open = state.open["o:lots"];
    return sec("Tax", `due ${day(p.tax.due)}`, `
      <div class="kv"><span>If sold today</span><span>${eur(p.tax.if_sold_today)}</span>
        <span>Gain already tax-free</span><span>${eur(p.tax.exempt_gain)}</span>
        <span>Realised ${new Date().getFullYear()}</span><span>${eur(p.tax.realised_this_year)}</span></div>
      ${cal.length ? `<div class="chart" id="free-chart"></div>` : '<p class="note">Every lot is tax-free.</p>'}
      <button class="opener" data-opener="lots" aria-expanded="${!!open}">Lots<span class="dim">${(p.lots || []).length}</span></button>
      ${open ? `<table class="t"><thead><tr><th>Fund</th><th>Bought</th><th class="num">Shares</th><th class="num">Gain</th><th class="num">Free</th></tr></thead><tbody>
        ${(p.lots || []).map((l) => `<tr><td>${esc(l.symbol)}</td><td>${l.bought ? day(l.bought) : "before history"}</td><td class="num">${num(l.shares, 0)}</td>
        <td class="num ${dir(l.gain)}">${eurS(l.gain)}</td><td class="num">${l.free_from && daysUntil(l.free_from) > 0 ? day(l.free_from) : "free"}</td></tr>`).join("")}</tbody></table>` : ""}`);
  }

  function tradesBlock(p) {
    const trades = (p.trades || []).slice().reverse();
    if (!trades.length) return "";
    const open = state.open["o:trades"];
    const judged = trades.filter((t) => t.vs_month != null && t.month_done);
    const avg = judged.length ? judged.reduce((a, t) => a + t.vs_month, 0) / judged.length : null;
    return sec("Trades", `paid ${avg == null ? "—" : pct(avg, 2)} vs month average`, `<button class="opener" data-opener="trades" aria-expanded="${!!open}">All trades<span class="dim">${trades.length}</span></button>
      ${open ? `<table class="t"><thead><tr><th>Day</th><th>Fund</th><th class="num">Shares</th><th class="num">€</th><th class="num" title="price paid against that month's average close; * month still open">vs month</th></tr></thead><tbody>
      ${trades.slice(0, 60).map((t) => `<tr><td>${day(t.day)}</td><td>${esc(t.symbol)}</td><td class="num">${num(t.shares, 0)}</td><td class="num">${eur(t.euros)}</td>
        <td class="num">${t.vs_month == null ? "—" : pct(t.vs_month, 2) + (t.month_done ? "" : "*")}</td></tr>`).join("")}</tbody></table>` : ""}`);
  }

  function editTargets(p) {
    const rows = (p.allocation || []).map((r) => ({ symbol: r.symbol, held: r.value > 0, pct: r.target != null ? +(r.target * 100).toFixed(2) : 0 }));
    if (!rows.some((r) => r.symbol === "CASH")) rows.push({ symbol: "CASH", held: true, pct: 0 });
    const draw = (panel) => {
      panel.querySelector("#t-rows").innerHTML = rows.map((r, i) => `<div class="trow"><span><b>${r.symbol === "CASH" ? "Cash" : esc(r.symbol)}</b><span class="sub">${r.symbol === "CASH" ? "kept uninvested" : r.held ? "held" : "not held yet"}</span></span>
        <input type="number" inputmode="decimal" min="0" max="100" step="0.5" data-i="${i}" value="${r.pct}" aria-label="${esc(r.symbol)} percent">
        ${r.symbol === "CASH" ? "<span></span>" : `<button type="button" class="x" data-del="${i}" aria-label="Remove ${esc(r.symbol)}"><svg viewBox="0 0 16 16"><path d="M3 3l10 10M13 3 3 13"/></svg></button>`}</div>`).join("");
      const total = rows.reduce((a, r) => a + Number(r.pct || 0), 0);
      panel.querySelector("#t-sum").innerHTML = `${fmt(total, total % 1 ? 1 : 0)}% <span class="dim">of 100%</span>`;
      panel.querySelector("#t-save").disabled = Math.abs(total - 100) > 1e-9;
      on(panel, "#t-rows input", "input", (el) => { rows[Number(el.dataset.i)].pct = el.value; const t = rows.reduce((a, r) => a + Number(r.pct || 0), 0);
        panel.querySelector("#t-sum").innerHTML = `${fmt(t, t % 1 ? 1 : 0)}% <span class="dim">of 100%</span>`; panel.querySelector("#t-save").disabled = Math.abs(t - 100) > 1e-9; });
      on(panel, "[data-del]", "click", (el) => { rows.splice(Number(el.dataset.del), 1); draw(panel); });
    };
    sheet("Target mix", `<div id="t-rows"></div>
      <form class="inline" id="t-add"><label style="flex:1">Add a listing, Yahoo symbol<input id="t-new" autocapitalize="characters" autocomplete="off" placeholder="VWCE.DE"></label><button class="btn quiet">Add</button></form>
      <div class="row" style="margin-top:16px;align-items:center"><span id="t-sum"></span><button class="btn" id="t-save">Save</button></div>`, (panel, close) => {
      draw(panel);
      panel.querySelector("#t-add").onsubmit = (e) => { e.preventDefault(); const s = panel.querySelector("#t-new").value.trim().toUpperCase();
        if (s && !rows.some((r) => r.symbol === s)) { rows.splice(rows.length - 1, 0, { symbol: s, held: false, pct: 0 }); panel.querySelector("#t-new").value = ""; draw(panel); } };
      panel.querySelector("#t-save").onclick = async () => {
        const weights = {}; rows.forEach((r) => { weights[r.symbol] = String(r.pct || "0"); });
        try { state.data.portfolio = await post("targets/save", { weights }); close(); toast("Target saved"); drawPortfolio($("view-portfolio"), state.data.portfolio); } catch (err) { toast(err.message); }
      };
    });
  }

  // ---------------- goals ----------------
  function drawGoals(root, g) {
    const goals = g.goals || [];
    const claimed = goals.reduce((a, x) => a + (x.claimed || 0), 0);
    const total = Math.max(g.available || 0, claimed, 1), free = Math.max(0, (g.available || 0) - claimed);
    root.innerHTML = `
      ${g.available != null && goals.length ? sec("Set aside", `${eur(g.available)} after tax`, `<div class="claims">${goals.map((x) => `<span style="width:${((x.claimed || 0) / total * 100).toFixed(2)}%">${(x.claimed || 0) / total > .14 ? esc(x.name) : ""}</span>`).join("")}<span class="free" style="width:${(free / total * 100).toFixed(2)}%"></span></div>
        <div class="kv">${goals.map((x) => `<span>${esc(x.name)} <span class="dim">${x.sell_day ? day(x.sell_day) : "no sell day"}</span></span><span>${eur(x.claimed || 0)}</span>`).join("")}<span>Free</span><span>${eur(free)}</span></div>
        <p class="note">Earliest sale first. Cash ${eur(g.cash)}</p>`) : ""}
      ${goals.map((x, i) => goalBlock(x, i)).join("") || sec("Goals", "", '<p class="empty">No goals yet.</p>')}
      <p style="margin-top:18px"><button class="btn quiet wide" id="add-goal">Add a goal</button></p>
      ${sec("Raise cash", "", `<form id="sell-form" class="form">
        <label class="wide">Net € needed<input id="sell-need" type="number" inputmode="decimal" min="1" step="1" required></label>
        <label>Sell on<input id="sell-day" type="date"></label><label>Could wait until<input id="sell-until" type="date"></label>
        <div class="wide"><button class="btn wide">Plan the sale</button></div></form><div id="sell-result"></div>`)}`;
    $("add-goal").onclick = () => goalForm(null);
    on(root, "[data-edit]", "click", (el) => goalForm(goals[Number(el.dataset.edit)]));
    $("sell-day").value = new Date().toISOString().slice(0, 10);
    $("sell-form").onsubmit = sellPlan;
    goals.forEach((x, i) => { const box = $("cone-" + i); if (box) cone(box, x.risk, x.to_sell); });
  }

  function goalBlock(x, i) {
    const r = x.risk, invested = x.to_sell > 1, b = badShare({ ...x, p10_euros: (r || {}).p10_euros });
    let body = `${goalTrack({ ...x, p10_euros: (r || {}).p10_euros })}
      <div class="row dim" style="margin:6px 0 4px"><span>${pctU(x.funded)} funded${b != null ? `, bad case <span class="${b < 1 ? "down" : ""}">${pctU(b)}</span>` : ""}${x.hard ? ", hard" : ""}</span><span>${x.end ? day(x.start, false) + " – " + day(x.end) : "open-ended"}</span></div>`;
    if (x.sell_day && !invested) body += `<div class="kv"><span>From cash</span><span>${eur(x.from_cash)}</span></div>`;
    else if (x.sell_day) {
      if (r && r.insufficient) body += `<p class="note">${r.days} days of prices: too few for ${r.sessions}-session windows.</p>`;
      else if (r) body += `<div class="chart" id="cone-${i}"></div>`;
      body += `<div class="kv"><span>Sell</span><span>${x.sale ? x.sale.sales.map((s) => s.shares + " " + esc(s.symbol)).join(" + ") : eur(x.to_sell)}</span>
        ${x.sale ? `<span>Tax and fees</span><span>${eur(x.sale.cost)}</span>` : ""}${x.from_cash > 1 ? `<span>From cash</span><span>${eur(x.from_cash)}</span>` : ""}</div>`;
    }
    if (x.cheaper_later) body += `<div class="kv"><span>Tax saved selling ${day(x.cheaper_later.day)}</span><span>${eur(x.cheaper_later.saving)}</span></div>`;
    body += `<p style="margin-top:10px"><button class="btn quiet" data-edit="${i}">Edit</button></p>`;
    return sec(`${esc(x.name)} <span class="dim" style="font-weight:400">${eur(x.amount)}</span>`, x.sell_day ? `sell ${day(x.sell_day)} (${inTime(x.sell_day)})` : "no sell day", body);
  }

  // a goal's outlook: the range of past outcomes from today to the sell day, p10 to p90, in euros
  function cone(box, risk, toSell) {
    const pts = (risk || {}).fan || [];
    if (pts.length < 3) return;
    const x = pts.map((p) => p[0]), val = (r) => toSell * (1 + r);
    const lo = pts.map((p) => val(p[1])), mid = pts.map((p) => val(p[2])), hi = pts.map((p) => val(p[3]));
    chart(box, { x, h: 200, band: [lo, hi], lines: [{ v: mid }], guide: toSell, label: "range of past outcomes to the sell day",
      yfmt: (v) => eur(v), xlabels: ["today", day(x[x.length - 1])], endLabel: false,
      read: (i) => `<span>${i ? day(x[i]) : "today"}</span><span><span class="k">p10 <b class="${lo[i] < toSell ? "down" : ""}">${eur(lo[i])}</b></span><span class="k">p50 <b>${eur(mid[i])}</b></span><span class="k">p90 <b>${eur(hi[i])}</b></span></span>` });
  }

  function goalForm(goal) {
    const g = goal || {};
    sheet(goal ? "Edit goal" : "New goal", `<form id="goal-form" class="form">
        <label>Name<input name="name" maxlength="40" required value="${esc(g.name || "")}"></label>
        <label>Amount €<input name="amount" type="number" inputmode="decimal" min="1" step="1" required value="${g.amount || ""}"></label>
        <label>Spend from<input name="start" type="date" value="${g.start || ""}"></label>
        <label>Spend until<input name="end" type="date" value="${g.end || ""}"></label>
        <label class="wide">Sell on (empty: the first spend day)<input name="sell" type="date" value="${g.sell || ""}"></label>
        <label>Can slip, months<input name="slip_months" type="number" min="0" max="36" step="1" value="${g.slip_months || 0}"></label>
        <label>Can shrink, %<input name="shrink" type="number" min="0" max="99" step="1" value="${g.shrink ? Math.round(g.shrink * 100) : 0}"></label>
        <label class="check wide"><input name="hard" type="checkbox" ${g.hard ? "checked" : ""}> Hard: neither amount nor date can give</label>
        <div class="wide row">${goal ? '<button type="button" class="btn danger" id="goal-del">Delete</button>' : "<span></span>"}<button class="btn">Save</button></div>
      </form>`, (panel, close) => {
      const form = panel.querySelector("#goal-form");
      form.onsubmit = async (e) => {
        e.preventDefault();
        const f = new FormData(form);
        const body = { original: goal ? goal.name : "", name: f.get("name"), amount: Number(f.get("amount")), start: f.get("start") || null, end: f.get("end") || null,
          sell: f.get("sell") || null, slip_months: Number(f.get("slip_months") || 0), shrink: Number(f.get("shrink") || 0) / 100, hard: f.get("hard") === "on" };
        try { state.data.goals = await post("goals/save", body); close(); toast("Goal saved"); drawGoals($("view-goals"), state.data.goals); } catch (err) { toast(err.message); }
      };
      const del = panel.querySelector("#goal-del");
      if (del) del.onclick = async () => {
        if (del.dataset.sure !== "1") { del.dataset.sure = "1"; del.textContent = "Tap again to delete"; return; }
        try { state.data.goals = await post("goals/delete", { name: goal.name }); close(); toast("Goal deleted"); drawGoals($("view-goals"), state.data.goals); } catch (err) { toast(err.message); }
      };
    });
  }

  async function sellPlan(event) {
    event.preventDefault();
    const out = $("sell-result");
    out.innerHTML = '<p class="dim" style="margin-top:10px">Planning…</p>';
    try {
      const r = await api("calc/sell", { need: Number($("sell-need").value), day: $("sell-day").value || null, until: $("sell-until").value || null });
      const row = (label, p) => `<tr><td>${label}<span class="sub">${p.sales.map((s) => s.shares + " " + esc(s.symbol)).join(" + ")}</span></td><td class="num">${eur(p.tax, 2)}</td><td class="num">${eur(p.fees, 2)}</td><td class="num">${eur(p.net)}</td></tr>`;
      const best = r.waiting.slice().sort((a, b) => b.saving - a.saving)[0];
      out.innerHTML = `<table class="t" style="margin-top:12px"><thead><tr><th></th><th class="num">Tax</th><th class="num">Fees</th><th class="num">You get</th></tr></thead><tbody>
          ${row("Cheapest", r.cheapest)}${r.keep_mix ? row("Keeps the mix", r.keep_mix) : ""}</tbody></table>
        ${r.saving > .5 ? `<div class="kv"><span>Cheapest saves</span><span>${eur(r.saving, 2)}</span><span>Mix off by</span><span>${eur(r.shifted)} for ≈${Math.round(r.rebuild_days / 30)} mo</span><span>Break-even</span><span>${pctU(r.break_even, 2)}</span></div>` : ""}
        ${best ? `<div class="kv"><span>Selling ${day(best.day)} saves</span><span>${eur(best.saving, 2)}</span><span>Break-even drop</span><span>${pctU(best.break_even, 2)}</span>${best.odds ? `<span>Waiting would have cost more</span><span>${pctU(best.odds.share_worse)} of the time</span>` : ""}</div>` : ""}`;
    } catch (e) { if (!(e instanceof Expired)) out.innerHTML = `<p class="issue">${esc(e.message)}</p>`; }
  }

  // boot
  if (demo) document.querySelector(".top").insertAdjacentHTML("beforebegin", '<p class="demo">Demo with made-up data. <a href="https://github.com/evucelic/macro-portfolio-dashboard">Source</a></p>');
  else if (!initData) { gate("<p>Open this from the bot's Dashboard button in Telegram.</p>"); return; }
  const startView = (tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param) || new URLSearchParams(location.search).get("view");
  show(VIEWS[startView] ? startView : "home");
})();
