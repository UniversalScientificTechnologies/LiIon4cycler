#!/usr/bin/env python3
"""Comparison of several cells: interactive HTML page and static SVG graphs.

Output (directory reports/comparison/<name>/):
  index.html        one self-contained page (no internet needed): charge, discharge and DC resistance
                    graphs of all cells and the capacity comparison; every cell can be switched on/off
                    (the capacity statistics follow), drag a rectangle in a graph to zoom, double-click
                    to reset, hover for values
  charge.svg        charge voltage and current vs time
  discharge.svg     discharge voltage vs discharged capacity, discharge current vs time
  resistance.svg    DC internal resistance vs discharged capacity
  capacity.svg      capacity of every cell with the mean
  cells.csv         the comparison table

Same selection as report.py (cell_id in results.csv, logs read by report.analyse), same fixed graph
ranges (report.U_RANGE_V, I_RANGE_MA, R_RANGE_MOHM).

Usage:
  ./compare.py --cells 'FC*'               all runs of the matching cells (quote the *)
  ./compare.py cycling_A.csv cycling_B.csv ...   cells of the given logs
  ./compare.py                             newest run (newest log of every cycler)
  ./compare.py --cells 'FC*' --name batch1 output to reports/comparison/batch1/
"""
import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime

import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

import report as rp  # noqa: E402

# channel-to-channel uncertainty of the capacity (current gain), POZNATKY.md "Srovnání kanálů"
CAP_UNCERT_PCT = 0.3
N_POINTS = 700                   # points per curve in the HTML page
COLORS = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b", "#e377c2", "#7f7f7f",
          "#bcbd22", "#17becf", "#393b79", "#ad494a", "#637939", "#8c6d31", "#7b4173", "#3182bd",
          "#e6550d", "#31a354", "#756bb1", "#636363", "#00a087", "#e64b35", "#4dbbd5", "#f39b7f",
          "#b8860b", "#6a3d9a", "#ff69b4", "#1b9e77", "#a6761d", "#5e3c99", "#d95f02", "#66a61e",
          "#c49c94", "#9edae5", "#dbdb8d", "#f7b6d2", "#2f4f4f", "#8b0000", "#843c39", "#006400"]

plt.rcParams.update({"font.size": 9, "axes.grid": True, "grid.alpha": 0.3, "svg.fonttype": "none"})


def r1(a, nd):
    return [round(float(x), nd) for x in a]


def cell_data(runs):
    cells = []
    for k, r in enumerate(runs):
        a = r["a"] or {}
        c, d = a.get("chg"), a.get("dis")
        cap, e = r["capacity_mAh"], r["energy_Wh"]
        cell = {
            "id": r["cell_id"], "color": COLORS[k % len(COLORS)], "date": f"{r['t_start']:%Y-%m-%d}",
            "start": f"{r['t_start']:%Y-%m-%d %H:%M}", "pos": rp.pos(r), "cycler": r["cycler"], "log": r["log"],
            "status": r["status"], "cap": cap, "energy": e, "u_mean": e / cap * 1e6 if cap and e else None,
            "cap3": d.get("mAh_3V0") if d else None, "R": r["R_dc_mOhm"], "charge": r["charge_mAh"],
            "t_charge": r["t_charge_h"], "t_dis": r["t_discharge_h"], "I_load": r["I_load_mA"],
            "ocv": r["U_ocv_full_mV"], "T_max": r["T_max_C"],
        }
        if c:
            t, U, I = rp.thin(N_POINTS, c["t_h"], c["U"], c["I"])
            cell["chg"] = {"t": r1(t, 4), "U": r1(U / 1000, 4), "I": r1(I, 0)}
        if d:
            t, q, U, I = rp.thin(N_POINTS, d["t_h"], d["q"], d["U"], d["I"])
            cell["dis"] = {"t": r1(t, 4), "q": r1(q, 1), "U": r1(U / 1000, 4), "I": r1(-I, 0)}
            cell["res"] = {"q": r1(d["R_mAh"], 1), "R": r1(d["R"], 1)}
        cells.append(cell)
    return cells


