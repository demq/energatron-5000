// The interactive what-if page for `energatron whatif-serve` (P13 spec §6). Plain JavaScript, no framework, no build
// step. It collects inputs, posts them as a der_whatif_config document and draws what the API returns (SVG charts,
// one y-axis each, light and dark from the same palette). It does no analysis: every figure comes from the server.
"use strict";

const $ = (id) => document.getElementById(id);
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}
const SVG = "http://www.w3.org/2000/svg";
function s(tag, attrs = {}) { const el = document.createElementNS(SVG, tag); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); return el; }
const nf0 = new Intl.NumberFormat("en-AU", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("en-AU", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const money = (v) => (v < 0 ? "−$" : "$") + nf0.format(Math.abs(Math.round(v)));
const signed = (v) => (v > 0 ? "+" : "") + money(v);
const kwh = (v) => nf0.format(v) + " kWh";
const pct = (v, d = 0) => v === null || v === undefined ? "–" : (v * 100).toFixed(d) + "%";
function compactMoney(v) {
  const a = Math.abs(v);
  const t = a >= 10000 ? nf0.format(Math.round(a / 1000)) + "K" : nf0.format(Math.round(a));
  return (v < 0 ? "−$" : "$") + t;
}
function niceTicks(lo, hi, count = 5) {
  if (lo === hi) { hi = lo + 1; }
  const raw = (hi - lo) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((st) => st >= raw);
  const start = Math.floor(lo / step) * step, end = Math.ceil(hi / step) * step;
  const out = [];
  for (let v = start; v <= end + step / 2; v += step) out.push(Math.round(v * 1e6) / 1e6);
  return out;
}

// ---------------------------------------------------------------------------------------------------------------
// Tooltip
const tip = $("tooltip");
function showTip(container, x, y, title, rows) {
  tip.replaceChildren(h("div", { class: "t" }, title),
    ...rows.map((r) => h("div", { class: "row" }, h("span", {}, r.cls ? h("i", { class: "key box " + r.cls }) : null, r.name), h("b", {}, r.value))));
  tip.style.display = "block";
  const box = container.getBoundingClientRect();
  const tw = tip.offsetWidth, th = tip.offsetHeight;
  let left = box.left + window.scrollX + x + 14;
  if (left + tw > window.scrollX + document.documentElement.clientWidth - 8) left = box.left + window.scrollX + x - tw - 14;
  tip.style.left = left + "px";
  tip.style.top = Math.max(window.scrollY + 4, box.top + window.scrollY + y - th / 2) + "px";
}
function hideTip() { tip.style.display = "none"; }

// ---------------------------------------------------------------------------------------------------------------
// Charts (SVG, drawn from data; one y-axis each)
function frame(container, height, yLo, yHi, yFmt, padLeft = 52, padRight = 14) {
  const width = Math.max(260, container.clientWidth);
  const m = { l: padLeft, r: padRight, t: 12, b: 26 };
  const ticks = niceTicks(Math.min(0, yLo), Math.max(0, yHi));
  const y0 = ticks[0], y1 = ticks[ticks.length - 1];
  const svg = s("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img" });
  const Y = (v) => m.t + (1 - (v - y0) / (y1 - y0 || 1)) * (height - m.t - m.b);
  for (const t of ticks) {
    svg.append(s("line", { x1: m.l, x2: width - m.r, y1: Y(t), y2: Y(t), class: t === 0 ? "baseline" : "gridline" }));
    const label = s("text", { x: m.l - 6, y: Y(t) + 4, "text-anchor": "end" }); label.textContent = yFmt(t); svg.append(label);
  }
  return { svg, width, height, m, Y, plotW: width - m.l - m.r };
}

function lineChart(container, { x, series, yFmt, height = 240, xLabel, xTick, markers = [], band = null, tipTitle, tipRows, padLeft, padRight, numericX = false, refLine = null }) {
  container.replaceChildren();
  const all = series.flatMap((sr) => sr.values).concat(refLine ? [refLine.value] : []).filter((v) => v !== null && Number.isFinite(v));
  const f = frame(container, height, Math.min(...all), Math.max(...all), yFmt, padLeft, padRight);
  if (refLine) {
    f.svg.append(s("line", { x1: f.m.l, x2: f.width - f.m.r, y1: f.Y(refLine.value), y2: f.Y(refLine.value), class: "marker", "stroke-dasharray": "4 3" }));
    const rt = s("text", { x: f.m.l + 4, y: f.Y(refLine.value) - 5, class: "marker-text" }); rt.textContent = refLine.label; f.svg.append(rt);
  }
  const n = x.length;
  const lo = x[0], span = (x[n - 1] - x[0]) || 1;
  const X = numericX ? (i) => f.m.l + ((x[i] - lo) / span) * f.plotW : (i) => f.m.l + (n === 1 ? f.plotW / 2 : (i / (n - 1)) * f.plotW);
  const nearest = (px) => {
    if (!numericX) return Math.max(0, Math.min(n - 1, Math.round(((px - f.m.l) / f.plotW) * (n - 1))));
    let best = 0; for (let i = 1; i < n; i++) if (Math.abs(X(i) - px) < Math.abs(X(best) - px)) best = i; return best;
  };
  if (band) {
    f.svg.append(s("rect", { x: X(band.from), y: f.m.t, width: Math.max(0, X(band.to) - X(band.from)), height: f.height - f.m.t - f.m.b, class: "band" }));
    const t = s("text", { x: X(band.from) + 4, y: f.m.t + 11 }); t.textContent = band.label; f.svg.append(t);
  }
  let lastX = -Infinity;
  for (let i = 0; i < n; i++) {
    if (!xTick(i)) continue;
    const label = xLabel(i);
    if (X(i) - lastX < label.length * 6.5 + 8) continue; // would collide with the previous label
    lastX = X(i);
    const t = s("text", { x: X(i), y: f.height - 8, "text-anchor": "middle" }); t.textContent = label; f.svg.append(t);
  }
  for (const mk of markers) {
    f.svg.append(s("line", { x1: X(mk.i), x2: X(mk.i), y1: f.m.t, y2: f.height - f.m.b, class: "marker" }));
    const t = s("text", { x: X(mk.i) + 5, y: f.m.t + 11, class: "marker-text" }); t.textContent = mk.label; f.svg.append(t);
  }
  series.forEach((sr) => {
    let d = "";
    sr.values.forEach((v, i) => { if (v === null) return; d += (d ? "L" : "M") + X(i).toFixed(1) + "," + f.Y(v).toFixed(1); });
    f.svg.append(s("path", { d, class: "line " + sr.cls }));
    if (sr.dots) sr.values.forEach((v, i) => f.svg.append(s("circle", { cx: X(i), cy: f.Y(v), r: sr.current === i ? 6 : 4, class: "dot " + sr.cls })));
    const last = sr.values.length - 1;
    if (!sr.dots && last >= 0) f.svg.append(s("circle", { cx: X(last), cy: f.Y(sr.values[last]), r: 4, class: "dot " + sr.cls }));
  });
  // Direct labels at the line ends, nudged apart so they don't overlap (≤4 series; the legend names them too).
  const ends = series.filter((sr) => sr.endLabel && sr.values.length).map((sr) => ({ text: sr.endLabel, y: f.Y(sr.values[sr.values.length - 1]) }));
  if (ends.length && ends.length <= 4) {
    ends.sort((a, b) => a.y - b.y);
    for (let k = 1; k < ends.length; k++) ends[k].y = Math.max(ends[k].y, ends[k - 1].y + 13);
    for (const e of ends) { const t = s("text", { x: X(n - 1) + 8, y: e.y + 4, class: "end-label" }); t.textContent = e.text; f.svg.append(t); }
  }
  const cross = s("line", { y1: f.m.t, y2: f.height - f.m.b, class: "crosshair", visibility: "hidden" });
  const hot = series.map((sr) => s("circle", { r: 5, class: "dot " + sr.cls, visibility: "hidden" }));
  f.svg.append(cross, ...hot);
  const hit = s("rect", { x: f.m.l, y: 0, width: f.plotW, height: f.height, fill: "transparent", tabindex: 0 });
  const at = (i) => {
    cross.setAttribute("x1", X(i)); cross.setAttribute("x2", X(i)); cross.setAttribute("visibility", "visible");
    series.forEach((sr, k) => { const v = sr.values[i]; if (v === null) return; hot[k].setAttribute("cx", X(i)); hot[k].setAttribute("cy", f.Y(v)); hot[k].setAttribute("visibility", "visible"); });
    const ys = series.map((sr) => sr.values[i]).filter((v) => v !== null);
    showTip(container, X(i), f.Y(Math.max(...ys)), tipTitle(i), tipRows(i));
  };
  hit.addEventListener("pointermove", (ev) => {
    const r = f.svg.getBoundingClientRect();
    const px = (ev.clientX - r.left) * (f.width / r.width);
    at(nearest(px));
  });
  let focusI = 0;
  hit.addEventListener("focus", () => at(focusI));
  hit.addEventListener("keydown", (ev) => { if (ev.key === "ArrowRight") focusI = Math.min(n - 1, focusI + 1); else if (ev.key === "ArrowLeft") focusI = Math.max(0, focusI - 1); else return; at(focusI); ev.preventDefault(); });
  const off = () => { cross.setAttribute("visibility", "hidden"); hot.forEach((c) => c.setAttribute("visibility", "hidden")); hideTip(); };
  hit.addEventListener("pointerleave", off); hit.addEventListener("blur", off);
  f.svg.append(hit);
  container.append(f.svg);
}

function barPath(x, w, yBase, yTop) {
  const r = Math.min(4, w / 2, Math.abs(yBase - yTop));
  if (yTop <= yBase) return `M${x},${yBase}V${yTop + r}Q${x},${yTop} ${x + r},${yTop}H${x + w - r}Q${x + w},${yTop} ${x + w},${yTop + r}V${yBase}Z`;
  return `M${x},${yBase}V${yTop - r}Q${x},${yTop} ${x + r},${yTop}H${x + w - r}Q${x + w},${yTop} ${x + w},${yTop - r}V${yBase}Z`;
}

function columnChart(container, { categories, series, yFmt, height = 220, tipTitle, tipRows, tipLabels = null, xTitle = null, refLine = null }) {
  container.replaceChildren();
  const all = series.flatMap((sr) => sr.values).concat(refLine ? [refLine.value] : []);
  const f = frame(container, height, Math.min(...all), Math.max(...all), yFmt);
  if (refLine) {
    f.svg.append(s("line", { x1: f.m.l, x2: f.width - f.m.r, y1: f.Y(refLine.value), y2: f.Y(refLine.value), class: "marker" }));
    const rt = s("text", { x: f.width - f.m.r, y: f.Y(refLine.value) - 5, "text-anchor": "end", class: "marker-text" }); rt.textContent = refLine.label; f.svg.append(rt);
  }
  const n = categories.length, band = f.plotW / n;
  const gap = 2, bw = Math.min(24, (band * 0.7 - gap * (series.length - 1)) / series.length);
  const groupW = bw * series.length + gap * (series.length - 1);
  categories.forEach((c, i) => {
    const x0 = f.m.l + i * band + (band - groupW) / 2;
    series.forEach((sr, k) => {
      const v = sr.values[i];
      f.svg.append(s("path", { d: barPath(x0 + k * (bw + gap), bw, f.Y(0), f.Y(v)), class: sr.cls }));
      if (tipLabels && tipLabels[i]) { const lt = s("text", { x: x0 + k * (bw + gap) + bw / 2, y: f.Y(v) - 5, "text-anchor": "middle", class: "tip-label" }); lt.textContent = tipLabels[i]; f.svg.append(lt); }
    });
    const every = Math.ceil((c.length * 6.5 + 6) / band);
    if (i % every === 0) { const t = s("text", { x: f.m.l + i * band + band / 2, y: f.height - 8, "text-anchor": "middle" }); t.textContent = c; f.svg.append(t); }
    const hit = s("rect", { x: f.m.l + i * band, y: 0, width: band, height: f.height, fill: "transparent", tabindex: 0 });
    const show = () => { const top = Math.min(...series.map((sr) => f.Y(sr.values[i]))); showTip(container, f.m.l + i * band + band / 2, top, tipTitle(i), tipRows(i)); };
    hit.addEventListener("pointermove", show); hit.addEventListener("focus", show);
    hit.addEventListener("pointerleave", hideTip); hit.addEventListener("blur", hideTip);
    f.svg.append(hit);
  });
  if (xTitle) { f.svg.setAttribute("height", f.height + 16); f.svg.setAttribute("viewBox", `0 0 ${f.width} ${f.height + 16}`);
    const xt = s("text", { x: f.m.l + f.plotW / 2, y: f.height + 10, "text-anchor": "middle" }); xt.textContent = xTitle; f.svg.append(xt); }
  container.append(f.svg);
}

function stackedColumnChart(container, { categories, series, yFmt, height = 240, tipTitle, tipRows }) {
  container.replaceChildren();
  const totals = categories.map((_, i) => series.reduce((a, sr) => a + Math.max(0, sr.values[i]), 0));
  const f = frame(container, height, 0, Math.max(...totals), yFmt);
  const n = categories.length, band = f.plotW / n;
  const bw = Math.min(24, band * 0.62), gap = 2;
  const every = Math.ceil((4 * 6.5 + 6) / band);
  categories.forEach((c, i) => {
    const x = f.m.l + i * band + (band - bw) / 2;
    let acc = 0;
    const live = series.map((sr, k) => [sr, k]).filter(([sr]) => sr.values[i] > 0);
    live.forEach(([sr], j) => {
      const v = sr.values[i];
      const yBase = f.Y(acc) - (j > 0 ? gap / 2 : 0), yTop = f.Y(acc + v) + (j < live.length - 1 ? gap / 2 : 0);
      acc += v;
      if (yBase - yTop <= 0.5) return;
      if (j === live.length - 1) f.svg.append(s("path", { d: barPath(x, bw, yBase, yTop), class: sr.cls }));
      else f.svg.append(s("rect", { x, y: yTop, width: bw, height: yBase - yTop, class: sr.cls }));
    });
    if (i % every === 0) { const t = s("text", { x: f.m.l + i * band + band / 2, y: f.height - 8, "text-anchor": "middle" }); t.textContent = c; f.svg.append(t); }
    const hit = s("rect", { x: f.m.l + i * band, y: 0, width: band, height: f.height, fill: "transparent", tabindex: 0 });
    const show = () => showTip(container, f.m.l + i * band + band / 2, f.Y(totals[i]), tipTitle(i), tipRows(i));
    hit.addEventListener("pointermove", show); hit.addEventListener("focus", show);
    hit.addEventListener("pointerleave", hideTip); hit.addEventListener("blur", hideTip);
    f.svg.append(hit);
  });
  container.append(f.svg);
}

// ---------------------------------------------------------------------------------------------------------------
// Inputs. The form's values (STATE) become a der_whatif_config document for the API; the page does no analysis.
const GROUPS = [
  { title: "System", open: true, fields: [
    { k: "pv_kwp", label: "Solar panels", unit: "kW", step: 0.1, min: 0, max: 20, slider: true },
    { k: "battery_kwh", label: "Battery, usable", unit: "kWh", step: 0.5, min: 0, max: 60, slider: true },
    { k: "inverter_kw", label: "Inverter (AC rating)", unit: "kW", step: 0.5, min: 1, max: 15, slider: true,
      hint: "Panels may be up to 133% of this." },
  ]},
  { title: "Costs (incl. GST)", open: true, fields: [
    { k: "solar_cost", label: "Panels, racking, install", unit: "$", step: 100, min: 0 },
    { k: "battery_cost", label: "Battery", unit: "$", step: 100, min: 0 },
    { k: "inverter_cost", label: "Inverter", unit: "$", step: 100, min: 0 },
    { k: "other_cost", label: "Other (or the whole quote)", unit: "$", step: 100, min: 0 },
    { k: "installer_discount", label: "Installer discount", unit: "$", step: 100, min: 0, hint: "A promotion or negotiated discount off the quote (not the government rebates)." },
    { k: "price_basis", label: "Rebates already taken off these prices?", type: "select", wide: true,
      options: [["gross", "No, before rebates: subtract them"], ["net", "Yes, rebates already off"]],
      hint: "Most quotes show the STC discount already applied. Either way the rebate is worked out for the install date and shown on Results." },
    { k: "install_date", label: "Install date", type: "date", hint: "Decides the STC rate." },
  ], footer: "total" },
  { title: "Plan & feed-in", open: true, fields: [
    { k: "tariff", label: "Electricity plan", type: "tariff" },
    { k: "feed_in_window", label: "Paid feed-in hours", type: "text", hint: "HH:MM-HH:MM; leave empty for one flat rate." },
    { k: "feed_in_cents", label: "Feed-in in those hours", unit: "c/kWh", step: 0.5, min: 0 },
    { k: "feed_in_other_cents", label: "Feed-in at other times", unit: "c/kWh", step: 0.5, min: 0 },
  ]},
  { title: "Warranty & finance", open: true, fields: [
    { k: "warranty_years", label: "Warranty", unit: "years", step: 1, min: 1, max: 30 },
    { k: "horizon_years", label: "Look ahead", unit: "years", step: 1, min: 1, max: 40 },
    { k: "inflation_pct", label: "Electricity price rise", unit: "%/yr", step: 0.5 },
    { k: "discount_pct", label: "Discount rate", unit: "%/yr", step: 0.5, hint: "What your money earns elsewhere, for NPV." },
    { k: "pv_degradation_pct", label: "Panel ageing", unit: "%/yr", step: 0.1, min: 0 },
    { k: "battery_fade_pct", label: "Battery saving fade", unit: "%/yr", step: 0.5, min: 0 },
    { k: "battery_life_years", label: "Battery life", unit: "years", step: 1, min: 0, hint: "Battery savings stop after this." },
    { k: "inverter_replacement", label: "Replace the inverter once", type: "check" },
    { k: "inverter_replacement_year", label: "…in year", unit: "", step: 1, min: 1 },
    { k: "inverter_replacement_cost", label: "…costing", unit: "$", step: 100, min: 0 },
  ]},
  { title: "Battery behaviour", open: false, fields: [
    { k: "grid_charge", label: "Charge from the grid in the plan's cheap/free window", type: "check" },
    { k: "hold", label: "Don't discharge during that window", type: "check" },
    { k: "solar_charge_kw", label: "Solar charging limit", unit: "kW", step: 0.1, min: 0 },
    { k: "grid_charge_kw", label: "Grid charging limit", unit: "kW", step: 0.1, min: 0 },
    { k: "discharge_kw", label: "Discharge limit", unit: "kW", step: 0.1, min: 0 },
    { k: "export_limit_kw", label: "Export limit", unit: "kW", step: 0.5, min: 0, hint: "Your network's limit for exports." },
    { k: "round_trip_pct", label: "Round-trip efficiency", unit: "%", step: 1, min: 1, max: 100 },
    { k: "reserve_pct", label: "Backup reserve kept", unit: "%", step: 5, min: 0, max: 95 },
  ]},
  { title: "Rebates", open: false, fields: [
    { k: "stc_price", label: "STC price", unit: "$", step: 0.5, min: 0 },
    { k: "zone", label: "STC zone", type: "select", options: [["1", "1"], ["2", "2"], ["3", "3"], ["4", "4"]] },
    { k: "battery_factor", label: "Battery STCs per kWh", unit: "", step: 0.1, min: 0, hint: "Leave empty to use the dated table.", optional: true },
  ]},
];
const STORE = "energatron-whatif-inputs-v1";
let HOUSE = null, DEFAULTS = null, STATE = {}, LAST = null, SEASON = "all", PV_BLOCK = null;
const inputsEl = {};

// The starting values: whatif.yaml's candidate when there is one (the API returns it as `base`), else neutral ones.
function defaultsFrom(house) {
  const base = house.base;
  const c = base ? base.candidates[0] : null;
  const fin = base ? base.finance : {};
  const pct100 = (v, d) => (v === undefined || v === null ? d : Math.round(v * 1000) / 10);
  const found = {
    pv_kwp: c ? c.pv_kwp : 6.6, battery_kwh: c ? c.battery_kwh : 10, inverter_kw: c ? c.inverter_kw : 5,
    solar_cost: 0, battery_cost: 0, inverter_cost: 0, other_cost: c ? Number(c.price) : 0, installer_discount: 0,
    price_basis: c ? c.price_basis : "net", install_date: c ? c.install_date : new Date().toISOString().slice(0, 10),
    tariff: house.tariff, feed_in_window: "", feed_in_cents: 0, feed_in_other_cents: 0,
    warranty_years: 10, horizon_years: fin.horizon_years ?? 25,
    inflation_pct: pct100(fin.energy_inflation, 3), discount_pct: pct100(fin.discount_rate, 6),
    pv_degradation_pct: pct100(fin.pv_degradation, 0.5), battery_fade_pct: pct100(fin.battery_fade, 2),
    battery_life_years: fin.battery_life_years ?? 12,
    inverter_replacement: !!(fin.inverter_replacement), inverter_replacement_year: fin.inverter_replacement ? fin.inverter_replacement.year : 13,
    inverter_replacement_cost: fin.inverter_replacement ? fin.inverter_replacement.cost : 0,
    grid_charge: base ? base.policy.grid_charge !== "none" : true, hold: base ? base.policy.hold !== "none" : true,
    solar_charge_kw: c && c.solar_charge_kw !== null ? c.solar_charge_kw : (c ? c.inverter_kw : 5),
    grid_charge_kw: c && c.grid_charge_kw !== null ? c.grid_charge_kw : (c ? c.inverter_kw : 5),
    discharge_kw: c && c.discharge_kw !== null ? c.discharge_kw : (c ? c.inverter_kw : 5),
    export_limit_kw: c && c.export_limit_kw !== null ? c.export_limit_kw : (c ? c.inverter_kw : 5),
    round_trip_pct: c ? Math.round(c.round_trip_efficiency * 100) : 90,
    reserve_pct: base ? Math.round(base.policy.reserve_pct * 100) : 0,
    stc_price: base ? Number(base.rebates.stc_price) : 0, zone: base ? String(base.rebates.zone) : "3",
    battery_factor: base && base.rebates.battery_factor !== null ? Number(base.rebates.battery_factor) : "",
  };
  if (base && base.feed_in.rate !== null && base.feed_in.rate !== undefined) {
    found.feed_in_cents = Number(base.feed_in.rate) * 100;
  } else if (base) {
    const rates = base.feed_in.rates;
    const paid = rates.find((r) => Number(r.unit_price) > 0) || rates[0];
    const other = rates.find((r) => r !== paid);
    found.feed_in_window = paid.windows[0];
    found.feed_in_cents = Math.round(Number(paid.unit_price) * 1000) / 10;
    found.feed_in_other_cents = other ? Math.round(Number(other.unit_price) * 1000) / 10 : 0;
  }
  PV_BLOCK = base ? base.pv : null;
  return found;
}

function quotedTotal() {
  return ["solar_cost", "battery_cost", "inverter_cost", "other_cost"].reduce((a, k) => a + (Number(STATE[k]) || 0), 0) - (Number(STATE.installer_discount) || 0);
}

function config() {
  const S = STATE, num = (k) => Number(S[k]);
  const text = String(S.feed_in_window || "").trim();
  let feed_in;
  if (!text) feed_in = { rate: num("feed_in_cents") / 100 };
  else {
    const [start, end] = text.split("-");
    feed_in = { clock: "LOCAL", rates: [
      { label: "window", windows: [text], unit_price: num("feed_in_cents") / 100 },
      { label: "other", windows: [`${end}-${start}`], unit_price: num("feed_in_other_cents") / 100 },
    ] };
  }
  const document = {
    kind: "der_whatif_config", schema_version: 1, tariff: S.tariff, feed_in,
    policy: { grid_charge: S.grid_charge ? "tariff" : "none", hold: S.hold ? "tariff" : "none", reserve_pct: num("reserve_pct") / 100 },
    rebates: { stc_price: num("stc_price"), zone: Number(S.zone), battery_factor: S.battery_factor === "" || S.battery_factor === null || S.battery_factor === undefined ? null : num("battery_factor") },
    finance: {
      horizon_years: num("horizon_years"), discount_rate: num("discount_pct") / 100, energy_inflation: num("inflation_pct") / 100,
      pv_degradation: num("pv_degradation_pct") / 100, battery_fade: num("battery_fade_pct") / 100,
      battery_life_years: num("battery_life_years"),
      inverter_replacement: S.inverter_replacement ? { year: num("inverter_replacement_year"), cost: num("inverter_replacement_cost") } : null,
    },
    candidates: [{
      id: "page", pv_kwp: num("pv_kwp"), battery_kwh: num("battery_kwh"), inverter_kw: num("inverter_kw"),
      solar_charge_kw: num("solar_charge_kw"), grid_charge_kw: num("grid_charge_kw"), discharge_kw: num("discharge_kw"),
      export_limit_kw: num("export_limit_kw"), round_trip_efficiency: num("round_trip_pct") / 100,
      price: quotedTotal(), price_basis: S.price_basis, install_date: S.install_date,
    }],
  };
  if (PV_BLOCK) document.pv = PV_BLOCK;
  return document;
}

function buildForm() {
  const aside = $("inputs");
  aside.replaceChildren();
  for (const g of GROUPS) {
    const det = h("details", { class: "group", open: g.open });
    det.append(h("summary", {}, g.title));
    for (const f of g.fields) det.append(field(f));
    if (g.footer === "total") det.append(h("div", { class: "total" }, h("span", { id: "total-label" }, "Total"), h("span", { id: "total-value" })));
    aside.append(det);
  }
  aside.append(h("div", { class: "buttons" },
    h("button", { type: "button", onclick: resetInputs }, "Reset to defaults"),
    h("button", { type: "button", onclick: copyYaml, title: "A candidate entry for config/der_whatif.local/whatif.yaml" }, "Copy as whatif.yaml candidate")));
}

function field(f) {
  const id = "in-" + f.k;
  if (f.type === "check") {
    const input = h("input", { type: "checkbox", id });
    input.addEventListener("change", () => setValue(f.k, input.checked));
    inputsEl[f.k] = { f, input };
    return h("div", { class: "field check" }, input, h("label", { for: id }, f.label));
  }
  if (f.type === "tariff") {
    const sel = h("select", { id, class: "plain" });
    const pinned = new Set([DEFAULTS.tariff]);
    const og1 = h("optgroup", { label: "From whatif.yaml" }), og2 = h("optgroup", { label: "All priced plans" });
    for (const t of HOUSE.tariffs) (pinned.has(t.id) ? og1 : og2).append(h("option", { value: t.id }, `${t.brand} · ${t.name}`));
    if (og1.children.length) sel.append(og1);
    sel.append(og2);
    sel.addEventListener("change", () => setValue(f.k, sel.value));
    inputsEl[f.k] = { f, input: sel };
    return h("div", { class: "field wide" }, h("label", { for: id }, f.label), sel);
  }
  let input;
  if (f.type === "select") {
    input = h("select", { id }, ...f.options.map(([v, l]) => h("option", { value: v }, l)));
    input.addEventListener("change", () => setValue(f.k, input.value));
  } else if (f.type === "date" || f.type === "text") {
    input = h("input", { id, type: f.type, spellcheck: "false" });
    input.addEventListener("input", () => setValue(f.k, input.value));
  } else {
    input = h("input", { id, type: "number", step: f.step ?? "any", min: f.min, max: f.max, inputmode: "decimal" });
    input.addEventListener("input", () => setValue(f.k, input.value === "" ? (f.optional ? "" : input.value) : Number(input.value)));
  }
  const wrap = h("div", { class: "unit-input" }, input, f.unit ? h("span", { class: "u" }, f.unit) : null);
  const row = h("div", { class: "field" + (f.type === "text" || f.wide ? " wide" : "") }, h("label", { for: id }, f.label), wrap);
  let slider = null;
  if (f.slider) {
    slider = h("input", { type: "range", min: f.min, max: f.max, step: f.step, "aria-label": f.label });
    slider.addEventListener("input", () => setValue(f.k, Number(slider.value)));
    row.append(slider);
  }
  if (f.hint) row.append(h("div", { class: "hint" }, f.hint));
  inputsEl[f.k] = { f, input, slider };
  return row;
}

function paint() {
  for (const [k, { input, slider }] of Object.entries(inputsEl)) {
    const v = STATE[k];
    if (input.type === "checkbox") input.checked = !!v;
    else if (document.activeElement !== input) input.value = v ?? "";
    if (slider) slider.value = v;
  }
  ["inverter_replacement_year", "inverter_replacement_cost"].forEach((k) => { inputsEl[k].input.disabled = !STATE.inverter_replacement; });
  $("total-value").textContent = money(quotedTotal());
  $("total-label").textContent = STATE.price_basis === "net" ? "Quote total (rebates already off)" : "Total before rebates";
}

function setValue(k, v) {
  STATE[k] = v;
  if (k === "inverter_kw" && Number(v) > 0 && Number(STATE.discharge_kw) > Number(v)) STATE.discharge_kw = Number(v);
  localStorage.setItem(STORE, JSON.stringify(STATE));
  paint();
  if (k === "tariff") loadHouse();
  drawDay();
  schedule();
}
function resetInputs() { STATE = { ...DEFAULTS }; localStorage.removeItem(STORE); paint(); loadHouse(); schedule(); }

function copyYaml() {
  const id = `page-${String(STATE.pv_kwp).replace(".", "-")}kw-${String(STATE.battery_kwh).replace(".", "-")}kwh`;
  const yaml = [
    `  - id: ${id}`,
    `    pv_kwp: ${STATE.pv_kwp}`, `    battery_kwh: ${STATE.battery_kwh}`, `    inverter_kw: ${STATE.inverter_kw}`,
    `    solar_charge_kw: ${STATE.solar_charge_kw}`, `    grid_charge_kw: ${STATE.grid_charge_kw}`,
    `    discharge_kw: ${STATE.discharge_kw}`, `    export_limit_kw: ${STATE.export_limit_kw}`,
    `    round_trip_efficiency: ${Number(STATE.round_trip_pct) / 100}`,
    `    price: ${quotedTotal()}`, `    price_basis: ${STATE.price_basis}`, `    install_date: "${STATE.install_date}"`,
  ].join("\n") + "\n";
  navigator.clipboard.writeText(yaml).then(() => flash("Copied a candidate for whatif.yaml."), () => flash("Couldn't reach the clipboard."));
}
function flash(text) { const b = $("busy"); b.textContent = text; setTimeout(() => { if (b.textContent === text) b.textContent = ""; }, 2500); }

// ---------------------------------------------------------------------------------------------------------------
// Talking to the server: every answer is the CLI's envelope ({ok, data, error}).
async function api(path, body) {
  const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const res = await fetch("/api/v1/whatif/" + path, options);
  if (res.status === 401) throw { message: "This page's session has ended: open the address energatron whatif-serve printed." };
  const envelope = await res.json();
  if (!envelope.ok) throw envelope.error || { message: "invalid input" };
  return envelope.data;
}
const toNumber = (v) => (v === null || v === undefined ? v : Number(v));
function numbers(obj, keys) { if (obj) for (const k of keys) if (k in obj) obj[k] = toNumber(obj[k]); return obj; }

let timer = null, seq = 0;
function schedule() { clearTimeout(timer); timer = setTimeout(calc, 180); }
async function calc() {
  const mine = ++seq;
  $("busy").textContent = "Calculating…";
  document.querySelectorAll(".chart, #results").forEach((el) => el.classList.add("stale"));
  const started = performance.now();
  try {
    const data = await api("trial", { config: config(), warranty_years: Number(STATE.warranty_years) });
    if (mine !== seq) return;
    const r = data.result;
    if (r.status !== "priced") { showError({ message: r.reason === "no_pv" ? "No PVGIS response is landed: run energatron fetch-pv, then restart whatif-serve." : `Not priced (${r.reason}).` }); return; }
    numbers(r.annual, ["baseline", "solar_only", "full", "saving_solar", "saving_battery", "saving_total"]);
    numbers(r.rebates, ["stc_price", "value", "gross", "net"]);
    r.monthly.forEach((m) => numbers(m, ["baseline", "full"]));
    LAST = { ...r, years: data.years, warranty: data.warranty, energy: data.energy, checks: data.checks, window: [data.window_start, data.window_end] };
    hideBanner();
    render(LAST);
    CHARGE_DIRTY = true;
    if (TAB === "charge") loadChargeTab();
    $("busy").textContent = `Calculated in ${Math.round(performance.now() - started)} ms`;
  } catch (e) {
    if (mine === seq) showError(e);
  } finally {
    if (mine === seq) document.querySelectorAll(".stale").forEach((el) => el.classList.remove("stale"));
  }
}

// An error names a field of the config document; this maps it back to the form.
const CONFIG_FIELDS = {
  pv_kwp: "pv_kwp", battery_kwh: "battery_kwh", inverter_kw: "inverter_kw", price: "other_cost", price_basis: "price_basis",
  install_date: "install_date", tariff: "tariff", feed_in: "feed_in_window", rates: "feed_in_window", rate: "feed_in_cents",
  windows: "feed_in_window", unit_price: "feed_in_cents", reserve_pct: "reserve_pct", stc_price: "stc_price", zone: "zone",
  battery_factor: "battery_factor", horizon_years: "horizon_years", discount_rate: "discount_pct", energy_inflation: "inflation_pct",
  pv_degradation: "pv_degradation_pct", battery_fade: "battery_fade_pct", battery_life_years: "battery_life_years",
  year: "inverter_replacement_year", cost: "inverter_replacement_cost", solar_charge_kw: "solar_charge_kw",
  grid_charge_kw: "grid_charge_kw", discharge_kw: "discharge_kw", export_limit_kw: "export_limit_kw",
  round_trip_efficiency: "round_trip_pct", warranty_years: "warranty_years", sizes: "max-sizes",
};
const FIELD_NAMES = Object.fromEntries(GROUPS.flatMap((g) => g.fields.map((f) => [f.k, f.label])));
function fieldOf(error) {
  const d = (error && error.details) || {};
  let name = d.field || d.parameter || null;
  if (!name && Array.isArray(d.errors) && d.errors.length) {
    const parts = String(d.errors[0].loc).split(".").filter((p) => !/^\d+$/.test(p));
    name = parts.reverse().find((p) => p in CONFIG_FIELDS) || parts[0];
  }
  const key = CONFIG_FIELDS[name] || name;
  return key ? (FIELD_NAMES[key] || key) : null;
}
function showError(error) {
  const b = $("banner");
  b.className = "banner error";
  const name = fieldOf(error);
  const message = (error && error.message) || "invalid input";
  b.replaceChildren(h("b", {}, "Can't calculate: "), message.replace(/^The der_whatif_config document is invalid: .*$/, "a value is out of range"), name ? ` (${name})` : "");
  $("busy").textContent = "";
}
function hideBanner() {
  const b = $("banner");
  if (HOUSE && !HOUSE.pv) {
    b.className = "banner note";
    b.replaceChildren(h("b", {}, "Solar data: "), "no PVGIS response is landed, so systems with panels can't be priced. Run ", h("code", {}, "energatron fetch-pv"), ", then restart this page's server.");
  } else if (HOUSE && !HOUSE.base) {
    b.className = "banner note";
    b.replaceChildren(h("b", {}, "Starting values: "), "there's no ", h("code", {}, "config/der_whatif.local/whatif.yaml"), " yet, so the costs, the feed-in and the STC price start at zero. Enter your quote's figures.");
  } else { b.className = "banner"; b.replaceChildren(); }
}

// ---------------------------------------------------------------------------------------------------------------
// Rendering
function tile(label, value, more, status) {
  return h("div", { class: "tile" }, h("div", { class: "label" }, label), h("div", { class: "value" }, value),
    more ? h("div", { class: "more" }, more) : null, status || null);
}
function statusTag(ok, okText, badText) {
  return h("div", { class: "status " + (ok ? "good" : "bad") }, h("span", { class: "icon", "aria-hidden": "true" }, ok ? "✓" : "✕"), ok ? okText : badText);
}

function render(r) {
  const a = r.annual, fin = r.finance, w = r.warranty, reb = r.rebates;
  const horizon = r.years.length - 1, payback = fin.payback_years;
  $("results").replaceChildren(
    tile("Saving in year 1", h("span", {}, money(a.saving_total), h("small", {}, " /yr")),
      `Bill ${money(a.baseline)} → ${money(a.full)} a year. Solar ${money(a.saving_solar)}, battery ${money(a.saving_battery)}.`),
    tile("Cost after rebates", money(reb.net),
      reb.price_basis === "gross" ? `${money(reb.gross)} less ${money(reb.value)} of STCs (${reb.solar_stcs} solar + ${reb.battery_stcs} battery).`
        : `As quoted; the STCs (${money(reb.value)}) are already off.`),
    tile("Years to repay", payback === null ? h("span", {}, "Not within ", h("small", {}, `${horizon} yrs`)) : h("span", {}, nf1.format(payback), h("small", {}, " years")),
      fin.discounted_payback_years === null ? `Never at a ${nf1.format(fin.discount_rate * 100)}% discount rate.`
        : `${nf1.format(fin.discounted_payback_years)} years counting a ${nf1.format(fin.discount_rate * 100)}% discount rate.`),
    tile(`By warranty end (${w.years} years)`, signed(w.position),
      `Savings ${money(w.savings)}: ${w.recovered_share === null ? "–" : pct(w.recovered_share)} of the cost.`,
      statusTag(w.pays_back, "Pays back within the warranty", "Doesn't pay back within the warranty")),
    tile(`Over ${horizon} years`, signed(fin.npv),
      `Net present value at ${nf1.format(fin.discount_rate * 100)}%. Return (IRR): ${fin.irr === null ? "–" : nf1.format(fin.irr * 100) + "%"} a year.`),
    tile("Battery use", r.system.battery_kwh > 0 ? h("span", {}, nf0.format(r.battery.cycles), h("small", {}, " cycles/yr")) : "–",
      r.system.battery_kwh > 0
        ? `≈${nf0.format(w.cycles)} cycles by warranty end. Full at the start of its hold on ${pct(r.battery.full_at_peak_share)} of days.`
        : "No battery."),
  );
  drawCash(r); drawMonths(r); drawEnergy(r); drawCost(r); drawMethod(r); drawHouseTiles();
}

function drawCash(r) {
  const yrs = r.years, w = r.warranty.years;
  $("cash-legend").replaceChildren(h("span", {}, h("i", { class: "key k1" }), "Cumulative"), h("span", {}, h("i", { class: "key k2" }), `Discounted at ${nf1.format(r.finance.discount_rate * 100)}%`));
  lineChart($("cash-chart"), {
    x: yrs.map((y) => y.year),
    series: [{ cls: "s1", values: yrs.map((y) => y.cumulative) }, { cls: "s2", values: yrs.map((y) => y.discounted) }],
    yFmt: compactMoney, height: 260,
    xLabel: (i) => "Yr " + i, xTick: (i) => i % 5 === 0 || i === yrs.length - 1,
    markers: [{ i: w, label: `Warranty ends (${w} yrs)` }],
    tipTitle: (i) => `Year ${i}`,
    tipRows: (i) => [
      { name: "Cumulative", cls: "k1", value: signed(yrs[i].cumulative) },
      { name: "Discounted", cls: "k2", value: signed(yrs[i].discounted) },
      { name: i === 0 ? "Cost" : "That year", value: signed(yrs[i].flow) },
    ],
  });
  $("year-table").replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Year"), h("th", { class: "n" }, "Saving (or cost)"), h("th", { class: "n" }, "Cumulative"), h("th", { class: "n" }, "Discounted cumulative"))),
    h("tbody", {}, ...yrs.map((y) => h("tr", {}, h("td", {}, y.year === w ? `${y.year} (warranty ends)` : y.year), h("td", { class: "n" }, signed(y.flow)), h("td", { class: "n" }, signed(y.cumulative)), h("td", { class: "n" }, signed(y.discounted)))))));
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const monthName = (key) => MONTHS[Number(key.slice(5, 7)) - 1];
const sum = (arr) => arr.reduce((a, b) => a + b, 0);

