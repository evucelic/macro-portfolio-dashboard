"use strict";
(() => {
  const tg = window.Telegram && window.Telegram.WebApp;
  const initData = tg && tg.initData ? tg.initData : "";
  const $ = (id) => document.getElementById(id);
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const state = { view: "home", charts: {}, pf: { range: "MAX", on: [] }, heatSel: null, heatOpen: {} };
  const LAST_VISIT = "bs.lastVisit";

  function theme() {
    const dark = tg && tg.colorScheme ? tg.colorScheme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    if (initData) try { tg.setHeaderColor(css("--ground")); tg.setBackgroundColor(css("--ground")); } catch (e) { /* old client */ }
  }
  theme();
  if (initData) {
    tg.ready(); tg.expand();
    try { if (tg.isVersionAtLeast("7.7")) tg.disableVerticalSwipes(); } catch (e) { /* old client */ }
    tg.onEvent("themeChanged", () => { theme(); rerender(); });
  }

  // formatting: minus signs, not hyphens; signs on every change
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (v, d) => Math.abs(v).toLocaleString("en-GB", { minimumFractionDigits: d, maximumFractionDigits: d });
  const eur = (v, d = 0) => v == null ? "—" : (v < 0 ? "−€" : "€") + fmt(v, d);
  const eurS = (v, d = 0) => v == null ? "—" : (v < 0 ? "−€" : "+€") + fmt(v, d);
  const pct = (v, d = 1) => v == null ? "—" : (v < 0 ? "−" : "+") + fmt(v * 100, d) + "%";
  const pctU = (v, d = 0) => v == null ? "—" : fmt(v * 100, d) + "%";
  const num = (v, d = 2) => v == null ? "—" : (v < 0 ? "−" : "") + fmt(v, d);
  const dir = (v) => v == null ? "" : v >= 0 ? "up" : "down";
  const signed = (v, d = 1) => `<span class="${dir(v)}">${pct(v, d)}</span>`;
  const signedE = (v) => `<span class="${dir(v)}">${eurS(v)}</span>`;
  const date = (s) => new Date(s.slice(0, 10) + "T00:00:00");
  const day = (s, y = true) => s ? date(s).toLocaleDateString("en-GB", y ? { day: "numeric", month: "short", year: "2-digit" } : { day: "numeric", month: "short" }) : "—";
  const month = (s) => date(s).toLocaleDateString("en-GB", { month: "short" });
  const daysUntil = (s) => Math.round((date(s) - new Date(new Date().toDateString())) / 864e5);
  const inDays = (s) => { const n = daysUntil(s); return n <= 0 ? "today" : n < 60 ? `in ${n} d` : `in ${Math.round(n / 30.44)} mo`; };
  const ago = (iso) => { const m = Math.round((Date.now() - new Date(iso)) / 6e4); return m < 60 ? m + " min" : m < 1440 ? Math.round(m / 60) + " h" : Math.round(m / 1440) + " d"; };
  const byUnit = (v, unit) => v == null ? "—" : unit === "%" ? pct(v, 1) : unit === "pp" ? num(v, 2) + " pp" : num(v, v >= 100 ? 0 : 1);
  const short = (s, n) => s.length > n ? s.slice(0, n - 1) + "…" : s;
  const link = (title, url) => url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(title)}</a>` : esc(title);
  const src = (s) => esc(String(s || "").replace(/_/g, " "));
  const sec = (title, meta, body, attrs = "") => `<section class="sec" ${attrs}><div class="sh"><h2>${title}</h2>${meta ? `<span class="meta">${meta}</span>` : ""}</div>${body}</section>`;
  const issues = (list) => (list || []).length ? sec("Data", "", list.map((i) => `<p class="issue">${esc(i)}</p>`).join("")) : "";

  function toast(text) { const t = $("toast"); t.textContent = text; t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), 3500); }
  function gate(html) { document.querySelector("main").innerHTML = `<div class="gate">${html}</div>`; document.querySelector(".tabs").hidden = true; }

  class Expired extends Error {}
  async function api(path, body) {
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
      toast(error.message + (cached ? " · showing the last copy" : ""));
      if (cached) return JSON.parse(cached);
      throw error;
    }
  }
  const post = async (path, body) => { const r = await api(path, body); sessionStorage.clear(); return r; };

  // navigation
  const VIEWS = { home: renderHome, markets: renderMarkets, portfolio: renderPortfolio, goals: renderGoals };
  function show(view) {
    state.view = view;
    document.querySelectorAll(".view").forEach((el) => (el.hidden = el.id !== "view-" + view));
    document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === view)));
    window.scrollTo(0, 0);
    const root = $("view-" + view);
    if (!root.innerHTML) root.innerHTML = '<div class="skeleton"></div>';
    VIEWS[view](root).catch((e) => { if (!(e instanceof Expired)) root.innerHTML = `<p class="empty">${esc(e.message)}</p>`; });
    if (initData && tg.HapticFeedback) try { tg.HapticFeedback.selectionChanged(); } catch (e) { /* old client */ }
  }
  function rerender() { if (VIEWS[state.view]) VIEWS[state.view]($("view-" + state.view)).catch(() => {}); }
  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
  const on = (root, sel, ev, fn) => root.querySelectorAll(sel).forEach((el) => el.addEventListener(ev, (e) => fn(el, e)));
  const width = () => Math.max(280, Math.min(608, document.querySelector("main").clientWidth - 32));

  function sheet(title, html, bind) {
    const s = $("sheet");
    s.innerHTML = `<div class="panel" role="dialog" aria-label="${esc(title)}"><div class="sh"><h2>${esc(title)}</h2><button class="x" data-close aria-label="Close"><svg viewBox="0 0 14 14"><path d="M2 2l10 10M12 2 2 12"/></svg></button></div>${html}</div>`;
    s.hidden = false;
    const close = () => { s.hidden = true; s.innerHTML = ""; document.removeEventListener("keydown", key); };
    const key = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", key);
    s.onclick = (e) => { if (e.target === s) close(); };
    on(s, "[data-close]", "click", close);
    if (bind) bind(s.querySelector(".panel"), close);
    return close;
  }

  // ---------------- SVG charts ----------------
  let clipN = 0;
  const scale = (lo, hi, a, b) => (v) => hi === lo ? (a + b) / 2 : a + (v - lo) / (hi - lo) * (b - a);
  const pathOf = (pts, x, y) => pts.map((p, i) => (i ? "L" : "M") + x(i).toFixed(1) + " " + y(p[1]).toFixed(1)).join("");
  const tip = (t) => `<title>${esc(t)}</title>`;

  // the meteogram curve: one line, coloured by which side of its rule it is on
  function curve(c, { h = 64, unmet = "not", unit = "", met = null } = {}) {
    const pts = c.points || [];
    if (pts.length < 2) return "";
    const W = width(), R = 48, T = 6, B = 16;
    const vals = pts.map((p) => p[1]).concat(c.rule != null ? [c.rule] : []);
    let lo = Math.min(...vals), hi = Math.max(...vals); const pad = (hi - lo) * .08 || 1; lo -= pad; hi += pad;
    const x = (i) => i / (pts.length - 1) * (W - R), y = scale(hi, lo, T, h - B);
    const d = pathOf(pts, x, y), last = pts[pts.length - 1];
    let lines = `<path class="curve met" d="${d}"/>`;
    if (c.rule != null) {
      const ry = y(c.rule), id = "k" + (++clipN);
      const above = `<clipPath id="${id}a"><rect x="-4" y="-20" width="${W + 8}" height="${ry + 20}"/></clipPath>`;
      const below = `<clipPath id="${id}b"><rect x="-4" y="${ry}" width="${W + 8}" height="${h - ry + 20}"/></clipPath>`;
      const [up, down] = c.passes === "above" ? ["met", unmet] : [unmet, "met"];
      lines = `<defs>${above}${below}</defs><path class="curve ${up}" clip-path="url(#${id}a)" d="${d}"/><path class="curve ${down}" clip-path="url(#${id}b)" d="${d}"/>
        <line class="ruleline" x1="0" x2="${W - R}" y1="${ry}" y2="${ry}"/><text x="${W - R + 6}" y="${ry + 4}">${esc(byUnit(c.rule, unit))}</text>`;
    }
    return `<svg class="chart" viewBox="0 0 ${W} ${h}" style="height:${h}px" role="img" aria-label="${esc(byUnit(last[1], unit))} on ${day(last[0])}">${tip(`${day(pts[0][0])} – ${day(last[0])}`)}
      ${lines}<circle cx="${x(pts.length - 1)}" cy="${y(last[1])}" r="3" class="${(met ?? (c.rule == null || (c.passes === "above") === (last[1] >= c.rule))) ? "fmet" : "f" + unmet}"/>
      <text x="0" y="${h - 2}">${day(pts[0][0])}</text><text x="${W - R}" y="${h - 2}" text-anchor="end">${day(last[0])}</text></svg>`;
  }

  // monthly changes as columns around zero, met side in blue
  function bars(c, { h = 64 } = {}) {
    const pts = c.points || [];
    if (!pts.length) return "";
    const W = width(), R = 48, T = 4, B = 16, n = pts.length, bw = (W - R) / n;
    const vals = pts.map((p) => p[1]); const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
    const y = scale(hi, lo, T, h - B), zero = y(0);
    const met = (v) => c.passes === "below" ? v < c.rule : v > c.rule;
    const cols = pts.map(([t, v], i) => `<rect class="${met(v) ? "fmet" : "fnot"}" x="${(i * bw + 1).toFixed(1)}" width="${Math.max(1, bw - 2).toFixed(1)}" y="${Math.min(zero, y(v)).toFixed(1)}" height="${Math.max(1, Math.abs(y(v) - zero)).toFixed(1)}" rx="1.5">${tip(`${month(t)} ${t.slice(0, 4)}: ${pct(v, 1)}`)}</rect>`).join("");
    const last = pts[n - 1];
    return `<svg class="chart" viewBox="0 0 ${W} ${h}" style="height:${h}px" role="img" aria-label="monthly change, last ${pct(last[1], 1)}">
      <line class="axis" x1="0" x2="${W - R}" y1="${zero}" y2="${zero}"/>${cols}<text x="${W - R + 6}" y="${y(last[1]) + 4}" class="lab">${pct(last[1], 1)}</text>
      <text x="0" y="${h - 2}">${month(pts[0][0])} ${pts[0][0].slice(2, 4)}</text><text x="${W - R}" y="${h - 2}" text-anchor="end">${month(last[0])} ${last[0].slice(2, 4)}</text></svg>`;
  }

  const SHORT = { "Semiconductors": "Chips", "Consumer Electronics": "Electronics", "Internet Content & Information": "Internet",
    "Aerospace & Defense": "Defense", "Pharmaceuticals": "Pharma", "Drug Manufacturers - General": "Pharma", "Interactive media": "Internet" };
  const industry = (n) => SHORT[n] || n.split(" - ")[0].split(" & ")[0];
  // industries as dots: filled = forecast growth, ring = none, dashed = too few estimates
  function dots(c) {
    const items = c.items || [];
    if (!items.length) return "";
    const W = width(), h = 58, step = W / items.length;
    return `<svg class="chart" viewBox="0 0 ${W} ${h}" style="height:${h}px" role="img" aria-label="${items.filter((i) => i.known && i.growth > 0).length} of ${items.length} growing">
      ${items.map((it, i) => { const cx = step * i + step / 2; const grow = it.known && it.growth > 0;
        return `<g>${tip(`${it.name}: ${it.growth == null ? "no estimate" : pct(it.growth, 1)}${it.known ? "" : " (thin coverage)"}`)}
          <circle cx="${cx}" cy="12" r="8" class="${grow ? "fmet" : ""}" fill="${grow ? "" : "none"}" stroke="${grow ? "none" : "var(--ink-3)"}" stroke-width="1.5" ${it.known ? "" : 'stroke-dasharray="3 2"'}/>
          <text x="${cx}" y="38" text-anchor="middle" class="lab">${esc(short(industry(it.name), Math.max(8, Math.floor(step / 7))))}</text>
          <text x="${cx}" y="53" text-anchor="middle">${it.growth == null ? "—" : pct(it.growth, 0)}</text></g>`; }).join("")}</svg>`;
  }

  // Fed meetings as probability columns: lower at the bottom, same, higher on top
  function fedCols(f) {
    const ms = f.meetings || [];
    if (!ms.length) return "";
    const W = width(), h = 132, T = 18, B = 34, gap = 14, cw = Math.min(64, (W - gap * (ms.length - 1)) / ms.length);
    const total = cw * ms.length + gap * (ms.length - 1), x0 = 0, H = h - T - B;
    const cols = ms.map((m, i) => {
      const x = x0 + i * (cw + gap), cut = m.cut || 0, hold = m.hold || 0, hike = m.hike || 0;
      const seg = (y0, frac, cls, label) => frac > 0.005 ? `<rect class="${cls}" x="${x}" width="${cw}" y="${(y0 - frac * H).toFixed(1)}" height="${Math.max(1, frac * H - 2).toFixed(1)}" rx="2">${tip(`${m.horizon}: ${label} ${pctU(frac)}`)}</rect>` : "";
      const b = T + H;
      return `${seg(b, cut, "fmet", "lower")}${seg(b - cut * H, hold, "fnot", "same")}${seg(b - (cut + hold) * H, hike, "fstress", "higher")}
        <text x="${x + cw / 2}" y="12" text-anchor="middle" class="strong">${pctU(cut)}</text>
        <text x="${x + cw / 2}" y="${h - 18}" text-anchor="middle" class="lab">${esc(m.horizon.replace("Next meeting", "Next").replace("In 6 months", "6 mo").replace("In a year", "1 y"))}</text>
        <text x="${x + cw / 2}" y="${h - 4}" text-anchor="middle">${day(m.date, false)}</text>`;
    }).join("");
    const lx = total + 18;
    const key = lx + 90 < W ? `<g transform="translate(${lx},${T + 6})">${[["fmet", "lower"], ["fnot", "same"], ["fstress", "higher"]].map(([c, l], i) =>
      `<rect class="${c}" x="0" y="${i * 20}" width="10" height="10" rx="2"/><text x="16" y="${i * 20 + 9}" class="lab">${l}</text>`).join("")}</g>` : "";
    return `<svg class="chart" viewBox="0 0 ${W} ${h}" style="height:${h}px" role="img" aria-label="odds of a lower rate by meeting">${cols}${key}</svg>`;
  }

  // a goal's outlook: the cone of past outcomes from today to the sell day, in euros
  function fan(risk, toSell) {
    const pts = risk.fan || [];
    if (pts.length < 3) return "";
    const W = width(), h = 120, R = 64, T = 8, B = 18;
    const t0 = date(pts[0][0]).getTime(), t1 = date(pts[pts.length - 1][0]).getTime();
    const x = (s) => (date(s).getTime() - t0) / (t1 - t0 || 1) * (W - R);
    const v = (r) => toSell * (1 + r);
    const all = pts.flatMap((p) => [v(p[1]), v(p[3])]).concat([toSell]);
    const lo = Math.min(...all), hi = Math.max(...all), y = scale(hi, lo, T, h - B);
    const band = pts.map((p, i) => (i ? "L" : "M") + x(p[0]).toFixed(1) + " " + y(v(p[3])).toFixed(1)).join("") +
      pts.slice().reverse().map((p) => "L" + x(p[0]).toFixed(1) + " " + y(v(p[1])).toFixed(1)).join("") + "Z";
    const mid = pts.map((p, i) => (i ? "L" : "M") + x(p[0]).toFixed(1) + " " + y(v(p[2])).toFixed(1)).join("");
    const end = pts[pts.length - 1], ex = W - R + 6;
    const labels = [[end[3], "p90", ""], [end[2], "p50", ""], [end[1], "p10", "down"]].map(([r, n, cls]) => [y(v(r)), `${eur(v(r))}`, n, cls]);
    for (let i = 1; i < labels.length; i++) if (labels[i][0] - labels[i - 1][0] < 13) labels[i][0] = labels[i - 1][0] + 13;
    return `<svg class="chart" viewBox="0 0 ${W} ${h}" style="height:${h}px" role="img" aria-label="p10 ${eur(v(end[1]))}, median ${eur(v(end[2]))} on ${day(end[0])}">
      <path d="${band}" fill="var(--up-wash)"/><path d="${mid}" class="curve met"/>
      <line class="ruleline" x1="0" x2="${W - R}" y1="${y(toSell)}" y2="${y(toSell)}"/>
      ${labels.map(([yy, t, n, cls]) => `<text x="${ex}" y="${yy + 4}" class="${cls ? "strong" : "lab"}" ${cls ? 'style="fill:var(--down)"' : ""}>${t}</text>`).join("")}
      <text x="0" y="${h - 3}">today</text><text x="${W - R}" y="${h - 3}" text-anchor="end">${day(end[0])}</text></svg>`;
  }

  // gain turning tax-free, month by month
  function columns(cal) {
    const months = {};
    cal.forEach((r) => { const k = r.day.slice(0, 7); months[k] = (months[k] || 0) + r.gain; });
    const now = new Date(), keys = [];
    for (let i = 0; i < 24; i++) { const d = new Date(now.getFullYear(), now.getMonth() + i, 1); keys.push(d.toISOString().slice(0, 7)); }
    const vals = keys.map((k) => Math.max(0, months[k] || 0)), hi = Math.max(...vals);
    if (!hi) return "";
    const W = width(), h = 90, T = 16, B = 16, bw = W / 24, y = scale(0, hi, h - B, T);
    const top = vals.indexOf(hi);
    return `<svg class="chart" viewBox="0 0 ${W} ${h}" style="height:${h}px" role="img" aria-label="gain turning tax-free per month">
      <line class="axis" x1="0" x2="${W}" y1="${h - B}" y2="${h - B}"/>
      ${vals.map((v, i) => v ? `<rect class="fmet" x="${(i * bw + 1).toFixed(1)}" width="${(bw - 2).toFixed(1)}" y="${y(v).toFixed(1)}" height="${(h - B - y(v)).toFixed(1)}" rx="1.5">${tip(`${month(keys[i] + "-01")} ${keys[i].slice(0, 4)}: ${eur(v)}`)}</rect>` : "").join("")}
      <text x="${top * bw + bw / 2}" y="${y(hi) - 4}" text-anchor="${top > 18 ? "end" : top < 3 ? "start" : "middle"}" class="lab">${eur(hi)}</text>
      ${keys.map((k, i) => k.endsWith("-01") || i === 0 ? `<text x="${i * bw + 1}" y="${h - 3}">${i === 0 ? month(k + "-01") : k.slice(0, 4)}</text>` : "").join("")}</svg>`;
  }

  // daily returns as columns around zero, weeks split by a gap line
  function daily(strip, days) {
    const W = width(), h = 70, T = 6, B = 16, n = strip.length, bw = W / n;
    const lo = Math.min(0, ...strip.map((s) => s[1])), hi = Math.max(0, ...strip.map((s) => s[1])), y = scale(hi, lo, T, h - B), zero = y(0);
    const dow = (t) => date(t).getDay();
    return `<svg class="chart" viewBox="0 0 ${W} ${h}" style="height:${h}px" role="img" aria-label="daily moves, ${n} sessions">
      <line class="axis" x1="0" x2="${W}" y1="${zero}" y2="${zero}"/>
      ${strip.map(([t, r], i) => `${i && dow(t) < dow(strip[i - 1][0]) ? `<line class="axis" x1="${i * bw}" x2="${i * bw}" y1="${T}" y2="${h - B}"/>` : ""}
        <rect class="${r >= 0 ? "fmet" : "fstress"}" x="${(i * bw + 1.5).toFixed(1)}" width="${(bw - 3).toFixed(1)}" y="${Math.min(zero, y(r)).toFixed(1)}" height="${Math.max(1, Math.abs(y(r) - zero)).toFixed(1)}" rx="1.5">${tip(`${day(t, false)}: ${pct(r, 2)}`)}</rect>
        ${(days[t] || []).length ? `<circle cx="${i * bw + bw / 2}" cy="${h - B + 6}" r="2" fill="var(--ink-2)"/>` : ""}`).join("")}
      <text x="0" y="${h - 1}">${day(strip[0][0], false)}</text><text x="${W}" y="${h - 1}" text-anchor="end">${day(strip[n - 1][0], false)}</text></svg>`;
  }

  // diverging bars in HTML: names and values stay text, the bar carries sign and size
  function diverge(rows, fmtv, attrs = () => "") {
    const hi = Math.max(...rows.map((r) => Math.abs(r.v || 0))) || 1;
    return `<div class="dv">${rows.map((r) => { const w = Math.abs(r.v || 0) / hi * 50;
      return `<div class="dvr ${r.cls || ""}" ${attrs(r)}><span class="nm">${r.sw ? `<i class="swatch" style="background:${r.sw}"></i>` : ""}${esc(r.name)}</span>
        <span class="dvt"><i class="${dir(r.v)}" style="${r.v >= 0 ? "left:50%" : `left:${50 - w}%`};width:${Math.max(.6, w)}%"></i></span>
        <span class="num ${dir(r.v)}">${fmtv(r.v)}</span></div>`; }).join("")}</div>`;
  }

  // one row per part: a filled track, an optional tick, the figure on the right
  function tracks(rows) {
    return `<div class="tracks">${rows.map((r) => `<div class="fund" ${r.attrs || ""}><b>${esc(r.label)}</b>
      <div class="track" ${r.title ? `title="${esc(r.title)}"` : ""}><span class="${r.cls || ""}" style="width:${(Math.min(1, Math.max(0, r.w)) * 100).toFixed(1)}%"></span>${r.tick != null ? `<i class="${r.tickCls || ""}" style="left:${(Math.min(1, Math.max(0, r.tick)) * 100).toFixed(1)}%"></i>` : ""}</div>
      <div class="act ${r.quiet ? "none" : ""}">${r.right}</div></div>`).join("")}</div>`;
  }

  // ---------------- Lightweight Charts ----------------
  const LWC = () => window.LightweightCharts;
  function makeChart(key, el, height) {
    if (state.charts[key]) { try { state.charts[key].remove(); } catch (e) { /* gone */ } }
    el.innerHTML = "";
    el.style.height = height + "px";
    return (state.charts[key] = LWC().createChart(el, {
      height, autoSize: true,
      layout: { attributionLogo: false, background: { color: css("--ground") }, textColor: css("--ink-3"), fontFamily: css("font-family") || "system-ui", fontSize: 11 },
      grid: { vertLines: { visible: false }, horzLines: { color: css("--rule") } },
      rightPriceScale: { borderVisible: false }, timeScale: { borderVisible: false, fixLeftEdge: true, fixRightEdge: true },
      crosshair: { mode: 0, vertLine: { color: css("--rule-2"), labelBackgroundColor: css("--ink-2") }, horzLine: { color: css("--rule-2"), labelBackgroundColor: css("--ink-2") } },
      handleScroll: { vertTouchDrag: false }, handleScale: { axisPressedMouseMove: false },
    }));
  }
  const asData = (pts) => (pts || []).map(([t, v]) => ({ time: t, value: v }));
  const line = (color, extra = {}) => ({ color, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerRadius: 3, ...extra });
  const euroAxis = { localization: { priceFormatter: (v) => "€" + Math.round(v).toLocaleString("en-GB") } };

  // a price with its headlines marked on the sessions they reached; tapping a mark lists that day's headlines
  function storyChart(key, el, s, out, height = 200) {
    if (!LWC() || !s || s.missing || !(s.points || []).length) { el.innerHTML = '<p class="empty">No prices yet.</p>'; return; }
    const chart = makeChart(key, el, height);
    const series = chart.addSeries(LWC().LineSeries, line(css("--ink"), { lineWidth: 1.75 }));
    series.setData(asData(s.points));
    const byDay = {};
    (s.markers || []).forEach((m) => (byDay[m.t] = byDay[m.t] || []).push(m));
    const marks = Object.keys(byDay).sort();
    LWC().createSeriesMarkers(series, marks.map((t) => ({ time: t, position: "aboveBar", shape: "circle", size: .5,
      color: byDay[t].some((m) => m.tier === 1) ? css("--down") : css("--ink-3") })));
    chart.timeScale().fitContent();
    const pts = new Map(s.points.map((p) => [p[0], p[1]]));
    const draw = (t) => {
      const i = s.points.findIndex((p) => p[0] === t), prev = i > 0 ? s.points[i - 1][1] : null;
      out.innerHTML = t ? `<div class="row dim"><span>${day(t)}</span><span>${prev ? signed(pts.get(t) / prev - 1, 2) : ""}</span></div>
        <ul class="list">${(byDay[t] || []).map((m) => `<li>${link(m.title, m.url)}<div class="meta">${src(m.source)}</div></li>`).join("") || '<li class="dim">No headline on file.</li>'}</ul>` : "";
    };
    draw(marks[marks.length - 1]);
    chart.subscribeClick((p) => { if (!p.time) return; const t = typeof p.time === "string" ? p.time : null; if (t) draw(byDay[t] ? t : marks.filter((m) => m <= t).pop() || t); });
  }

  function chartSheet(id, name, range = "1Y") {
    sheet(name || id, `<div class="seg" role="radiogroup">${["3M", "1Y", "5Y", "MAX"].map((r) => `<button role="radio" data-r="${r}" aria-checked="${r === range}">${r === "MAX" ? "All" : r}</button>`).join("")}</div>
      <div class="lwc" id="cs-chart" style="margin-top:10px"></div><div id="cs-day" class="picked"></div>`, async (panel, close) => {
      on(panel, "[data-r]", "click", (el) => { close(); chartSheet(id, name, el.dataset.r); });
      const s = await load(`series?id=${encodeURIComponent(id)}&range=${range}`);
      if (s.kind === "level" && !s.missing && LWC()) {
        const chart = makeChart("sheet", panel.querySelector("#cs-chart"), 240);
        chart.addSeries(LWC().LineSeries, line(css("--up"))).setData(asData(s.points));
        chart.timeScale().fitContent();
      } else storyChart("sheet", panel.querySelector("#cs-chart"), s, panel.querySelector("#cs-day"), 240);
    });
  }

  // ---------------- home ----------------
  function area(value, paid) {
    if (!value || value.length < 2) return "";
    const W = width(), h = 84, B = 14, paidOn = new Map((paid || []).map((p) => [p[0], p[1]]));
    let base = null;
    const pts = value.map(([t, v]) => [t, v, paidOn.has(t) ? (base = paidOn.get(t)) : base]);
    const all = pts.flatMap((p) => p[2] == null ? [p[1]] : [p[1], p[2]]);
    const lo = Math.min(...all), hi = Math.max(...all), y = scale(hi, lo, 4, h - B), x = (i) => i / (pts.length - 1) * W;
    const xy = (i, v) => x(i).toFixed(1) + " " + y(v).toFixed(1);
    const d = pts.map((p, i) => (i ? "L" : "M") + xy(i, p[1])).join("");
    const paidD = pts.filter((p) => p[2] != null).length > 1 ? pts.map((p, i) => p[2] == null ? "" : (i && pts[i - 1][2] != null ? "L" : "M") + xy(i, p[2])).join("") : "";
    let runs = "", from = 0;   // stretches below paid-in, redrawn in the loss colour
    const under = (p) => p[2] != null && p[1] < p[2];
    pts.forEach((p, i) => { if (i && under(p) !== under(pts[i - 1])) from = i - 1;
      if (under(p) && (i === pts.length - 1 || !under(pts[i + 1]))) runs += pts.slice(from, i + 1).map((q, k) => (k ? "L" : "M") + xy(from + k, q[1])).join(""); });
    return `<svg class="area" viewBox="0 0 ${W} ${h}" style="height:${h}px" aria-hidden="true"><path class="w" d="${d}L${W} ${h - B}L0 ${h - B}Z"/>
      ${paidD ? `<path class="p" d="${paidD}"/>` : ""}<path class="v" d="${d}"/>${runs ? `<path class="v under" d="${runs}"/>` : ""}
      <text x="0" y="${h - 2}">${day(pts[0][0])}</text><text x="${W}" y="${h - 2}" text-anchor="end">${day(pts[pts.length - 1][0])}</text></svg>`;
  }

  const bad = (g) => g.p10_euros == null || !g.amount ? null : ((g.claimed || 0) + g.p10_euros) / g.amount;
  const badCase = (g) => { const b = bad(g); return b == null ? "" : `, bad case <b class="${b < 1 ? "down" : ""}">${pctU(b)}</b>`; };
  const goalTrack = (g) => { const b = bad(g);
    return `<div class="track"><span style="width:${Math.min(100, (g.funded || 0) * 100).toFixed(1)}%"></span>${b != null ? `<i class="${b < 1 ? "down" : ""}" style="left:${Math.min(100, Math.max(0, b * 100)).toFixed(1)}%"></i>` : ""}</div>`; };

    function conditionCell(r) {
    const cls = r.status === "pass" ? "met" : r.status === "incomplete" ? "none" : "";
    const label = { vix: "VIX", fed_rate: "Fed", margin_debt: "Margin", market_dip: "Dip", sector: "Earnings" }[r.id] || r.name;
    return `<div class="cell ${cls}"><div class="n">${esc(label)}</div><div class="v">${r.status === "incomplete" ? "no data" : esc(String(r.value).replace(" m/m", ""))}</div></div>`;
  }

  function buyBlock(b) {
    const c = b.chosen;
    const orders = {};
    (c && c.orders || []).forEach((o) => (orders[o.symbol] = o));
    const rows = tracks((b.mix || []).map((m) => { const o = orders[m.symbol];
      return { label: m.symbol, w: m.weight, tick: m.target, title: `now ${pctU(m.weight, 1)}, target ${pctU(m.target, 1)}`, quiet: !o,
        right: o ? `+${o.quantity} sh<span class="dim">${eur(o.total)}</span>` : "—" }; }));
    return `${rows}
      <div class="row dim" style="margin-top:6px"><span>bar now · tick target</span><span>${c ? `fees ${eur(c.fees, 2)} · ${eur(c.left)} left` : "not enough for one share"}</span></div>
      <form class="inline" id="buy-form"><label style="flex:1">Other amount, €<input id="buy-amount" type="number" inputmode="decimal" min="1" step="1" placeholder="${Math.round(b.amount)}"></label><button class="btn quiet">Plan</button></form>`;
  }

  async function renderHome(root) {
    const o = await load("home");
    const last = localStorage.getItem(LAST_VISIT);
    const p = o.portfolio;
    $("asof").textContent = new Date().toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" }) + (p && p.priced ? ` · prices ${day(p.priced, false)}` : "");
    let html = "";
    if (p) {
      html += `<section class="sec hero tap" data-go="portfolio">
        <div class="row"><div class="value">${eur(p.total)}</div><div class="day num">${p.day_eur != null ? `${signedE(p.day_eur)} ${signed(p.day, 2)}<span class="dim">last session</span>` : ""}</div></div>
        ${area(p.spark, p.paid_spark)}
        <div class="facts"><span>Week<b>${pct(p.week)}</b></span><span>YTD<b>${pct(p.ytd)}</b></span><span>Since start<b>${pct(p.twr)}</b></span><span>Gain<b>${eurS(p.gain)}</b></span></div></section>`;
    } else html += sec("Portfolio", "", '<p class="empty">IBKR is not connected yet.</p>');
    if (o.buy) html += sec(o.buy.basis === "cash" ? "Buy now" : "Next buy", `${eur(o.buy.amount)} ${o.buy.basis}`, buyBlock(o.buy));
    const c = o.checklist;
    if (c) {
      const cond = c.rows.filter((r) => !r.context), ctx = c.rows.filter((r) => r.context && r.status !== "incomplete");
      html += sec("Entry conditions", `<button class="link" data-go="markets">${esc(c.label)}</button>`,
        `<div class="strip5 tap" data-go="markets">${cond.map(conditionCell).join("")}</div>
        ${ctx.length ? `<div class="ctx">${ctx.map((r) => `<span class="${r.status === "stress" ? "stress" : ""}">${esc(r.name.replace("Baa credit spread", "Credit"))} ${r.status === "stress" ? "stressed" : "calm"}</span>`).join("")}</div>` : ""}`);
    }
    if ((o.goals || []).length) {
      html += sec("Goals", `<button class="link" data-go="goals">All</button>`, o.goals.map((g) => `
        <div class="goal tap" data-go="goals"><div class="row"><span>${esc(g.name)}</span><span class="dim">${g.sell_day ? "sell " + day(g.sell_day) : "no date"}</span></div>
        ${goalTrack(g)}<div class="row dim"><span>${pctU(g.funded)} of ${eur(g.amount)}${badCase(g)}</span><span>${g.sell_day ? inDays(g.sell_day) : ""}</span></div></div>`).join(""));
    }
    if ((o.moves || []).length) {
      html += sec("Unusual days", "your funds", `<ul class="list">${o.moves.slice(0, 4).map((m) => `
        <li class="tap" data-series="${esc(m.id)}" data-name="${esc(m.name)}"><div class="row"><b>${esc(m.name)} ${day(m.t, false)}</b><span class="num">${signed(m.r, 2)} <span class="dim">${(m.z >= 0 ? "+" : "−") + Math.abs(m.z).toFixed(1)}σ</span></span></div>
        <div class="meta">${m.headlines.length ? m.headlines.map((h) => esc(h.title)).join(" / ") : "no headline on file"}</div></li>`).join("")}</ul>`);
    }
    const t = o.tax;
    if (t) {
      html += sec("Tax", "", `<div class="kv tap" data-go="portfolio"><span>If sold today</span><span>${eur(t.if_sold_today)}</span>
        <span>Next tax-free</span><span>${t.next_free ? `${day(t.next_free.day)}, ${esc(t.next_free.symbol)} ${eur(t.next_free.gain)}` : "all free"}</span>
        <span>Realised ${new Date().getFullYear()}</span><span>${eur(t.realised_this_year)}</span></div>`);
    }
    const news = o.news || [];
    if (news.length) html += sec("Headlines", "", `<ul class="list">${news.map((n) => `
      <li>${last && n.published > last ? '<span class="new" aria-label="new"></span>' : ""}${link(n.title, n.url)}<div class="meta">${src(n.source)}, ${ago(n.published)} ago</div></li>`).join("")}</ul>`);
    html += issues(o.issues);
    root.innerHTML = html;
    on(root, "[data-go]", "click", (el, e) => { if (e.target.closest("form, a")) return; e.stopPropagation(); show(el.dataset.go); });
    on(root, "[data-series]", "click", (el) => chartSheet(el.dataset.series, el.dataset.name || ""));
    const form = $("buy-form");
    if (form) form.onsubmit = (e) => { e.preventDefault(); buyPlan(Number($("buy-amount").value)); };
    localStorage.setItem(LAST_VISIT, new Date().toISOString());
  }

  async function buyPlan(amount) {
    if (!amount) return;
    try {
      const r = await api("calc/buy", { amount });
      const c = r.chosen;
      sheet(`Buy for ${eur(amount)}`, c ? `<table class="t"><thead><tr><th>Fund</th><th class="num">Shares</th><th class="num">Price</th><th class="num">Cost</th></tr></thead><tbody>
        ${c.orders.map((o) => `<tr><td>${esc(o.symbol)}</td><td class="num">${o.quantity}</td><td class="num">${num(o.price)} ${esc(o.currency)}</td><td class="num">${eur(o.total, 2)}</td></tr>`).join("")}</tbody></table>
        <div class="kv"><span>Fees</span><span>${eur(c.fees, 2)} (${pctU(c.fee_share, 2)})</span><span>Left over</span><span>${eur(c.left, 2)}</span><span>Largest gap to target after</span><span>${fmt(c.off_mix * 100, 1)} pp</span></div>`
        : '<p class="empty">Not enough for one share.</p>');
    } catch (e) { if (!(e instanceof Expired)) toast(e.message); }
  }

  // ---------------- markets ----------------
  const HEAT = [["d1", "1D"], ["w1", "1W"], ["m1", "1M"], ["m3", "3M"], ["ytd", "YTD"], ["y1", "1Y"]];
  // five steps of |z| in half-σ bands; each theme's steps stay where its text keeps 4.5:1 (dark flips to dark text on the last)
  const STEPS = { light: [.12, .28, .45, .62, .8], dark: [.12, .28, .44, .6, .85] };
  const heatFill = (z) => { const k = Math.min(4, Math.floor(Math.abs(z) / .5)), dark = document.documentElement.dataset.theme === "dark";
    return [`color-mix(in oklab, var(${z >= 0 ? "--up" : "--down"}) ${Math.round(STEPS[dark ? "dark" : "light"][k] * 100)}%, var(--band))`, dark && k === 4 ? "var(--ground)" : "var(--ink)"]; };
  function heatCell(c) {
    if (!c || c.z == null) return `<td class="h" style="background:var(--band);color:var(--ink-3)">${c ? heatPct(c.r) : ""}</td>`;
    const [bg, fg] = heatFill(c.z);
    return `<td class="h" style="background:${bg};color:${fg}" title="${pct(c.r, 2)}, ${(c.z >= 0 ? "+" : "−") + Math.abs(c.z).toFixed(1)}σ">${heatPct(c.r)}</td>`;
  }
  const heatPct = (r) => r == null ? "" : (r >= 0 ? "+" : "−") + Math.abs(r * 100).toFixed(Math.abs(r) < .1 ? 1 : 0);

  function metric(r, fed) {
    const ch = r.chart || {};
    const status = r.context ? (r.status === "stress" ? ["stress", "stressed"] : ["met", "calm"])
      : r.status === "pass" ? ["met", "met"] : r.status === "incomplete" ? ["none", "no data"] : ["not", "not met"];
    const unmet = r.context ? "stress" : "not";
    const trend = fed && (fed.trend || []).length > 1 ? `<div class="dim" style="margin-top:10px">Odds of a lower rate in 6 months</div>${curve({ points: fed.trend.map(([t, v]) => [t, v / 100]) }, { h: 48, unit: "%" })}` : "";
    const graphic = ch.kind === "line" ? curve(ch, { unmet, unit: ch.unit, met: r.status === "incomplete" ? null : status[0] === "met" }) : ch.kind === "bars" ? bars(ch) : ch.kind === "dots" ? dots(ch)
      : ch.kind === "fed" && fed ? fedCols(fed) + trend : "";
    const old = r.observed && daysUntil(r.observed) < -7 ? `observed ${day(r.observed)}` : "";
    const facts = [r.context ? "" : r.rule, r.sub, old].filter(Boolean);
    return `<div class="metric"><div class="row"><h3>${esc(r.name)} <span class="state ${status[0]}">${status[1]}</span></h3><span class="val num">${esc(r.value)}</span></div>
      ${facts.map((f) => `<p class="sub">${esc(f)}</p>`).join("")}${graphic}</div>`;
  }

  async function renderMarkets(root) {
    const m = await load("markets");
    const rows = {};
    const g = m.regime;
    let html = "";
    if (g) {
      const fed = m.fed;
      html += sec("Regime", `${esc(g.label)}${fed && fed.range ? ` · Fed ${fed.range[0].toFixed(2)}–${fed.range[1].toFixed(2)}%` : ""}`, g.rows.filter((r) => !r.context).map((r) => metric(r, fed)).join(""));
      const ctx = g.rows.filter((r) => r.context);
      if (ctx.length) html += sec("Context", "", ctx.map((r) => metric(r)).join(""));
    }
    if (m.story && !m.story.missing) html += sec("S&P 500 in €", "3 months · dots are headlines", `<div class="lwc" id="story"></div><div id="story-day" class="picked"></div>`);
    if ((m.fx || []).length) {
      html += sec("Euro", "1 month · tap for the chart", diverge(m.fx.map((f) => ({ name: f.name, v: f.cells.m1 && f.cells.m1.r, id: f.id, last: f.last })),
        (v) => pct(v, 1), (r) => `data-chart="${esc(r.id)}" data-name="${esc(r.name)}"`) +
        `<div class="row dim" style="margin-top:6px"><span>right = stronger €</span><span>${m.fx.map((f) => `${esc(f.name.slice(4))} ${num(f.last, f.last >= 100 ? 1 : 4)}`).slice(0, 3).join(" · ")}</span></div>`);
    }
    const heatRows = (list) => list.map((r) => { rows[r.id] = r; return `<tr class="tap ${state.heatSel === r.id ? "sel" : ""}" data-heat="${esc(r.id)}">
        <td class="nm">${esc(r.name)}</td>${HEAT.map(([k]) => heatCell(r.cells[k])).join("")}</tr>
        ${state.heatSel === r.id ? `<tr><td colspan="7" style="border:0">${heatDetail(r, m.days)}</td></tr>` : ""}`; }).join("");
    if ((m.heat || []).length) {
      html += sec("What moved", "in €, % · colour = size vs its own volatility", `<table class="heat"><thead><tr><th></th>${HEAT.map(([, l]) => `<th>${l}</th>`).join("")}</tr></thead><tbody>
        ${m.heat.map((gr, i) => { const open = state.heatOpen[gr.group] ?? i < 2;
          return `<tr class="grp tap" data-grp="${esc(gr.group)}" aria-expanded="${open}"><td colspan="7">${esc(gr.group)} <span class="caret"></span></td></tr>${open ? heatRows(gr.rows) : ""}`; }).join("")}</tbody></table>
        <div class="scale"><span>−2σ</span><b>${[-2.2, -1.7, -1.2, -.7, -.2, .2, .7, 1.2, 1.7, 2.2].map((z) => `<i style="background:${heatFill(z)[0]}"></i>`).join("")}</b><span>+2σ</span></div>`);
    }
    if ((m.news || []).length) html += sec("Headlines", "last 3 days", `<ul class="list">${m.news.map((n) => `
      <li>${link(n.title, n.url)}<div class="meta">${src(n.source)}, ${ago(n.published)} ago${n.region && n.region !== "global" ? ", " + esc(n.region) : ""}</div></li>`).join("")}</ul>`);
    root.innerHTML = html;
    if (m.story && !m.story.missing) storyChart("story", $("story"), m.story, $("story-day"));
    on(root, "[data-grp]", "click", (el) => { state.heatOpen[el.dataset.grp] = el.getAttribute("aria-expanded") !== "true"; renderMarkets(root); });
    on(root, "[data-heat]", "click", (el) => { state.heatSel = state.heatSel === el.dataset.heat ? null : el.dataset.heat; renderMarkets(root); });
    on(root, "[data-chart]", "click", (el) => chartSheet(el.dataset.chart, el.dataset.name));
  }

  function heatDetail(r, days) {
    const strip = r.strip || [];
    if (!strip.length) return "";
    const big = strip.filter(([t, , z]) => Math.abs(z || 0) >= 1.5 || (days[t] || []).length).sort((a, b) => Math.abs(b[2] || 0) - Math.abs(a[2] || 0)).slice(0, 5)
      .sort((a, b) => (a[0] < b[0] ? 1 : -1));
    const wd = (t) => date(t).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
    return `<div class="detail">${daily(strip, days)}
      ${big.map(([t, ret]) => `<div class="day"><span><span class="${dir(ret)}">${pct(ret, 1)}</span><br><span class="dim">${wd(t)}</span></span>
        <span>${(days[t] || []).slice(0, 2).map((h) => link(h.title, h.url)).join("<br>") || '<span class="dim">no headline on file</span>'}</span></div>`).join("")}
      <p style="margin-top:6px"><button class="link" data-chart="${esc(r.id)}" data-name="${esc(r.name)}">Open chart</button></p></div>`;
  }

  // ---------------- portfolio ----------------
  const OVERLAY = ["--c2", "--c3"];
  async function renderPortfolio(root) {
    const pf = state.pf;
    const p = await load("portfolio?range=" + pf.range);
    if (!p.connected) { root.innerHTML = '<p class="empty">IBKR is not connected yet.</p>'; return; }
    const comps = p.comparisons || [];
    const youEnd = p.value && p.value.length ? p.value[p.value.length - 1][1] : null;
    const colorOf = (name) => { const o = pf.on.find((x) => x.name === name); return o ? css(o.color) : null; };
    root.innerHTML = `
      <section class="sec hero"><div class="row"><div class="value">${eur(p.total)}</div><div class="day num dim">cash ${eur(p.cash)}<br>IBKR to ${day(p.asof)}</div></div>
        <div class="facts"><span>Gain<b>${eurS(p.gain)}</b></span><span>Return<b>${pct(p.twr)}</b></span><span>YTD<b>${pct(p.ytd)}</b></span><span>Tax if sold<b>${eur(p.tax.if_sold_today)}</b></span></div>
        <div class="controls"><div class="seg" role="radiogroup" id="pf-range">${["1Y", "YTD", "MAX"].map((r) => `<button role="radio" data-r="${r}" aria-checked="${pf.range === r}">${r === "MAX" ? "All" : r}</button>`).join("")}</div><span class="dim">dots = your buys</span></div>
        <div class="lwc" id="pf-chart"></div><div class="legend" id="pf-legend"></div></section>
      ${comps.length ? sec("Other funds, your trades", `vs your ${eur(youEnd)}`,
        diverge(comps.map((c) => ({ name: c.name, v: c.vs_you, cls: colorOf(c.name) ? "on" : "", sw: colorOf(c.name) })), eurS, (r) => `data-comp="${esc(r.name)}" role="button" tabindex="0"`) +
        `<p class="note">Same euros, same days. Tap to chart.</p>`) : ""}
      ${mixBlock(p)}
      ${rebalanceBlock(p)}
      ${taxBlock(p)}
      ${tradesBlock(p)}
      ${issues(p.issues)}`;
    on(root, "#pf-range button", "click", (el) => { pf.range = el.dataset.r; renderPortfolio(root); });
    on(root, "[data-comp]", "click", (el) => {
      const n = el.dataset.comp;
      if (pf.on.some((x) => x.name === n)) pf.on = pf.on.filter((x) => x.name !== n);
      else { const free = OVERLAY.find((c) => !pf.on.some((x) => x.color === c)); pf.on = free ? [...pf.on, { name: n, color: free }] : [pf.on[1], { name: n, color: pf.on[0].color }]; }
      renderPortfolio(root);
    });
    const edit = $("edit-target"); if (edit) edit.onclick = () => editTargets(p);
    drawPortfolio(p, comps.filter((c) => colorOf(c.name)), colorOf);
  }

  function drawPortfolio(p, comps, colorOf) {
    if (!LWC() || !(p.value || []).length) return;
    const chart = makeChart("pf", $("pf-chart"), 230);
    chart.applyOptions(euroAxis);
    const floor = (base) => { const r = base(); if (r && r.priceRange.minValue < 0) r.priceRange.minValue = 0; return r; };
    const value = chart.addSeries(LWC().AreaSeries, { lineColor: css("--up"), lineWidth: 2, topColor: css("--up-wash"), bottomColor: "rgba(0,0,0,0)",
      priceLineVisible: false, lastValueVisible: false, autoscaleInfoProvider: floor });
    chart.priceScale("right").applyOptions({ scaleMargins: { top: .08, bottom: 0 } });
    value.setData(asData(p.value));
    const paid = chart.addSeries(LWC().LineSeries, line(css("--ink-3"), { lineWidth: 1, lineStyle: 2, crosshairMarkerVisible: false }));
    paid.setData(asData(p.paid));
    const lines = comps.map((c) => { const s = chart.addSeries(LWC().LineSeries, line(colorOf(c.name), { lineWidth: 1.5 })); s.setData(asData(c.points)); return [c, s]; });
    const dates = p.value.map((v) => v[0]), marks = {};
    (p.trades || []).filter((t) => t.shares > 0 && t.day >= dates[0]).forEach((t) => { const d = dates.find((x) => x >= t.day); if (d) (marks[d] = marks[d] || []).push(t); });
    LWC().createSeriesMarkers(value, Object.keys(marks).sort().map((t) => ({ time: t, position: "inBar", shape: "circle", color: css("--ink"), size: .4 })));
    chart.timeScale().fitContent();
    const box = $("pf-legend");
    const draw = (param) => {
      const at = (s, pts) => { const v = param ? param.seriesData.get(s) : null; return v ? v.value : pts.length ? pts[pts.length - 1][1] : null; };
      const t = param && param.time;
      box.innerHTML = `${t ? `<div class="dim">${day(t)}</div>` : ""}
        <div class="item"><span class="sw" style="--c:${css("--up")}"></span><span class="nm">You</span><span class="num">${eur(at(value, p.value))}</span></div>
        <div class="item"><span class="sw dash" style="--c:${css("--ink-3")}"></span><span class="nm">Paid in</span><span class="num">${eur(at(paid, p.paid))}</span></div>
        ${lines.map(([c, s]) => `<div class="item"><span class="sw" style="--c:${colorOf(c.name)}"></span><span class="nm">${esc(c.name)}</span><span class="num">${eur(at(s, c.points))}</span></div>`).join("")}
        ${t && marks[t] ? `<div class="item"><span class="sw" style="--c:${css("--ink")}"></span><span class="nm">Bought ${marks[t].map((b) => `${num(b.shares, 0)} ${esc(b.symbol)}`).join(" + ")}</span><span class="num">${eur(marks[t].reduce((a, b) => a + b.euros, 0))}</span></div>` : ""}`;
    };
    draw(null);
    chart.subscribeCrosshairMove((param) => draw(param.time ? param : null));
  }

  function mixBlock(p) {
    const rows = (p.allocation || []).filter((r) => r.value > 0 || r.target);
    if (!rows.length) return "";
    const name = (s) => s === "CASH" ? "Cash" : s;
    const ppOff = (r) => r.target == null ? "" : `${r.weight - r.target >= 0 ? "+" : "−"}${fmt(Math.abs(r.weight - r.target) * 100, 1)} pp`;
    return sec("Mix", '<button class="link" id="edit-target">Edit target</button>', tracks(rows.map((r) => ({
      label: name(r.symbol), w: r.weight, tick: r.target, cls: r.symbol === "CASH" ? "free" : "", title: r.target != null ? `target ${pctU(r.target, 1)}` : "",
      right: `${pctU(r.weight)}<span class="dim">${ppOff(r)}</span>` }))) + `<div class="row dim" style="margin-top:6px"><span>bar now · tick target</span><span></span></div>`);
  }

  function rebalanceBlock(p) {
    const rows = ((p.rebalance || {}).rows || []).filter((r) => r.shares);
    const monthly = (p.rebalance || {}).monthly_deposit;
    if (!rows.length) return "";
    return sec("Rebalance or pay tax", monthly ? `${eur(monthly)} a month in` : "", `<table class="t">
      <thead><tr><th>Over target</th><th class="num">Sell now costs</th><th class="num">Break-even</th><th class="num">Past odds</th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td>${esc(r.symbol)} <span class="dim">${pct(r.weight - r.target, 1).replace("%", " pp")}</span><span class="sub">${r.shares} sh, ${eur(r.proceeds)}</span></td>
        <td class="num">${eur(r.cost)}<span class="sub">${r.free_day ? "free " + day(r.free_day) : r.tax > 0.005 ? "tax " + eur(r.tax) : "no tax"}</span></td>
        <td class="num">${r.break_even != null ? pctU(r.break_even, 2) : "—"}<span class="sub">${r.deposit_months != null ? "deposits fix it in " + Math.max(1, Math.round(r.deposit_months)) + " mo" : ""}</span></td>
        <td class="num">${r.odds ? pctU(r.odds.share_worse) : "—"}<span class="sub">${r.odds ? "n≈" + r.odds.independent : ""}</span></td></tr>`).join("")}</tbody></table>
      <p class="note">Past odds: share of past windows it trailed by more than break-even.</p>`);
  }

  function taxBlock(p) {
    const cal = p.free_calendar || [];
    return sec("Tax", `due ${day(p.tax.due)}`, `
      <div class="kv"><span>If sold today, 12% of ${eur(p.tax.taxable_gain)}</span><span>${eur(p.tax.if_sold_today)}</span>
        <span>Gain already tax-free</span><span>${eur(p.tax.exempt_gain)}</span>
        <span>Realised ${new Date().getFullYear()}</span><span>${eur(p.tax.realised_this_year)}</span></div>
      ${cal.length ? `<div class="dim" style="margin-top:14px">Gain turning tax-free, next 24 months</div>${columns(cal)}` : '<p class="note">Every lot is tax-free.</p>'}
      <details><summary>All lots, first sold first</summary><table class="t"><thead><tr><th>Fund</th><th>Bought</th><th class="num">Shares</th><th class="num">Gain</th><th class="num">Free</th></tr></thead><tbody>
        ${(p.lots || []).map((l) => `<tr><td>${esc(l.symbol)}</td><td>${l.bought ? day(l.bought) : "before history"}</td><td class="num">${num(l.shares, 0)}</td>
        <td class="num ${dir(l.gain)}">${eur(l.gain)}</td><td class="num">${l.free_from && daysUntil(l.free_from) > 0 ? day(l.free_from) : "free"}</td></tr>`).join("")}</tbody></table></details>`);
  }

  function tradesBlock(p) {
    const trades = (p.trades || []).slice().reverse();
    if (!trades.length) return "";
    const judged = trades.filter((t) => t.vs_month != null && t.month_done);
    const avg = judged.length ? judged.reduce((a, t) => a + t.vs_month, 0) / judged.length : null;
    return sec("Trades", `${trades.length} · paid ${avg == null ? "—" : pct(avg, 2)} vs month mean`, `<details><summary>Show trades</summary><table class="t"><thead><tr><th>Day</th><th>Fund</th><th class="num">Shares</th><th class="num">€</th><th class="num">vs month</th></tr></thead><tbody>
      ${trades.slice(0, 40).map((t) => `<tr><td>${day(t.day)}</td><td>${esc(t.symbol)}</td><td class="num">${num(t.shares, 0)}</td><td class="num">${eur(t.euros)}</td>
        <td class="num">${t.vs_month == null ? "—" : pct(t.vs_month, 2) + (t.month_done ? "" : "*")}</td></tr>`).join("")}</tbody></table>
      <p class="note">vs month: price paid against that month's mean close. * month still open.</p></details>`);
  }

  function editTargets(p) {
    const rows = p.allocation || [];
    sheet("Target mix", `<form id="target-form" class="form">${rows.map((r) => `<label>${esc(r.symbol === "CASH" ? "Cash" : r.symbol)} %<input type="number" min="0" max="100" step="0.5" name="${esc(r.symbol)}" value="${r.target != null ? +(r.target * 100).toFixed(2) : 0}"></label>`).join("")}
        ${rows.some((r) => r.symbol === "CASH") ? "" : '<label>Cash %<input type="number" min="0" max="100" step="0.5" name="CASH" value="0"></label>'}
        <div class="wide row"><span class="dim" id="target-sum"></span><button class="btn">Save</button></div></form>`, (panel, close) => {
      const form = panel.querySelector("#target-form");
      const sum = () => { const t = [...form.querySelectorAll("input")].reduce((a, i) => a + Number(i.value || 0), 0); panel.querySelector("#target-sum").textContent = `${t}% of 100%`; };
      form.oninput = sum; sum();
      form.onsubmit = async (e) => {
        e.preventDefault();
        const weights = {}; form.querySelectorAll("input").forEach((i) => { weights[i.name] = i.value || "0"; });
        try { await post("targets/save", { weights }); close(); toast("Target saved"); renderPortfolio($("view-portfolio")); } catch (err) { toast(err.message); }
      };
    });
  }

  // ---------------- goals ----------------
  async function renderGoals(root) {
    const g = await load("goals");
    const goals = g.goals || [];
    const claimed = goals.reduce((a, x) => a + (x.claimed || 0), 0);
    root.innerHTML = `
      ${g.available != null ? sec("Claims on your money", `${eur(g.available)} after tax`, `${tracks([...goals.map((x) => ({ label: x.name, w: (x.claimed || 0) / Math.max(g.available, claimed, 1), right: eur(x.claimed || 0) })),
          { label: "Free", w: Math.max(0, g.available - claimed) / Math.max(g.available, claimed, 1), cls: "free", right: eur(Math.max(0, g.available - claimed)) }])}
        <div class="row dim" style="margin-top:6px"><span>in claim order</span><span>cash ${eur(g.cash)}</span></div>`) : ""}
      ${goals.map((x, i) => goalBlock(x, i, goals.length)).join("") || sec("Goals", "", '<p class="empty">No goals yet. Add one to see what it claims and how its money could move by the sell day.</p>')}
      <p style="margin-top:14px"><button class="btn quiet" id="add-goal">Add a goal</button></p>
      ${sec("Raise cash", "", `<form id="sell-form" class="form">
        <label class="wide">Net € needed<input id="sell-need" type="number" inputmode="decimal" min="1" step="1" required></label>
        <label>Sell on<input id="sell-day" type="date"></label><label>Could wait until<input id="sell-until" type="date"></label>
        <div class="wide"><button class="btn">Plan the sale</button></div></form><div id="sell-result"></div>`)}`;
    $("add-goal").onclick = () => goalForm(null);
    on(root, "[data-edit]", "click", (el) => goalForm(goals[Number(el.dataset.edit)]));
    on(root, "[data-move]", "click", async (el) => {
      const [i, d] = el.dataset.move.split(",").map(Number);
      const names = goals.map((x) => x.name), j = i + d;
      if (j < 0 || j >= names.length) return;
      [names[i], names[j]] = [names[j], names[i]];
      try { await post("goals/order", { names }); renderGoals(root); } catch (e) { toast(e.message); }
    });
    $("sell-day").value = new Date().toISOString().slice(0, 10);
    $("sell-form").onsubmit = sellPlan;
  }

  function goalBlock(x, i, n) {
    const r = x.risk, invested = x.to_sell > 1;
    const when = x.sell_day ? `sell ${day(x.sell_day)}, ${inDays(x.sell_day)}` : "no sell day";
    let body = `${goalTrack({ ...x, p10_euros: (x.risk || {}).p10_euros })}
      <div class="row dim" style="margin-top:4px"><span>${pctU(x.funded)} funded${x.hard ? ", hard" : ""}</span><span>${x.end ? day(x.start) + " – " + day(x.end) : "open-ended"}</span></div>`;
    if (!x.sell_day) body += '<p class="note">No sell day: stays invested.</p>';
    else if (!invested) body += `<p class="note">All from cash, ${eur(x.from_cash)}.</p>`;
    else {
      body += `<div class="kv"><span>Sell</span><span>${eur(x.to_sell)}${x.sale ? ": " + x.sale.sales.map((s) => s.shares + " " + esc(s.symbol)).join(" + ") : ""}</span>
        ${x.sale ? `<span>Tax and fees</span><span>${eur(x.sale.cost)}</span>` : ""}${x.from_cash > 1 ? `<span>From cash</span><span>${eur(x.from_cash)}</span>` : ""}</div>`;
      if (r && r.insufficient) body += `<p class="note">${r.days} days of prices for today's holdings: too few for ${r.sessions}-session windows.</p>`;
      else if (r) body += `${fan(r, x.to_sell)}<p class="note" title="${r.windows.toLocaleString("en-GB")} windows since ${day(r.from)}, ≈${r.independent} independent">p10 = worst tenth of past ${r.sessions}-session windows. Dashed = needed.</p>`;
    }
    if (x.cheaper_later) body += `<div class="callout">Selling on ${day(x.cheaper_later.day)} instead saves ${eur(x.cheaper_later.saving)} tax.</div>`;
    body += `<div class="row" style="margin-top:10px"><span><button class="link" data-move="${i},-1" ${i === 0 ? "disabled" : ""} aria-label="Claim earlier">Up</button>&ensp;<button class="link" data-move="${i},1" ${i === n - 1 ? "disabled" : ""} aria-label="Claim later">Down</button></span>
      <button class="link" data-edit="${i}">Edit</button></div>`;
    return sec(`${esc(x.name)} <span class="dim" style="font-weight:400">${eur(x.amount)}</span>`, when, body);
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
        <div class="wide row">${goal ? '<button type="button" class="btn danger" id="goal-del">Delete</button>' : "<span></span>"}<button class="btn">Save goal</button></div>
      </form>`, (panel, close) => {
      const form = panel.querySelector("#goal-form");
      form.onsubmit = async (e) => {
        e.preventDefault();
        const f = new FormData(form);
        const body = { original: goal ? goal.name : "", name: f.get("name"), amount: Number(f.get("amount")), start: f.get("start") || null, end: f.get("end") || null,
          sell: f.get("sell") || null, slip_months: Number(f.get("slip_months") || 0), shrink: Number(f.get("shrink") || 0) / 100, hard: f.get("hard") === "on" };
        try { await post("goals/save", body); close(); toast("Goal saved"); renderGoals($("view-goals")); } catch (err) { toast(err.message); }
      };
      const del = panel.querySelector("#goal-del");
      if (del) del.onclick = async () => {
        if (del.dataset.sure !== "1") { del.dataset.sure = "1"; del.textContent = "Tap again to delete"; return; }
        try { await post("goals/delete", { name: goal.name }); close(); toast("Goal deleted"); renderGoals($("view-goals")); } catch (err) { toast(err.message); }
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
        ${r.saving > 0.5 ? `<p class="note">Cheapest: −${eur(r.saving, 2)}, mix ${eur(r.shifted)} off for ≈${Math.round(r.rebuild_days / 30)} mo, break-even ${pctU(r.break_even, 2)}</p>` : ""}
        ${best ? `<div class="callout">Selling on ${day(best.day)} saves ${eur(best.saving, 2)}; it loses if holdings fall more than ${pctU(best.break_even, 2)} meanwhile${best.odds ? `, which happened in ${pctU(best.odds.share_worse)} of past windows` : ""}.</div>` : ""}`;
    } catch (e) { if (!(e instanceof Expired)) out.innerHTML = `<p class="issue">${esc(e.message)}</p>`; }
  }

  // boot
  if (!initData) { gate("<p>Open this from the bot's Dashboard button in Telegram.</p>"); return; }
  const startView = tg.initDataUnsafe && tg.initDataUnsafe.start_param;
  show(VIEWS[startView] ? startView : "home");
})();