# --------------------------------------------------------------------- SVG ---
def write_svgs(out, cells, title, empty_v):
    def legend(ax):
        ax.legend(ncol=2 if len(cells) > 8 else 1, fontsize=7, loc="best")

    fig, (a1, a2) = plt.subplots(2, 1, figsize=(10, 8), sharex=True)
    for c in cells:
        if "chg" in c:
            a1.plot(c["chg"]["t"], c["chg"]["U"], color=c["color"], lw=1, label=f"{c['id']} ({c['pos']})")
            a2.plot(c["chg"]["t"], c["chg"]["I"], color=c["color"], lw=1)
    a1.set(ylim=rp.U_RANGE_V, ylabel="voltage U [V]", title=f"Charge – {title}")
    a2.set(ylim=rp.I_RANGE_MA, ylabel="charge current I [mA]", xlabel="time from charge start [h]",
           xlim=(0, rp.T_CHARGE_H))
    legend(a1)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "charge.svg"))
    plt.close(fig)

    fig, (a1, a2) = plt.subplots(2, 1, figsize=(10, 8))
    for c in cells:
        if "dis" in c:
            a1.plot(c["dis"]["q"], c["dis"]["U"], color=c["color"], lw=1, label=f"{c['id']} ({c['pos']})")
            a2.plot(c["dis"]["t"], c["dis"]["I"], color=c["color"], lw=1)
    a1.set(ylim=rp.U_RANGE_V, xlim=(0, 3600), ylabel="voltage U under load [V]",
           xlabel="discharged capacity [mAh]", title=f"Capacity discharge – {title}")
    a2.set(ylim=rp.I_RANGE_MA, xlim=(0, rp.T_DISCHARGE_H), ylabel="discharge current I [mA]",
           xlabel="time from discharge start [h]")
    legend(a1)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "discharge.svg"))
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(10, 5))
    for c in cells:
        if "res" in c:
            ax.plot(c["res"]["q"], c["res"]["R"], "o-", ms=2, lw=0.8, color=c["color"],
                    label=f"{c['id']} ({c['pos']}) {rp.f(c['R'], 1)} mΩ")
    ax.set(ylim=rp.R_RANGE_MOHM, xlim=(0, 3600), ylabel="DC resistance R [mΩ]", xlabel="discharged capacity [mAh]",
           title=f"DC internal resistance during the capacity discharge – {title}")
    legend(ax)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "resistance.svg"))
    plt.close(fig)

    ok = [c for c in cells if c["cap"] is not None]
    caps = np.array([c["cap"] for c in ok])
    m = caps.mean()
    dense = len(ok) > 16   # many cells: no labels at the points, vertical axis labels
    fig, ax = plt.subplots(figsize=(max(10, 0.32 * len(ok)), 5.5 if dense else 5))
    x = np.arange(len(ok))
    ax.axhspan(m * (1 - CAP_UNCERT_PCT / 100), m * (1 + CAP_UNCERT_PCT / 100), color="#888888", alpha=0.18,
               label=f"mean ± {CAP_UNCERT_PCT} % (channel-to-channel uncertainty)")
    ax.axhline(m, color="black", lw=0.8, label=f"mean {m:.0f} mAh")
    ax.vlines(x, m, caps, colors=[c["color"] for c in ok], lw=2)
    ax.scatter(x, caps, c=[c["color"] for c in ok], s=40, zorder=3)
    for i, c in enumerate(ok if not dense else []):
        ax.annotate(f"{c['id']}\n{c['cap']:.0f}", (i, c["cap"]), xytext=(0, 6 if c["cap"] >= m else -22),
                    textcoords="offset points", ha="center", fontsize=7)
    ax.set_xticks(x)
    if dense:
        ax.set_xticklabels([f"{c['id']} {c['pos']}" for c in ok], fontsize=7, rotation=90)
        ax.set_xlim(-0.6, len(ok) - 0.4)
    else:
        ax.set_xticklabels([f"{c['id']}\n{c['pos']}" for c in ok], fontsize=7)
    pad = max(10, (caps.max() - caps.min()) * 0.25)
    ax.set_ylim(min(caps.min(), m * (1 - CAP_UNCERT_PCT / 100)) - pad, max(caps.max(), m * (1 + CAP_UNCERT_PCT / 100)) + pad)
    ax.set_ylabel("capacity [mAh]")
    ax.set_title(f"Capacity (discharge to {empty_v} V), – {title}")
    ax.legend(loc="upper right", fontsize=7)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "capacity.svg"))
    plt.close(fig)


def write_csv(path, cells):
    keys = ["id", "date", "pos", "cycler", "status", "cap", "energy", "u_mean", "cap3", "R", "charge", "t_charge",
            "t_dis", "I_load", "ocv", "T_max", "log"]
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["cell_id", "date", "position", "cycler", "status", "capacity_mAh", "energy_Wh", "U_mean_mV",
                    "capacity_3V0_mAh", "R_dc_mOhm", "charge_mAh", "t_charge_h", "t_discharge_h", "I_load_mA",
                    "U_ocv_full_mV", "T_max_C", "log"])
        for c in cells:
            w.writerow(["" if c[k] is None else (round(c[k], 3) if isinstance(c[k], float) else c[k]) for k in keys])