function drawMonths(r) {
  const m = r.monthly;
  columnChart($("month-chart"), {
    categories: m.map((row) => monthName(row.month)),
    series: [{ cls: "s1", values: m.map((row) => row.baseline) }, { cls: "s3", values: m.map((row) => row.full) }],
    yFmt: compactMoney,
    tipTitle: (i) => `${monthName(m[i].month)} ${m[i].month.slice(0, 4)}`,
    tipRows: (i) => [
      { name: "Now", cls: "k1", value: money(m[i].baseline) },
      { name: "With the system", cls: "k3", value: money(m[i].full) },
      { name: "Saving", value: money(m[i].baseline - m[i].full) },
      { name: "Solar made", value: kwh(m[i].pv_kwh) },
    ],
  });
}

function drawEnergy(r) {
  const e = r.energy;
  const row = (label, v, sub) => h("tr", { class: sub ? "sub" : "" }, h("td", {}, label), h("td", { class: "n" }, v));
  $("energy-table").replaceChildren(h("table", {}, h("tbody", {},
    row("Your use", kwh(e.load_kwh)),
    row("Solar generated", kwh(e.pv_kwh)),
    row("used straight away in the house", kwh(e.pv_to_house_kwh), true),
    row("into the battery", kwh(e.pv_to_battery_kwh), true),
    row("exported", kwh(e.export_kwh), true),
    row("lost to the export limit", kwh(e.curtailed_kwh), true),
    row("Battery discharged to the house", kwh(e.discharge_kwh)),
    row("Bought from the grid for the house", kwh(e.import_kwh - e.grid_to_battery_kwh)),
    row("Bought from the grid to charge the battery", kwh(e.grid_to_battery_kwh)),
    row("Your use met by your own solar and battery", pct(e.self_sufficiency)),
    row("Solar used on site", pct(e.self_consumption)),
  )));
}

function drawCost(r) {
  const reb = r.rebates;
  $("rebate-caption").textContent = `Federal STCs for an install on ${STATE.install_date} at $${nf1.format(reb.stc_price)} each.`;
  const rows = [["Panels, racking, install", STATE.solar_cost], ["Battery", STATE.battery_cost], ["Inverter", STATE.inverter_cost], ["Other", STATE.other_cost]]
    .filter(([, v]) => Number(v)).map(([l, v]) => h("tr", {}, h("td", {}, l), h("td", { class: "n" }, money(Number(v) || 0))));
  if (Number(STATE.installer_discount)) rows.push(h("tr", {}, h("td", {}, "Installer discount"), h("td", { class: "n" }, money(-Number(STATE.installer_discount)))));
  const quoted = quotedTotal();
  $("cost-table").replaceChildren(h("table", {}, h("tbody", {},
    ...rows,
    ...(reb.price_basis === "gross" ? [
      h("tr", {}, h("td", {}, h("b", {}, "Price before rebates")), h("td", { class: "n" }, h("b", {}, money(quoted)))),
      h("tr", { class: "sub" }, h("td", {}, `less ${reb.solar_stcs} solar STCs`), h("td", { class: "n" }, money(-reb.solar_stcs * reb.stc_price))),
      h("tr", { class: "sub" }, h("td", {}, `less ${reb.battery_stcs} battery STCs`), h("td", { class: "n" }, money(-reb.battery_stcs * reb.stc_price))),
    ] : [
      h("tr", {}, h("td", {}, h("b", {}, "Price as quoted (rebates already off)")), h("td", { class: "n" }, h("b", {}, money(quoted)))),
      h("tr", { class: "sub" }, h("td", {}, `rebates in it: ${reb.solar_stcs} solar + ${reb.battery_stcs} battery STCs`), h("td", { class: "n" }, money(reb.value))),
      h("tr", { class: "sub" }, h("td", {}, "so before rebates it was"), h("td", { class: "n" }, money(reb.gross))),
    ]),
    h("tr", {}, h("td", {}, h("b", {}, "You pay")), h("td", { class: "n" }, h("b", {}, money(reb.net)))),
    h("tr", { class: "sub" }, h("td", {}, "Implied cost per usable battery kWh, before rebates"), h("td", { class: "n" }, r.system.battery_kwh > 0 && Number(STATE.battery_cost) ? money(Number(STATE.battery_cost) / r.system.battery_kwh) : "–")),
  )));
}