# -------------------------------------------------------------------- HTML ---
HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cell comparison __TITLE__</title>
<style>
:root{--bg:#ffffff;--fg:#1d2330;--muted:#667085;--grid:#e6e8ec;--axis:#98a2b3;--panel:#f6f7f9;--border:#d9dde3;
--accent:#2f6fde;--band:rgba(120,120,120,.16);--zoom:rgba(47,111,222,.12)}
@media (prefers-color-scheme:dark){:root{--bg:#14171c;--fg:#e6e8eb;--muted:#98a2b3;--grid:#262b33;--axis:#59616d;
--panel:#1b1f26;--border:#2c323c;--accent:#6a9cf5;--band:rgba(200,200,200,.12);--zoom:rgba(106,156,245,.15)}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header{padding:20px 24px 8px}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:17px;margin:28px 0 6px}
.sub{color:var(--muted);font-size:13px}
.layout{display:grid;grid-template-columns:250px 1fr;gap:20px;padding:8px 24px 40px;align-items:start}
@media (max-width:900px){.layout{grid-template-columns:1fr}.side{position:static!important;max-height:none!important}}
main{min-width:0}
.side{position:sticky;top:12px;background:var(--panel);border:1px solid var(--border);border-radius:10px;padding:12px;
max-height:calc(100vh - 24px);overflow:auto}
.side h3{font-size:13px;margin:0 0 8px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
.btns{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}
button{font:inherit;font-size:12px;padding:4px 9px;border:1px solid var(--border);border-radius:6px;background:var(--bg);
color:var(--fg);cursor:pointer}
button:hover{border-color:var(--accent)}
.cell{display:flex;align-items:center;gap:8px;padding:3px 4px;border-radius:6px;cursor:pointer;user-select:none;font-size:13px}
.cell:hover{background:var(--bg)}
.cell input{margin:0;accent-color:var(--accent)}
.sw{width:18px;height:4px;border-radius:2px;flex:none}
.cell .pos{color:var(--muted);font-size:12px;margin-left:auto;font-variant-numeric:tabular-nums}
.cell.off{opacity:.45}
.chart{background:var(--bg);border:1px solid var(--border);border-radius:10px;padding:6px 6px 0;margin-bottom:14px;position:relative}
.chart .ct{font-weight:600;font-size:14px;padding:4px 8px 0}
.chart .hint{font-size:11px;color:var(--muted);padding:0 8px}
svg.plot{width:100%;height:auto;display:block;touch-action:none}
svg text{fill:var(--muted);font-size:11px;font-family:inherit}
.tip{position:absolute;pointer-events:none;background:var(--panel);border:1px solid var(--border);border-radius:6px;
padding:4px 8px;font-size:12px;white-space:nowrap;display:none;box-shadow:0 2px 8px rgba(0,0,0,.15)}
.stats{display:flex;flex-wrap:wrap;gap:10px;margin:6px 0 12px}
.stat{background:var(--panel);border:1px solid var(--border);border-radius:8px;padding:8px 12px;min-width:120px}
.stat .v{font-size:20px;font-weight:650;font-variant-numeric:tabular-nums}
.stat .l{font-size:12px;color:var(--muted)}
.tablewrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
th,td{padding:5px 8px;border-bottom:1px solid var(--border);text-align:right;white-space:nowrap}
th{cursor:pointer;color:var(--muted);font-weight:600;position:sticky;top:0;background:var(--bg)}
th:first-child,td:first-child{text-align:left}
tr.off td{opacity:.35}
.note{font-size:12px;color:var(--muted);max-width:900px}
.pos-d{color:#2e9d4f}.neg-d{color:#d4483b}
</style></head><body>
<header><h1>Cell comparison: __TITLE__</h1>
<div class="sub" id="sub"></div></header>
<div class="layout">
<aside class="side"><h3>Cells</h3>
<div class="btns" id="btns"></div><div id="cells"></div>
<p class="note" style="margin-top:10px">Click a cell to switch it on/off. Hover over a cell name to highlight its curves.</p></aside>
<main>
<h2>Capacity</h2>
<div class="stats" id="stats"></div>
<div class="chart" id="capchart"></div>
<div class="tablewrap"><table id="tab"></table></div>
<p class="note" id="capnote"></p>
<h2>Charge</h2>
<div class="chart" id="c_chg"></div>
<h2>Capacity discharge</h2>
<div class="chart" id="c_dis"></div>
<h2>DC internal resistance</h2>
<div class="chart" id="c_res"></div>
<p class="note">Generated __GEN__ by compare.py from results.csv and the cycling logs. Times are log times (UTC).
Static graphs: charge.svg, discharge.svg, resistance.svg, capacity.svg; table: cells.csv.</p>
</main></div>
<script>
const D = __DATA__;
const cells = D.cells;
const on = new Set(cells.map(c => c.id));
let hl = null;
const fmt = (x, nd=0) => x == null ? "–" : x.toFixed(nd);

// ---------- cell list ----------
const list = document.getElementById("cells");
cells.forEach(c => {
  const el = document.createElement("label");
  el.className = "cell"; el.dataset.id = c.id;
  el.innerHTML = `<input type="checkbox" checked><span class="sw" style="background:${c.color}"></span>
    <b>${c.id}</b><span class="pos">${c.date.slice(5)} ${c.pos}</span>`;
  el.querySelector("input").addEventListener("change", e => { e.target.checked ? on.add(c.id) : on.delete(c.id); update(); });
  el.addEventListener("mouseenter", () => { hl = c.id; redraw(); });
  el.addEventListener("mouseleave", () => { hl = null; redraw(); });
  list.appendChild(el);
});
function setOn(pred) { cells.forEach(c => pred(c) ? on.add(c.id) : on.delete(c.id)); update(); }
const btns = document.getElementById("btns");
const groups = [["All", c => true], ["None", c => false]];
[...new Set(cells.map(c => c.date))].forEach(d => groups.push([d.slice(5).replace("-", "/"), c => c.date === d]));
[...new Set(cells.map(c => c.pos.split(".")[0]))].forEach(p => groups.push(["cycler " + p, c => c.pos.startsWith(p + ".")]));
groups.forEach(([n, p]) => { const b = document.createElement("button"); b.textContent = n; b.onclick = () => setOn(p); btns.appendChild(b); });

// ---------- line charts ----------
function ticks(a, b, n) {
  const span = b - a, step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= step0) || 10 * mag;
  const out = []; for (let v = Math.ceil(a / step - 1e-9) * step; v <= b + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}
const NS = "http://www.w3.org/2000/svg";
function mk(tag, attrs, parent) { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; }

const charts = [];
// cfg.series: [{get(c) -> {x, y}, axis: "L" | "R", dash, name, unit, nd}] ; the right axis (cfg.y2) is mapped
// linearly onto the left one, so zooming works for both
function LineChart(id, cfg) {
  const box = document.getElementById(id);
  const W = 960, H = cfg.h || 380, m = {l: 58, r: cfg.y2 ? 62 : 16, t: 12, b: 42};
  const pw = W - m.l - m.r, ph = H - m.t - m.b;
  let mode = cfg.modes ? cfg.modes[0] : null;          // x-axis variants (e.g. time / capacity)
  const fullOf = () => ({x0: (mode || cfg).x[0], x1: (mode || cfg).x[1], y0: cfg.y[0], y1: cfg.y[1]});
  let v = fullOf();
  box.innerHTML = `<div class="ct">${cfg.title}</div><div class="hint">${cfg.legend || ""}drag to zoom · double-click to reset</div>`;
  if (cfg.modes) {
    const bb = document.createElement("div"); bb.className = "btns"; bb.style.margin = "4px 8px 0";
    cfg.modes.forEach(md => { const b = document.createElement("button"); b.textContent = "x: " + md.name;
      b.onclick = () => { mode = md; v = fullOf(); draw(); }; bb.appendChild(b); });
    box.appendChild(bb);
  }
  const svg = mk("svg", {viewBox: `0 0 ${W} ${H}`, class: "plot"}, box);
  const tip = document.createElement("div"); tip.className = "tip"; box.appendChild(tip);
  const toL = y2 => cfg.y[0] + (y2 - cfg.y2[0]) / (cfg.y2[1] - cfg.y2[0]) * (cfg.y[1] - cfg.y[0]);
  const toR = yl => cfg.y2[0] + (yl - cfg.y[0]) / (cfg.y[1] - cfg.y[0]) * (cfg.y2[1] - cfg.y2[0]);
  const X = x => m.l + (x - v.x0) / (v.x1 - v.x0) * pw, Y = y => m.t + ph - (y - v.y0) / (v.y1 - v.y0) * ph;
  const iX = px => v.x0 + (px - m.l) / pw * (v.x1 - v.x0), iY = py => v.y0 + (m.t + ph - py) / ph * (v.y1 - v.y0);
  const clipId = id + "_clip";
  const series = c => cfg.series.map(sr => { const d = sr.get(c, mode); if (!d) return null;
    return {sr, x: d.x, y: sr.axis === "R" ? d.y.map(toL) : d.y, raw: d.y}; }).filter(Boolean);
  let zr, drag = null;
  function draw() {
    svg.innerHTML = "";
    const defs = mk("defs", {}, svg); const cp = mk("clipPath", {id: clipId}, defs);
    mk("rect", {x: m.l, y: m.t, width: pw, height: ph}, cp);
    const g = mk("g", {}, svg);
    ticks(v.x0, v.x1, 10).forEach(t => { mk("line", {x1: X(t), x2: X(t), y1: m.t, y2: m.t + ph, stroke: "var(--grid)"}, g);
      mk("text", {x: X(t), y: m.t + ph + 16, "text-anchor": "middle"}, g).textContent = +t.toFixed(4); });
    ticks(v.y0, v.y1, 7).forEach(t => { mk("line", {x1: m.l, x2: m.l + pw, y1: Y(t), y2: Y(t), stroke: "var(--grid)"}, g);
      mk("text", {x: m.l - 6, y: Y(t) + 4, "text-anchor": "end", style: cfg.y2 ? "fill:#3b7dd8" : ""}, g).textContent = +t.toFixed(4); });
    if (cfg.y2) ticks(toR(v.y0), toR(v.y1), 7).forEach(t => {
      mk("line", {x1: m.l + pw, x2: m.l + pw + 4, y1: Y(toL(t)), y2: Y(toL(t)), stroke: "var(--axis)"}, g);
      mk("text", {x: m.l + pw + 7, y: Y(toL(t)) + 4, "text-anchor": "start", style: "fill:#d4483b"}, g).textContent = +t.toFixed(4); });
    mk("rect", {x: m.l, y: m.t, width: pw, height: ph, fill: "none", stroke: "var(--axis)"}, g);
    mk("text", {x: m.l + pw / 2, y: H - 6, "text-anchor": "middle"}, g).textContent = (mode || cfg).xlabel;
    mk("text", {x: 14, y: m.t + ph / 2, "text-anchor": "middle", transform: `rotate(-90 14 ${m.t + ph / 2})`,
      style: cfg.y2 ? "fill:#3b7dd8" : ""}, g).textContent = cfg.ylabel;
    if (cfg.y2) mk("text", {x: W - 10, y: m.t + ph / 2, "text-anchor": "middle", style: "fill:#d4483b",
      transform: `rotate(90 ${W - 10} ${m.t + ph / 2})`}, g).textContent = cfg.y2label;
    const lines = mk("g", {"clip-path": `url(#${clipId})`}, svg);
    cells.filter(c => on.has(c.id)).sort((a, b) => (a.id === hl) - (b.id === hl)).forEach(c => {
      const dim = hl && hl !== c.id;
      series(c).forEach(s => {
        let d = "";
        for (let i = 0; i < s.x.length; i++) d += (i ? "L" : "M") + X(s.x[i]).toFixed(1) + " " + Y(s.y[i]).toFixed(1);
        mk("path", {d, fill: "none", stroke: c.color, "stroke-width": hl === c.id ? 2.6 : 1.3, "stroke-dasharray": s.sr.dash || "",
          "stroke-opacity": dim ? 0.25 : 1, "stroke-linejoin": "round"}, lines);
        if (s.sr.markers) s.x.forEach((x, i) => { if (x >= v.x0 && x <= v.x1)
          mk("circle", {cx: X(x).toFixed(1), cy: Y(s.y[i]).toFixed(1), r: 1.8, fill: c.color, "fill-opacity": dim ? 0.25 : 1}, lines); });
      });
    });
    zr = mk("rect", {x: 0, y: 0, width: 0, height: 0, fill: "var(--zoom)", stroke: "var(--accent)", display: "none"}, svg);
  }
  const pt = e => { const r = svg.getBoundingClientRect(); return [(e.clientX - r.left) / r.width * W, (e.clientY - r.top) / r.height * H]; };
  const inside = (x, y) => x >= m.l && x <= m.l + pw && y >= m.t && y <= m.t + ph;
  svg.addEventListener("pointerdown", e => { const [x, y] = pt(e); if (!inside(x, y)) return;
    drag = [x, y]; try { svg.setPointerCapture(e.pointerId); } catch (_) {} });
  svg.addEventListener("pointermove", e => {
    const [x, y] = pt(e);
    if (drag) { Object.entries({x: Math.min(drag[0], x), y: Math.min(drag[1], y), width: Math.abs(x - drag[0]),
        height: Math.abs(y - drag[1]), display: "block"}).forEach(([k, val]) => zr.setAttribute(k, val));
      tip.style.display = "none"; return; }
    if (!inside(x, y)) { tip.style.display = "none"; return; }
    let best = null, bd = 1600;
    cells.forEach(c => { if (!on.has(c.id)) return; series(c).forEach(s => {
      for (let i = 0; i < s.x.length; i++) { const dx = X(s.x[i]) - x, dy = Y(s.y[i]) - y, dd = dx * dx + dy * dy;
        if (dd < bd) { bd = dd; best = [c, s, i]; } } }); });
    if (!best) { tip.style.display = "none"; return; }
    const [c, s, i] = best, r = svg.getBoundingClientRect(), br = box.getBoundingClientRect();
    const md = mode || cfg;
    tip.innerHTML = `<b style="color:${c.color}">${c.id}</b> ${c.pos} · ${md.xname} ${fmt(s.x[i], md.xnd)} · ` +
      `${s.sr.name} <b>${fmt(s.raw[i], s.sr.nd)} ${s.sr.unit}</b>`;
    tip.style.display = "block";
    const px = X(s.x[i]) / W * r.width + r.left - br.left, py = Y(s.y[i]) / H * r.height + r.top - br.top;
    tip.style.left = Math.max(4, Math.min(px + 12, br.width - tip.offsetWidth - 4)) + "px"; tip.style.top = (py - 34) + "px";
  });
  svg.addEventListener("pointerup", e => { if (!drag) return; const [x, y] = pt(e);
    if (Math.abs(x - drag[0]) > 8 && Math.abs(y - drag[1]) > 8)
      v = {x0: iX(Math.min(x, drag[0])), x1: iX(Math.max(x, drag[0])), y0: iY(Math.max(y, drag[1])), y1: iY(Math.min(y, drag[1]))};
    drag = null; draw(); });
  svg.addEventListener("pointerleave", () => { tip.style.display = "none"; });
  svg.addEventListener("dblclick", () => { v = fullOf(); draw(); });
  charts.push(draw); draw();
}
const R = D.ranges;
const UI = "solid line = voltage (left axis), dashed = current (right axis) · ";
LineChart("c_chg", {title: "Charge – voltage and current", legend: UI, x: [0, R.t_charge], y: R.U, y2: R.I,
  xlabel: "time from charge start [h]", ylabel: "voltage U [V]", y2label: "charge current I [mA]", xname: "t", xnd: 2,
  series: [{get: c => c.chg && {x: c.chg.t, y: c.chg.U}, axis: "L", name: "U", unit: "V", nd: 3},
           {get: c => c.chg && {x: c.chg.t, y: c.chg.I}, axis: "R", dash: "5 3", name: "I", unit: "mA", nd: 0}]});
const disX = (c, md) => md.key === "q" ? c.dis.q : c.dis.t;
LineChart("c_dis", {title: "Capacity discharge – voltage under load and current", legend: UI, y: R.U, y2: R.I,
  ylabel: "voltage U [V]", y2label: "discharge current I [mA]",
  modes: [{name: "discharged capacity", key: "q", x: [0, 3600], xlabel: "discharged capacity [mAh]", xname: "Q", xnd: 0},
          {name: "time", key: "t", x: [0, R.t_dis], xlabel: "time from discharge start [h]", xname: "t", xnd: 2}],
  series: [{get: (c, md) => c.dis && {x: disX(c, md), y: c.dis.U}, axis: "L", name: "U", unit: "V", nd: 3},
           {get: (c, md) => c.dis && {x: disX(c, md), y: c.dis.I}, axis: "R", dash: "5 3", name: "I", unit: "mA", nd: 0}]});
LineChart("c_res", {title: "DC internal resistance during the capacity discharge", x: [0, 3600], y: R.R, h: 340,
  xlabel: "discharged capacity [mAh]", ylabel: "DC resistance R [mΩ]", xname: "Q", xnd: 0,
  series: [{get: c => c.res && {x: c.res.q, y: c.res.R}, axis: "L", markers: true, name: "R", unit: "mΩ", nd: 1}]});

// ---------- capacity ----------
let sortKey = "id", sortDir = 1;
const cols = [["id", "Cell", 0], ["start", "Test start (UTC)", 0], ["pos", "Position", 0], ["cap", "Capacity [mAh]", 0],
  ["dev", "Δ mean [mAh]", 0], ["devp", "Δ mean [%]", 2], ["energy", "Energy [Wh]", 2], ["u_mean", "Mean U [mV]", 0],
  ["cap3", "To 3.0 V [mAh]", 0], ["R", "R DC [mΩ]", 1], ["charge", "Charged [mAh]", 0], ["T_max", "T max [°C]", 1]];
function capView() {
  const act = cells.filter(c => on.has(c.id) && c.cap != null);
  const caps = act.map(c => c.cap), n = caps.length;
  const mean = n ? caps.reduce((a, b) => a + b, 0) / n : null;
  const sd = n > 1 ? Math.sqrt(caps.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1)) : null;
  return {act, mean, sd, min: n ? Math.min(...caps) : null, max: n ? Math.max(...caps) : null, n};
}
function drawCap() {
  const s = capView();
  document.getElementById("stats").innerHTML = [["cells", s.n, 0], ["mean [mAh]", s.mean, 0], ["σ [mAh]", s.sd, 1],
    ["σ [%]", s.sd != null ? s.sd / s.mean * 100 : null, 2], ["min [mAh]", s.min, 0], ["max [mAh]", s.max, 0],
    ["spread [%]", s.n ? (s.max - s.min) / s.mean * 100 : null, 2]]
    .map(([l, val, nd]) => `<div class="stat"><div class="v">${typeof val === "number" ? fmt(val, nd) : "–"}</div><div class="l">${l}</div></div>`).join("");
  document.getElementById("capnote").textContent =
    `Capacity = discharge from full charge to ${D.empty} V under load. The shaded band is mean ± ${D.uncert} %, the ` +
    `channel-to-channel uncertainty of the capacity measurement (POZNATKY.md): differences inside it are not proven ` +
    `cell differences. σ / uncertainty = ${s.sd != null ? fmt(s.sd / s.mean * 100 / D.uncert, 2) : "–"}. ` +
    `The statistics include only the cells switched on.`;
  // dot chart, cells in their original order
  const box = document.getElementById("capchart");
  box.innerHTML = `<div class="ct">Capacity of the cells</div><div class="hint">line = mean ${fmt(s.mean)} mAh, ` +
    `shaded band = mean ± ${D.uncert} %</div>`;
  const list = s.act, dense = list.length > 16;   // many cells: no labels at the points, vertical axis labels
  const W = 960, H = dense ? 400 : 360, m = {l: 58, r: 16, t: 14, b: dense ? 84 : 50};
  const svg = mk("svg", {viewBox: `0 0 ${W} ${H}`, class: "plot"}, box);
  if (!s.n) return;
  const band = s.mean * D.uncert / 100;
  const lo0 = Math.min(s.min, s.mean - band), hi0 = Math.max(s.max, s.mean + band), pad = Math.max(6, (hi0 - lo0) * 0.35);
  const y0 = lo0 - pad, y1 = hi0 + pad, pw = W - m.l - m.r, ph = H - m.t - m.b;
  const X = i => m.l + (i + 0.5) / list.length * pw, Y = y => m.t + ph - (y - y0) / (y1 - y0) * ph;
  ticks(y0, y1, 6).forEach(t => { mk("line", {x1: m.l, x2: m.l + pw, y1: Y(t), y2: Y(t), stroke: "var(--grid)"}, svg);
    mk("text", {x: m.l - 6, y: Y(t) + 4, "text-anchor": "end"}, svg).textContent = t; });
  mk("rect", {x: m.l, y: Y(s.mean + band), width: pw, height: Y(s.mean - band) - Y(s.mean + band), fill: "var(--band)"}, svg);
  mk("line", {x1: m.l, x2: m.l + pw, y1: Y(s.mean), y2: Y(s.mean), stroke: "var(--fg)", "stroke-width": 1}, svg);
  list.forEach((c, i) => {
    const dim = hl && hl !== c.id, up = c.cap >= s.mean, op = dim ? .3 : 1;
    mk("line", {x1: X(i), x2: X(i), y1: Y(s.mean), y2: Y(c.cap), stroke: c.color, "stroke-width": 3, "stroke-opacity": op}, svg);
    mk("circle", {cx: X(i), cy: Y(c.cap), r: hl === c.id ? 7 : 5, fill: c.color, "fill-opacity": op}, svg)
      .appendChild(mk("title", {})).textContent = `${c.id}  ${c.pos}  ${fmt(c.cap)} mAh`;
    if (dense) {
      const xl = X(i) + 4, yl = m.t + ph + 8;
      mk("text", {x: xl, y: yl, "text-anchor": "end", "font-size": 12, transform: `rotate(-90 ${xl} ${yl})`,
        "fill-opacity": op, style: "fill:var(--fg)"}, svg).textContent = `${c.id} ${c.pos}`;
      return;
    }
    const y = Y(c.cap) + (up ? -26 : 22);
    mk("text", {x: X(i), y, "text-anchor": "middle", "font-size": 13, "font-weight": 700, "fill-opacity": op,
      style: "fill:var(--fg)"}, svg).textContent = c.id;
    mk("text", {x: X(i), y: y + 14, "text-anchor": "middle", "font-size": 12, "fill-opacity": op,
      style: "fill:var(--fg)"}, svg).textContent = fmt(c.cap);
    mk("text", {x: X(i), y: m.t + ph + 18, "text-anchor": "middle", "font-size": 13, "font-weight": 600,
      style: "fill:var(--fg)"}, svg).textContent = c.id;
    mk("text", {x: X(i), y: m.t + ph + 34, "text-anchor": "middle"}, svg).textContent = c.pos;
  });
  mk("text", {x: 14, y: m.t + ph / 2, "text-anchor": "middle", transform: `rotate(-90 14 ${m.t + ph / 2})`}, svg).textContent = "capacity [mAh]";
  // table
  const rows = cells.map(c => ({...c, dev: c.cap != null && s.mean != null ? c.cap - s.mean : null,
    devp: c.cap != null && s.mean != null ? (c.cap / s.mean - 1) * 100 : null}));
  rows.sort((a, b) => { const x = a[sortKey], y = b[sortKey]; if (x == null) return 1; if (y == null) return -1;
    return (x < y ? -1 : x > y ? 1 : 0) * sortDir; });
  const tab = document.getElementById("tab");
  tab.innerHTML = "<thead><tr>" + cols.map(([k, n]) => `<th data-k="${k}">${n}${sortKey === k ? (sortDir > 0 ? " ▲" : " ▼") : ""}</th>`).join("") + "</tr></thead><tbody>" +
    rows.map(r => `<tr class="${on.has(r.id) ? "" : "off"}">` + cols.map(([k, , nd]) => {
      const val = r[k];
      if (k === "id") return `<td><span class="sw" style="display:inline-block;background:${r.color};margin-right:6px;vertical-align:middle"></span><b>${val}</b></td>`;
      if (typeof val !== "number") return `<td>${val ?? "–"}</td>`;
      const cls = (k === "dev" || k === "devp") && on.has(r.id) ? (val > 0 ? "pos-d" : val < 0 ? "neg-d" : "") : "";
      return `<td class="${cls}">${(k === "dev" || k === "devp") && val > 0 ? "+" : ""}${fmt(val, nd)}</td>`; }).join("") + "</tr>").join("") + "</tbody>";
  tab.querySelectorAll("th").forEach(th => th.onclick = () => { const k = th.dataset.k;
    sortDir = sortKey === k ? -sortDir : (k === "id" || k === "start" || k === "pos" ? 1 : -1); sortKey = k; drawCap(); });
}
function redraw() { charts.forEach(d => d()); drawCap(); }
function update() {
  document.querySelectorAll(".cell").forEach(el => { const o = on.has(el.dataset.id); el.classList.toggle("off", !o); el.querySelector("input").checked = o; });
  redraw();
}
document.getElementById("sub").textContent = `${cells.length} cells · tests ${D.period} · LiIon4cycler · logs: ${D.logs.join(", ")}`;
update();
</script></body></html>
"""


def write_html(path, cells, runs, title):
    starts = [r["t_start"] for r in runs]
    data = {
        "cells": cells,
        "ranges": {"U": list(rp.U_RANGE_V), "I": list(rp.I_RANGE_MA), "R": list(rp.R_RANGE_MOHM),
                   "t_charge": rp.T_CHARGE_H, "t_dis": rp.T_DISCHARGE_H},
        "empty": rp.f(runs[0]["empty_mV"] / 1000 if runs[0]["empty_mV"] else None, 2),
        "uncert": CAP_UNCERT_PCT,
        "period": f"{min(starts):%Y-%m-%d} – {max(starts):%Y-%m-%d}",
        "logs": sorted({r["log"] for r in runs}),
    }
    html = (HTML.replace("__TITLE__", title).replace("__GEN__", f"{datetime.now():%Y-%m-%d %H:%M}")
            .replace("__DATA__", json.dumps(data, separators=(",", ":"))))
    with open(path, "w") as fh:
        fh.write(html)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="*", help="cycling_*.csv logs whose cells are compared (default: newest run)")
    ap.add_argument("--cells", nargs="+", metavar="ID", help="cell IDs or patterns (FC*, FC0?)")
    ap.add_argument("--results", default=rp.RESULTS_FILE)
    ap.add_argument("--out", default=rp.OUT_DIR, help=f"parent output directory (default {rp.OUT_DIR})")
    ap.add_argument("--name", help="comparison name (default first-last cell)")
    ap.add_argument("--all", action="store_true", help="include runs that are not OK")
    args = ap.parse_args()

    runs = rp.select(rp.load_results(args.results), args)
    if not args.all:
        runs = [r for r in runs if r["status"].startswith("OK") and r["capacity_mAh"] is not None]
    if not runs:
        sys.exit(f"no run with a cell_id found in {args.results} for the selection")
    empties = {r["empty_mV"] for r in runs}
    if len(empties) > 1:
        print(f"WARNING: different discharge end voltages {sorted(empties)} mV, capacities are not comparable")
    runs.sort(key=lambda r: ([int(p) if p.isdigit() else p for p in re.split(r"(\d+)", r["cell_id"])], r["t_start"]))
    ids = [r["cell_id"] for r in runs]
    if len(set(ids)) < len(ids):
        for r in runs:                           # the same cell tested several times: label by date
            if ids.count(r["cell_id"]) > 1:
                r["cell_id"] = f"{r['cell_id']} {r['t_start']:%m-%d}"
    name = args.name or (ids[0] if len(set(ids)) == 1 else f"{ids[0]}-{ids[-1]}")
    out = os.path.join(args.out, "comparison", name)
    os.makedirs(out, exist_ok=True)
    print(f"{len(runs)} cells from {', '.join(sorted({r['log'] for r in runs}))}")
    rp.attach_logs(runs)
    cells = cell_data(runs)
    write_svgs(out, cells, name, rp.f(runs[0]["empty_mV"] / 1000 if runs[0]["empty_mV"] else None, 2))
    write_csv(os.path.join(out, "cells.csv"), cells)
    write_html(os.path.join(out, "index.html"), cells, runs, name)
    for fn in ("index.html", "charge.svg", "discharge.svg", "resistance.svg", "capacity.svg", "cells.csv"):
        print(f"  {os.path.join(out, fn)}")


if __name__ == "__main__":
    main()