const CHARGE_NAME = { OFF_PEAK: "Off-peak", SHOULDER: "Shoulder", SHOULDER1: "Shoulder 1", SHOULDER2: "Shoulder 2", PEAK: "Peak", ALL: "All day" };
const chargeName = (lab) => CHARGE_NAME[lab] || lab.replace(/_/g, " ").toLowerCase();

// The house: everything here comes from GET /api/v1/whatif/house for the chosen plan.
let houseSeq = 0;
async function loadHouse() {
  const mine = ++houseSeq;
  try {
    const data = await api("house?tariff=" + encodeURIComponent(STATE.tariff));
    if (mine !== houseSeq) return;
    HOUSE = data;
    drawHouse();
  } catch (e) { if (mine === houseSeq) showError(e); }
}
function drawHouse() { drawHouseTiles(); drawPlan(); if (TAB === "house") { drawUsage(); drawBins(); drawDay(); } }

function drawHouseTiles() {
  const c = HOUSE, cw = c.cheap_window;
  const months = c.months.slice().sort((x, y) => y.kwh_per_day - x.kwh_per_day);
  const high = months[0], low = months[months.length - 1];
  $("house-caption").textContent = `What the calculation runs on: ${c.days} days of meter data (${c.window_start} to ${c.window_end}), the chosen plan and the solar yield for your area. Nothing here leaves this computer.`;
  const tiles = [
    tile("Use over the year", kwh(c.annual_kwh), `${c.window_start} to ${c.window_end}, ${c.days} days of ${c.interval_minutes}-minute meter data.`),
    tile("Average day", h("span", {}, nf1.format(c.per_day_kwh), h("small", {}, " kWh")), `Weekdays ${nf1.format(c.weekday_per_day_kwh)}, weekends ${nf1.format(c.weekend_per_day_kwh)} kWh. 1 day in 10 is over ${nf0.format(c.p90_day_kwh)} kWh; the biggest was ${nf0.format(c.max_day_kwh)} kWh.`),
    tile("Busiest month", h("span", {}, nf1.format(high.kwh_per_day), h("small", {}, " kWh/day")), `${monthName(high.month)} ${high.month.slice(0, 4)}. Quietest: ${monthName(low.month)}, ${nf1.format(low.kwh_per_day)} kWh/day.`),
    cw ? tile("In the plan's cheap window", pct(cw.share), `${nf1.format(cw.kwh_per_day)} kWh/day on average${cw.allowance_kwh ? `, against a ${nf0.format(cw.allowance_kwh)} kWh/day allowance; over it on ${cw.days_over_allowance} days` : ""} (before a battery takes its share).`) : tile("Cheap window", "None", "This plan has no cheaper window to charge in."),
    LAST ? tile("Bill now on this plan", h("span", {}, money(LAST.annual.baseline), h("small", {}, " /yr")), `${money(LAST.annual.baseline / 12)} a month on average, no solar or battery.`) : tile("Bill now on this plan", "…", ""),
    c.pv ? tile("Solar yield", h("span", {}, nf0.format(c.pv_kwh_per_kwp_year), h("small", {}, " kWh/kW a year")), `Tilt ${c.pv.tilt}°, ${c.pv.loss_pct}% losses, PVGIS ${c.pv.start_year}–${c.pv.end_year}.`) : tile("Solar yield", "–", "No PVGIS response is landed."),
  ];
  $("house-tiles").replaceChildren(...tiles);
}

function drawPlan() {
  const c = HOUSE;
  $("plan-title").textContent = `Plan prices: ${c.tariff_name}`;
  const multi = new Set(c.charges.map((x) => x.season)).size > 1;
  const body = [];
  let season = null;
  for (const x of c.charges) {
    if (multi && x.season !== season) { season = x.season; body.push(h("tr", {}, h("td", { colspan: 4 }, h("b", {}, season)))); }
    body.push(h("tr", {}, h("td", {}, chargeName(x.label)), h("td", {}, x.windows), h("td", {}, x.blocks.join(", then ")), h("td", { class: "n" }, pct(x.share))));
  }
  body.push(h("tr", {}, h("td", {}, "Supply"), h("td", {}, "per day"), h("td", {}, c.supply_per_day), h("td", {})));
  const extra = [];
  if (c.discounts_counted.length) extra.push(h("p", { class: "caption" }, "Discounts counted: " + c.discounts_counted.join("; ") + "."));
  if (c.discounts_not_counted.length) extra.push(h("p", { class: "caption" }, "Not counted (a condition params.yaml doesn't assume): " + c.discounts_not_counted.join("; ") + "."));
  $("plan-table").replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Charge"), h("th", {}, "When (local time)"), h("th", {}, `Price incl. ${nf0.format(Number(c.gst_rate) * 100)}% GST`), h("th", { class: "n" }, "Your use"))),
    h("tbody", {}, ...body)), ...extra);
}

const CHARGE_ORDER = ["OFF_PEAK", "SHOULDER", "SHOULDER1", "SHOULDER2", "PEAK", "ALL"];
const byOrder = (a, b) => (CHARGE_ORDER.indexOf(a) + 1 || 99) - (CHARGE_ORDER.indexOf(b) + 1 || 99);
function drawUsage() {
  const c = HOUSE, m = c.months, labels = c.labels.slice().sort(byOrder);  // cheapest at the bottom
  const windows = Object.fromEntries(c.charges.map((x) => [x.label, x.windows]));
  const series = labels.map((lab, k) => ({ cls: "s" + Math.min(k + 1, 5), key: "k" + Math.min(k + 1, 5), values: m.map((row) => row.by_charge[lab] || 0) }));
  $("usage-legend").replaceChildren(...labels.map((lab, k) => h("span", { title: windows[lab] || "" }, h("i", { class: "key box " + series[k].key }), chargeName(lab))));
  $("usage-caption").textContent = `kWh per day, split by ${c.tariff_name}'s price periods (hover a month for the hours).`;
  stackedColumnChart($("usage-chart"), {
    categories: m.map((row) => monthName(row.month)),
    series, yFmt: (v) => nf0.format(v), height: 240,
    tipTitle: (i) => `${monthName(m[i].month)} ${m[i].month.slice(0, 4)}: ${nf1.format(m[i].kwh_per_day)} kWh/day`,
    tipRows: (i) => [...labels.map((lab, k) => ({ name: `${chargeName(lab)} (${windows[lab] || ""})`, cls: series[k].key,
      value: `${nf1.format(m[i].by_charge[lab] || 0)} kWh · ${pct((m[i].by_charge[lab] || 0) / (m[i].kwh_per_day || 1))}` })).reverse(),
      { name: "Solar per kW, per day", value: nf1.format(m[i].pv_per_kwp_day) + " kWh" }],
  });
}

function drawBins() {
  const c = HOUSE, b = c.bands;
  const name = (row) => row.high === null ? `${nf0.format(row.low)}+` : `${nf0.format(row.low)}–${nf0.format(row.high)}`;
  $("bins-caption").textContent = `Share of the ${c.days} days in each 10 kWh band of daily use. Median day ${nf1.format(c.median_day_kwh)} kWh, average ${nf1.format(c.per_day_kwh)} kWh.`;
  columnChart($("bins-chart"), {
    categories: b.map(name), series: [{ cls: "s1", values: b.map((row) => row.share * 100) }],
    yFmt: (v) => nf0.format(v) + "%", height: 240, xTitle: "kWh per day",
    tipLabels: b.map((row) => row.share >= 0.005 ? pct(row.share) : ""),
    tipTitle: (i) => `${name(b[i])} kWh a day`,
    tipRows: (i) => [{ name: "Share of days", cls: "k1", value: pct(b[i].share, 1) }, { name: "Days", value: nf0.format(b[i].days) }],
  });
}

function drawDay() {
  if (!HOUSE) return;
  const p = HOUSE.profiles.find((x) => x.name === SEASON);
  const kw = Number(STATE.pv_kwp) || 0;
  const pv = p.pv_per_kwp.map((v) => v * kw);
  const cw = HOUSE.cheap_window;
  const band = cw && cw.hours.length ? { from: Math.min(...cw.hours), to: Math.max(...cw.hours) + 1, label: cw.allowance_kwh ? "cheap/free window" : "cheapest window" } : null;
  $("day-legend").replaceChildren(h("span", {}, h("i", { class: "key k1" }), "Your use"), h("span", {}, h("i", { class: "key k2" }), `Solar at ${kw} kW`));
  const seasonText = { all: "the whole year", summer: "Dec–Feb", winter: "Jun–Aug" }[SEASON];
  $("day-caption").textContent = `kWh per hour on an average day, ${seasonText} (${p.days} days). Day total: use ${nf1.format(sum(p.load))} kWh, solar ${nf1.format(sum(pv))} kWh.`;
  const x = [...Array(25).keys()];
  const close = (arr) => [...arr, arr[0]]; // hour 24 = midnight again, so the line spans the day
  lineChart($("day-chart"), {
    x, series: [{ cls: "s1", values: close(p.load) }, { cls: "s2", values: close(pv) }],
    yFmt: (v) => nf1.format(v), height: 240, padLeft: 40, band,
    xLabel: (i) => String(i).padStart(2, "0") + ":00", xTick: (i) => i % 3 === 0,
    tipTitle: (i) => `${String(i % 24).padStart(2, "0")}:00–${String((i % 24) + 1).padStart(2, "0")}:00`,
    tipRows: (i) => [{ name: "Your use", cls: "k1", value: nf1.format(p.load[i % 24]) + " kWh" }, { name: "Solar", cls: "k2", value: nf1.format(pv[i % 24]) + " kWh" }],
  });
}

function drawMethod(r) {
  $("method-body").replaceChildren(
    h("ul", { class: "plain" },
      h("li", {}, "Every number comes from energatron's own core (", h("code", {}, "core.der"), "), the same code as the ", h("code", {}, "der_whatif"), " stage, ", h("code", {}, "energatron whatif-try"), " and ", h("code", {}, "whatif-charge"), ". This page only collects inputs and draws what the server returns."),
      h("li", {}, `Your meter intervals (${r.window[0]} to ${r.window[1]}) are replayed one at a time with the panels and battery added. Solar serves the house first, then charges the battery, then is exported up to the export limit. In a free window, solar charges the battery first and the house runs on free grid power up to the daily allowance.`),
      h("li", {}, "Each month is priced with the plan as published, incl. GST and the discounts params.yaml assumes, plus the feed-in credit. Year 1's saving = the bill now − the bill with the system; it is split into a solar part (panels alone) and a battery part (what the battery adds)."),
      h("li", {}, `Year t saving = solar part × (1 − panel ageing)^(t−1) + battery part × (1 − fade)^(t−1) (until year ${STATE.battery_life_years}), all × (1 + price rise)^(t−1)` + (STATE.inverter_replacement ? `, less the inverter replacement in year ${STATE.inverter_replacement_year}` : "") + ". There's no resale value at the end."),
      h("li", {}, "STCs come from the dated table shipped with energatron: solar = kW × zone rating × deeming years for the install year; battery = usable kWh × the rate for the install date, tapered for large batteries. Certificates are whole numbers."),
      h("li", {}, "Solar charge: the top chart is an upper bound (the battery starts each day empty, takes no grid power and doesn't discharge); the one below runs the full simulation with grid charging switched off."),
      h("li", {}, `Checks on this run: energy balanced ${r.checks.energy_balanced ? "✓" : "✕"}, battery charge in bounds ${r.checks.soc_bounded ? "✓" : "✕"}. The workspace is read once when whatif-serve starts: restart it after a new run or fetch-pv.`),
      h("li", {}, "Not modelled: backup power during outages, warranty throughput limits, VPP payments, future changes to your use, tariff changes beyond the price rise."),
    ),
  );
}

// ---------------------------------------------------------------------------------------------------------------
// Tabs: charts in a hidden tab have no width, so a tab redraws its charts when it is shown.
const TABS = ["results", "charge", "house", "method"], TAB_KEY = "energatron-whatif-tab";
let TAB = "results";
function showTab(name, push) {
  TAB = name;
  document.querySelectorAll("#tabs [data-tab]").forEach((b) => { const on = b.dataset.tab === name; b.setAttribute("aria-selected", String(on)); b.tabIndex = on ? 0 : -1; });
  document.querySelectorAll(".tab").forEach((el) => { el.hidden = el.dataset.tab !== name; });
  localStorage.setItem(TAB_KEY, name);
  if (push && location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
  hideTip();
  redrawTab();
  if (name === "charge") loadChargeTab();
}
function redrawTab() {
  if (TAB === "results" && LAST) { drawCash(LAST); drawMonths(LAST); }
  if (TAB === "house" && HOUSE) { drawUsage(); drawBins(); drawDay(); }
  if (TAB === "charge" && LAST_CHARGE) { drawMax(); drawCharge(); }
}

// ---------------------------------------------------------------------------------------------------------------
// Solar charge: POST /charge gives the upper bound per size and month, and the solar-only dispatch.
const MAX_KEY = "energatron-whatif-max";
let MAX = { sizes: "5, 6.6, 10, 13.3", mode: "surplus", uncapped: false }, LAST_CHARGE = null, chargeSeq = 0, CHARGE_DIRTY = true;
function setupMax() {
  try { MAX = { ...MAX, ...JSON.parse(localStorage.getItem(MAX_KEY) || "{}") }; } catch (e) { /* keep defaults */ }
  const save = () => localStorage.setItem(MAX_KEY, JSON.stringify(MAX));
  const sizes = $("max-sizes"); sizes.value = MAX.sizes;
  let st; sizes.addEventListener("input", () => { MAX.sizes = sizes.value; save(); clearTimeout(st); st = setTimeout(loadCharge, 300); });
  const seg = $("max-mode");
  const paintSeg = () => seg.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === MAX.mode)));
  paintSeg();
  seg.addEventListener("click", (ev) => { const b = ev.target.closest("button"); if (!b) return; MAX.mode = b.dataset.v; save(); paintSeg(); if (LAST_CHARGE) drawMax(); });
  const unc = $("max-uncapped"); unc.checked = MAX.uncapped;
  unc.addEventListener("change", () => { MAX.uncapped = unc.checked; save(); if (LAST_CHARGE) drawMax(); });
}
function loadChargeTab() { if (!CHARGE_DIRTY && LAST_CHARGE) return; CHARGE_DIRTY = false; loadCharge(); }
function sizeList(text) { return String(text).split(/[,;]/).map((x) => x.trim()).filter(Boolean).map(Number); }
async function loadCharge() {
  const mine = ++chargeSeq;
  $("max-busy").textContent = "Calculating…";
  const started = performance.now();
  try {
    const data = await api("charge", { config: config(), sizes: sizeList(MAX.sizes) });
    if (mine !== chargeSeq) return;
    LAST_CHARGE = data;
    drawMax(); drawCharge();
    $("max-busy").textContent = `Calculated in ${Math.round(performance.now() - started)} ms`;
  } catch (e) { if (mine === chargeSeq) $("max-busy").textContent = (e && e.message) || "Can't calculate."; }
}
const kwLabel = (v) => `${nf1.format(v).replace(/\.0$/, "")} kW`;
function drawMax() {
  const c = LAST_CHARGE, mode = MAX.mode, key = MAX.uncapped ? mode + "_uncapped" : mode;
  if (!c.pv_available || !c.sizes.length) { $("max-chart").replaceChildren(h("p", { class: "caption" }, "No PVGIS response is landed: run energatron fetch-pv, then restart whatif-serve.")); return; }
  const months = c.sizes[0].months.map((m) => m.month);
  const current = Number(STATE.pv_kwp);
  const series = c.sizes.map((r, k) => ({ cls: "s" + (k + 1), values: r.months.map((m) => m[key]), endLabel: kwLabel(r.size) }));
  $("max-legend").replaceChildren(...c.sizes.map((r, k) => h("span", {}, h("i", { class: "key k" + (k + 1) }), kwLabel(r.size) + (Math.abs(r.size - current) < 1e-9 ? " (yours)" : ""))),
    c.room_kwh > 0 ? h("span", {}, h("i", { class: "key ref" }), "Battery's usable capacity") : null);
  const what = mode === "surplus" ? "what the panels make beyond the house's own use at that moment" : "everything the panels make, as if the house used none of it";
  $("max-caption").textContent = `kWh into a ${nf1.format(c.battery_kwh)} kWh battery on an average day of each month, starting empty, from ${what}. No grid charging and no discharging during the day.`;
  lineChart($("max-chart"), {
    x: months.map((_, i) => i), series, yFmt: (v) => nf0.format(v), height: 280, padLeft: 40, padRight: 60,
    refLine: c.room_kwh > 0 ? { value: c.room_kwh, label: `${nf1.format(c.room_kwh)} kWh usable${c.reserve_kwh ? " above the reserve" : ""}` } : null,
    xLabel: (i) => monthName(months[i]), xTick: () => true,
    tipTitle: (i) => `${monthName(months[i])} ${months[i].slice(0, 4)} (${c.sizes[0].months[i].days} days)`,
    tipRows: (i) => c.sizes.map((r, k) => {
      const m = r.months[i];
      return { name: kwLabel(r.size), cls: "k" + (k + 1), value: `${nf1.format(m[key])} kWh` + (c.room_kwh > 0 ? ` · full ${pct(m[mode + "_full_share"])} of days` : "") };
    }),
  });
  const mine = c.sizes.find((r) => Math.abs(r.size - current) < 1e-9) || c.sizes[0];
  const low = mine.months.reduce((a, b) => (b[key] < a[key] ? b : a)), high = mine.months.reduce((a, b) => (b[key] > a[key] ? b : a));
  const fills = c.sizes.map((r) => `${kwLabel(r.size)} ${pct(r.year[mode + "_full_share"])}`).join(", ");
  $("max-note").textContent = `With ${kwLabel(mine.size)}: ${nf1.format(mine.year[key])} kWh a day over the year, from ${nf1.format(low[key])} in ${monthName(low.month)} to ${nf1.format(high[key])} in ${monthName(high.month)}.`
    + (c.room_kwh > 0 ? ` Days it would fill the battery: ${fills}.` : "")
    + ` Charging is capped at ${nf1.format(c.solar_charge_kw)} kW (the "Solar charging limit" input) and counts half the round-trip loss on the way in.`
    + (MAX.uncapped ? " Ignoring the battery size shows how much more a larger battery could take." : "");
  $("max-table").replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Month"), ...c.sizes.map((r) => h("th", { class: "n" }, kwLabel(r.size) + " (kWh/day)")), ...(c.room_kwh > 0 ? c.sizes.map((r) => h("th", { class: "n" }, kwLabel(r.size) + " days full")) : []))),
    h("tbody", {}, ...months.map((mo, i) => h("tr", {}, h("td", {}, `${monthName(mo)} ${mo.slice(0, 4)}`),
      ...c.sizes.map((r) => h("td", { class: "n" }, nf1.format(r.months[i][key]))),
      ...(c.room_kwh > 0 ? c.sizes.map((r) => h("td", { class: "n" }, pct(r.months[i][mode + "_full_share"]))) : [])))),
    h("tbody", {}, h("tr", {}, h("td", {}, h("b", {}, "Year")), ...c.sizes.map((r) => h("td", { class: "n" }, h("b", {}, nf1.format(r.year[key])))),
      ...(c.room_kwh > 0 ? c.sizes.map((r) => h("td", { class: "n" }, h("b", {}, pct(r.year[mode + "_full_share"])))) : [])))));
}

function drawCharge() {
  const solo = LAST_CHARGE.solo;
  if (!solo) {
    $("charge-chart").replaceChildren(h("p", { class: "caption" }, "Needs both panels and a battery.")); $("charge-note").textContent = ""; $("charge-table").replaceChildren(); return;
  }
  const m = solo.months, usable = solo.battery_kwh - solo.reserve_kwh;
  const holdText = solo.hold === "tariff" ? "It still holds during the plan's cheap window, so the house uses grid power then." : "It may discharge at any time.";
  $("charge-caption").textContent = `With ${solo.pv_kwp} kW of panels and ${solo.battery_kwh} kWh usable, grid charging off. ${holdText}`;
  columnChart($("charge-chart"), {
    categories: m.map((row) => monthName(row.month)),
    series: [{ cls: "s1", values: m.map((row) => row.charge) }],
    yFmt: (v) => nf0.format(v), height: 240,
    refLine: { value: usable, label: `${nf1.format(usable)} kWh usable${solo.reserve_kwh ? " above the reserve" : ""}` },
    tipTitle: (i) => `${monthName(m[i].month)} ${m[i].month.slice(0, 4)}`,
    tipRows: (i) => [
      { name: "Charged, average day", cls: "k1", value: `${nf1.format(m[i].charge)} kWh (${pct(m[i].charge / solo.battery_kwh)})` },
      { name: "Most charge held in a day", value: `${nf1.format(m[i].peak_soc)} kWh` },
      { name: "Days it reached full", value: pct(m[i].full_share) },
      { name: "Used from it each day", value: nf1.format(m[i].discharge) + " kWh" },
      { name: "Solar left over (export/lost)", value: nf1.format(m[i].spare) + " kWh" },
    ],
  });
  const y = solo.year;
  $("charge-note").textContent = `Over the year the panels put ${nf1.format(y.charge)} kWh a day into the battery and it reached full on ${pct(y.full_share)} of days. The house took ${nf1.format(y.discharge)} kWh a day back out, and ${nf1.format(y.spare)} kWh a day of solar was still left over. The chart above shows what the panels could put in from empty.`;
  $("charge-table").replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, ...["Month", "Charged/day", "Most held", "Days full", "Used/day", "Left over/day"].map((x, i) => h("th", { class: i ? "n" : "" }, x)))),
    h("tbody", {}, ...m.map((row) => h("tr", {}, h("td", {}, `${monthName(row.month)} ${row.month.slice(0, 4)}`),
      h("td", { class: "n" }, nf1.format(row.charge)), h("td", { class: "n" }, nf1.format(row.peak_soc)), h("td", { class: "n" }, pct(row.full_share)),
      h("td", { class: "n" }, nf1.format(row.discharge)), h("td", { class: "n" }, nf1.format(row.spare)))))));
}

// ---------------------------------------------------------------------------------------------------------------
// Size check
async function runSweep() {
  const btn = $("sweep-btn");
  btn.disabled = true; btn.textContent = "Running…";
  const started = performance.now();
  try {
    const data = await api("sweep", { config: config() });
    $("sweep").hidden = false;
    const one = (el, rows, unit, current) => {
      rows.forEach((row) => numbers(row, ["saving_total", "saving_battery"]));
      if (!rows.length) { el.replaceChildren(h("p", { class: "caption" }, "Needs panels: batteries without solar earn no STCs and aren't checked here.")); return; }
      const idx = rows.findIndex((row) => Math.abs(row.size - current) < 1e-9);
      lineChart(el, {
        x: rows.map((row) => row.size), height: 220, numericX: true,
        series: [{ cls: "s1", values: rows.map((row) => row.saving_total), dots: true, current: idx }],
        yFmt: compactMoney, xLabel: (i) => String(rows[i].size), xTick: (i) => Number.isInteger(rows[i].size) && rows[i].size % (unit === "kWh" ? 10 : 2) === 0 || i === idx,
        tipTitle: (i) => `${rows[i].size} ${unit}` + (i === idx ? " (current)" : ""),
        tipRows: (i) => [
          { name: "Year-1 saving", cls: "k1", value: money(rows[i].saving_total) },
          { name: "from the battery", value: money(rows[i].saving_battery) },
          i > 0 ? { name: "added by the last step", value: signed(rows[i].saving_total - rows[i - 1].saving_total) } : { name: "", value: "" },
          { name: "Full at hold start", value: rows[i].full_at_peak_share === null ? "–" : pct(rows[i].full_at_peak_share) },
        ],
      });
    };
    one($("sweep-battery"), data.batteries, "kWh", Number(STATE.battery_kwh));
    one($("sweep-solar"), data.panels, "kW", Number(STATE.pv_kwp));
    $("sweep-note").textContent = `Checked at ${STATE.pv_kwp} kW of panels and a ${STATE.battery_kwh} kWh battery on a ${STATE.inverter_kw} kW inverter (panel sizes stop at 133% of it), in ${((performance.now() - started) / 1000).toFixed(1)} s. The sizes aren't priced, so compare the saving each step adds with what that step costs in a quote.`;
  } catch (e) { showError(e); } finally { btn.disabled = false; btn.textContent = "Run size check again"; }
}

// ---------------------------------------------------------------------------------------------------------------
// Start
async function start() {
  HOUSE = await api("house");
  DEFAULTS = defaultsFrom(HOUSE);
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(STORE) || "{}"); } catch (e) { saved = {}; }
  STATE = { ...DEFAULTS, ...saved };
  if (!HOUSE.tariffs.some((t) => t.id === STATE.tariff)) STATE.tariff = DEFAULTS.tariff;
  buildForm(); paint();
  $("subtitle").textContent = `Your meter data ${HOUSE.window_start} to ${HOUSE.window_end} · calculated by energatron's core on this machine`;
  hideBanner();
  if (STATE.tariff !== HOUSE.tariff) await loadHouse(); else drawHouse();
  $("season").addEventListener("click", (ev) => {
    const b = ev.target.closest("button"); if (!b) return;
    SEASON = b.dataset.v;
    $("season").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    drawDay();
  });
  $("sweep-btn").addEventListener("click", runSweep);
  setupMax();
  $("tabs").addEventListener("click", (ev) => { const b = ev.target.closest("button[data-tab]"); if (b) showTab(b.dataset.tab, true); });
  $("tabs").addEventListener("keydown", (ev) => {
    if (ev.key !== "ArrowRight" && ev.key !== "ArrowLeft") return;
    const i = TABS.indexOf(TAB) + (ev.key === "ArrowRight" ? 1 : -1);
    showTab(TABS[(i + TABS.length) % TABS.length], true); document.querySelector(`#tabs [data-tab=${TAB}]`).focus();
  });
  window.addEventListener("hashchange", () => { const t = location.hash.slice(1); if (TABS.includes(t)) showTab(t, false); });
  let rt; window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(redrawTab, 150); });
  const first = location.hash.slice(1) === "sweep" ? "results" : location.hash.slice(1);
  showTab(TABS.includes(first) ? first : (localStorage.getItem(TAB_KEY) || "results"), false);
  calc();
  if (location.hash === "#sweep") runSweep();
}
start().catch((e) => showError(e && e.message ? e : { message: "Couldn't load the workspace data from the server." }));
