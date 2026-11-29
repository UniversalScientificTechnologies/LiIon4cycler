#!/usr/bin/env python3
"""Test report (PDF) of every cell of a cycling run, from results.csv and the cycling_*.csv logs.

One protocol per cell: reports/protocols/<cell_id>_<YYYYmmdd>.pdf
  page 1  capacity, then the details of the charge, the capacity discharge and the rest of the test
          (initial discharge, rests, final charge), test identification and procedure
  page 2  charge and discharge graphs (voltage and current vs time), DC internal resistance during the
          discharge, the whole test; fixed axis ranges (U_RANGE_V, I_RANGE_MA, ...) in every protocol

Cells are identified by the cell_id column of results.csv (./cycling.py --cells ...) or, where it is
empty, by placement.csv (cells per run as written on the bench); rows without a cell are skipped.  Times are those of the log (UTC).

Usage:
  ./report.py                              newest run: the newest log of every cycler
  ./report.py cycling_00A59BFD_20261121_162627.csv cycling_00AC4D02_20261121_162630.csv
                                           runs of the given logs
  ./report.py --cells 'FC1*'               all runs of the matching cells (quote the *)
  ./report.py --type "LG MJ1" --nominal 3500    cell type and rated capacity in the protocol
  ./report.py --out dir                    output directory (default reports)
"""
import argparse
import csv
import fnmatch
import os
import sys
import textwrap
from datetime import datetime

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")   # logs, results.csv
RESULTS_FILE = os.path.join(DATA_DIR, "results.csv")
PLACEMENT_FILE = "placement.csv"   # cell placement per run (fills an empty cell_id of results.csv)
PLACEMENT_WINDOW_MIN = 60
OUT_DIR = "reports"
FULL_MV, FULL_MA = 4100, 50      # charge end criterion of cycling.py (for the procedure text)
CV_BAND_MV = 15                  # CV phase: voltage within this of the maximum charge voltage
A4 = (8.27, 11.69)
# fixed graph ranges, the same in every protocol (a time axis is extended if a test takes longer)
U_RANGE_V = (2.4, 4.3)
I_RANGE_MA = (0, 450)
R_RANGE_MOHM = (0, 300)
T_CHARGE_H, T_DISCHARGE_H, T_WHOLE_H = 10, 11, 24
LOG_COLS = ["time", "elapsed_s", "ch", "state", "load", "U_mV", "I_mA", "T_C", "R_mOhm"]
STATE_NAME = {"DISCHARGE1": "initial discharge", "REST1": "rest", "CHARGE": "charge", "REST2": "rest",
              "DISCHARGE2": "capacity discharge", "REST3": "rest", "CHARGE3": "final charge"}
STATE_COLOR = {"DISCHARGE1": "#f6e3c8", "REST1": "#eeeeee", "CHARGE": "#d8ecd8", "REST2": "#eeeeee",
               "DISCHARGE2": "#f9d9d4", "REST3": "#eeeeee", "CHARGE3": "#d8ecd8"}

plt.rcParams.update({"font.size": 7.5, "axes.titlesize": 9, "axes.labelsize": 8,
                     "legend.fontsize": 7, "xtick.labelsize": 7.5, "ytick.labelsize": 7.5,
                     "axes.grid": True, "grid.alpha": 0.3, "pdf.fonttype": 42})


# ------------------------------------------------------------------ helpers ---
def num(x):
    try:
        v = float(x)
        return None if np.isnan(v) else v
    except (TypeError, ValueError):
        return None


def f(x, nd=0, unit=""):
    """Formatted number, '–' when missing."""
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "–"
    s = f"{x:.{nd}f}"
    return f"{s} {unit}" if unit else s


def short(cycler):
    return cycler[-2:]               # 00AC4D02 -> "02", 00A59BFD -> "FD"


def pos(r):
    return f"{short(r['cycler'])}.{r['ch']}"


def tstr(dt):
    return dt.strftime("%Y-%m-%d %H:%M") if dt else "–"


def thin(n_max, *arrays):
    step = max(1, int(np.ceil(len(arrays[0]) / n_max)))
    return [a[::step] for a in arrays]


def hours(h):
    if h is None:
        return "–"
    m = int(round(h * 60))
    return f"{m // 60} h {m % 60:02d} min"


# ------------------------------------------------------------------ input ---
def log_path(name):
    """A log named in results.csv (bare file name) or given on the command line: as given if it
    exists, else in DATA_DIR."""
    return name if os.path.exists(name) else os.path.join(DATA_DIR, os.path.basename(name))


def load_results(path):
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["ch"] = int(r["ch"])
        r["t_start"] = datetime.fromisoformat(r["start"])
        for k in ("capacity_mAh", "energy_Wh", "R_dc_mOhm", "R_min_mOhm", "R_max_mOhm", "R_n", "R_pulse_s",
                  "I_load_mA", "t_discharge_h", "U_ocv_full_mV", "charge_mAh", "t_charge_h",
                  "predischarge_mAh", "T_max_C", "empty_mV"):
            r[k] = num(r.get(k))
    apply_placement(rows)
    return rows


def load_placement(path=PLACEMENT_FILE):
    """placement.csv: run start (log time) -> {(cycler short name, ch): cell_id}."""
    runs = []
    if not os.path.exists(path):
        return runs
    with open(path, newline="") as fh:
        for row in csv.DictReader(line for line in fh if not line.startswith("#")):
            cells = {(k.split(".")[0], int(k.split(".")[1])): v.strip() for k, v in row.items()
                     if k != "start" and v and v.strip()}
            runs.append((datetime.fromisoformat(row["start"]), cells))
    return runs


def apply_placement(rows, path=PLACEMENT_FILE):
    """Fill the empty cell_id of results.csv rows from placement.csv (nearest run start within
    PLACEMENT_WINDOW_MIN); a different non-empty cell_id in results.csv is kept and reported."""
    runs = load_placement(path)
    for r in rows:
        near = [(abs((t - r["t_start"]).total_seconds()), cells) for t, cells in runs]
        near = [x for x in near if x[0] <= PLACEMENT_WINDOW_MIN * 60]
        if not near:
            continue
        cid = min(near, key=lambda x: x[0])[1].get((short(r["cycler"]), r["ch"]), "")
        if not r.get("cell_id"):
            r["cell_id"] = cid
        elif cid and cid != r["cell_id"]:
            print(f"  WARNING: {r['log']} ch{r['ch']}: results.csv says {r['cell_id']}, {path} says {cid}")


def select(rows, args):
    rows = [r for r in rows if r.get("cell_id")]
    if args.cells:
        rows = [r for r in rows if any(fnmatch.fnmatchcase(r["cell_id"], p) for p in args.cells)]
    if args.logs:
        names = {os.path.basename(x) for x in args.logs}
        rows = [r for r in rows if r["log"] in names]
    elif not args.cells:                         # default: newest log of every cycler
        newest = {}
        for r in rows:
            if r["cycler"] not in newest or r["t_start"] > newest[r["cycler"]][0]:
                newest[r["cycler"]] = (r["t_start"], r["log"])
        logs = {v[1] for v in newest.values()}
        rows = [r for r in rows if r["log"] in logs]
    return sorted(rows, key=lambda r: (r["t_start"].date(), r["cell_id"]))


# ------------------------------------------------------------ log analysis ---
def integrate(I, U, dt_h, sign):
    """Charge [mAh] and energy [Wh] of the samples (rectangle rule, as cycling.py does)."""
    i = np.clip(sign * I, 0, None)
    return float(np.sum(i * dt_h)), float(np.sum(i * U / 1000 * dt_h) / 1000)


def analyse(df, ch):
    """Curves and values of one channel of a cycling log."""
    d = df[df.ch == ch]
    if d.empty:
        return None
    t = d.elapsed_s.to_numpy(float)
    st = d.state.to_numpy()
    U = d.U_mV.to_numpy(float)
    I = d.I_mA.to_numpy(float)
    T = d.T_C.to_numpy(float)
    load = d.load.to_numpy()
    R = d.R_mOhm.to_numpy(float)
    dt_h = np.diff(t, prepend=t[0]) / 3600
    a = {"t_h": (t - t[0]) / 3600, "U": U, "I": I, "T": T, "state": st,
         "t_first": datetime.fromisoformat(d.time.iloc[0]), "t_last": datetime.fromisoformat(d.time.iloc[-1])}

    def seg(name):
        return np.flatnonzero(st == name)

    def dur_h(idx):
        return (t[idx[-1]] - t[idx[0]]) / 3600 if idx.size > 1 else None

    def on_load(idx):
        """Samples under load, without the R pulses (load OFF) and the sample after each pulse."""
        on = load[idx] == 1
        return idx[on & np.concatenate(([True], on[:-1]))]

    i1 = seg("DISCHARGE1")
    if i1.size:
        a["pre_mAh"], _ = integrate(I[i1], U[i1], dt_h[i1], -1)
        on = on_load(i1)
        a["pre_start_mV"] = U[i1[0]]
        a["pre_end_mV"] = U[on[-1]] if on.size else None
        a["pre_h"] = dur_h(i1)
    for name in ("REST1", "REST2", "REST3"):
        idx = seg(name)
        if idx.size:
            a[name] = {"min": (dur_h(idx) or 0) * 60, "U_start": U[idx[0]], "U_end": U[idx[-1]]}

    ic = seg("CHARGE")
    if ic.size:
        c = {"t_h": (t[ic] - t[ic[0]]) / 3600, "U": U[ic], "I": I[ic]}
        c["mAh"], c["Wh"] = integrate(I[ic], U[ic], dt_h[ic], +1)
        c["U_start"], c["I_end"] = U[ic[0]], I[ic[-1]]
        c["U_max"], c["T_max"] = U[ic].max(), T[ic].max()
        cv = np.flatnonzero(U[ic] >= c["U_max"] - CV_BAND_MV)
        k = cv[0] if cv.size else len(ic) - 1
        cc = np.flatnonzero((np.arange(len(ic)) < k) & (I[ic] > 100))
        c["I_cc"] = float(np.median(I[ic][cc])) if cc.size else None
        c["cc_h"], c["cv_h"] = c["t_h"][k], c["t_h"][-1] - c["t_h"][k]
        c["cc_mAh"], _ = integrate(I[ic[:k]], U[ic[:k]], dt_h[ic[:k]], +1)
        c["U_cv"] = float(np.median(U[ic][cv])) if cv.size else None
        a["chg"] = c

    i2 = seg("DISCHARGE2")
    if i2.size > 10:
        q = np.cumsum(np.clip(-I[i2], 0, None) * dt_h[i2])
        on = on_load(i2)
        dsc = {"t_h": (t[on] - t[i2[0]]) / 3600, "U": U[on], "I": I[on], "q": q[np.isin(i2, on)]}
        dsc["mAh"], dsc["Wh"] = integrate(I[i2], U[i2], dt_h[i2], -1)
        dsc["U_start"], dsc["U_end"] = U[on[0]], U[on[-1]]
        below = np.flatnonzero(U[on] <= 3000)
        dsc["mAh_3V0"] = float(dsc["q"][below[0]]) if below.size else None
        rm = ~np.isnan(R[i2])
        dsc["R_mAh"], dsc["R"] = q[rm], R[i2][rm]
        dsc["R_period_min"] = float(np.median(np.diff(t[i2][rm])) / 60) if rm.sum() >= 2 else None
        dsc["T_start"], dsc["T_max"] = T[i2[0]], T[i2].max()
        a["dis"] = dsc

    i3 = seg("CHARGE3")
    if i3.size:
        a["fin_mAh"], _ = integrate(I[i3], U[i3], dt_h[i3], +1)
        a["fin_h"] = dur_h(i3)
        a["fin_end_mV"] = U[i3[-1]]
    return a


def attach_logs(runs):
    """Analyse the log of every run (each log file read once)."""
    by_log = {}
    for r in runs:
        by_log.setdefault(r["log"], []).append(r)
    for name, rs in by_log.items():
        if not os.path.exists(log_path(name)):
            print(f"  WARNING: log {name} not found, protocol without log details")
            for r in rs:
                r["a"] = None
            continue
        df = pd.read_csv(log_path(name), usecols=LOG_COLS)
        for r in rs:
            r["a"] = analyse(df, r["ch"])


# --------------------------------------------------------------- page layout ---
class Page:
    """A4 page filled from top to bottom: text, tables and graphs (sizes in inches)."""
    M = 0.65                    # side margin

    def __init__(self, pdf, footer):
        self.pdf, self.footer = pdf, footer
        self.W, self.H = A4
        self.fig = plt.figure(figsize=A4)
        self.y = self.H - 0.6   # current top, from the bottom of the page

    def text(self, s, size=8, weight="normal", gap=0.06, color="black"):
        width = int((self.W - 2 * self.M) * 72 / (size * 0.52))
        lines = []
        for par in s.split("\n"):
            lines += textwrap.wrap(par, width, subsequent_indent="   ") if par else [""]
        self.fig.text(self.M / self.W, self.y / self.H, "\n".join(lines), va="top", ha="left",
                      fontsize=size, weight=weight, color=color, linespacing=1.3)
        self.y -= len(lines) * size * 1.3 / 72 + gap

    def heading(self, s):
        self.y -= 0.1
        self.text(s, size=10.5, weight="bold", gap=0.08)

    def table(self, header, rows, col_w, fs=7.5, row_h=0.2, gap=0.15, left_cols=(0,), bold_cells=()):
        hl = max(str(x).count("\n") + 1 for x in header) if header else 0
        h = (len(rows) + hl) * row_h
        ax = self.fig.add_axes([self.M / self.W, (self.y - h) / self.H, (self.W - 2 * self.M) / self.W, h / self.H])
        ax.axis("off")
        w = np.array(col_w, float)
        tb = ax.table(cellText=rows, colLabels=header, colWidths=list(w / w.sum()), bbox=[0, 0, 1, 1],
                      cellLoc="center")
        tb.auto_set_font_size(False)
        tb.set_fontsize(fs)
        off = 1 if header else 0
        for (i, j), cell in tb.get_celld().items():
            cell.set_linewidth(0.4)
            cell.set_edgecolor("#9a9a9a")
            cell.PAD = 0.03
            cell.set_height(hl if header and i == 0 else 1)     # bbox scaling keeps the ratios
            if header and i == 0:
                cell.set_facecolor("#dfe6f0")
                cell.set_text_props(weight="bold")
                continue
            if j in left_cols:
                cell.get_text().set_ha("left")
                cell._loc = "left"
            if (i - off, j) in bold_cells:
                cell.set_text_props(weight="bold")
        self.y -= h + gap

    def graph(self, height, left=0.6, right=0.6, bottom=0.42, top=0.3, gap=0.1):
        ax = self.fig.add_axes([(self.M + left) / self.W, (self.y - height + bottom) / self.H,
                                (self.W - 2 * self.M - left - right) / self.W, (height - bottom - top) / self.H])
        self.y -= height + gap
        return ax

    def finish(self, page_no, pages):
        self.fig.text(self.M / self.W, 0.35 / self.H, self.footer, fontsize=6.5, color="#666666")
        self.fig.text(1 - self.M / self.W, 0.35 / self.H, f"page {page_no}/{pages}", fontsize=6.5,
                      color="#666666", ha="right")
        self.pdf.savefig(self.fig)
        plt.close(self.fig)


# ------------------------------------------------------------------- graphs ---
def plot_u_i(ax, t, U, I, title, xlabel, i_label, t_max):
    t, U, I = thin(3000, t, U, I)
    ax.plot(t, U / 1000, color="tab:blue", lw=1.0)
    ax.set_ylabel("voltage U [V]", color="tab:blue")
    ax.tick_params(axis="y", colors="tab:blue")
    ax.set_xlabel(xlabel)
    ax.set_xlim(0, max(t_max, t[-1]))
    ax.set_ylim(*U_RANGE_V)
    ax2 = ax.twinx()
    ax2.plot(t, I, color="tab:red", lw=1.0)
    ax2.set_ylabel(i_label, color="tab:red")
    ax2.tick_params(axis="y", colors="tab:red")
    ax2.grid(False)
    ax2.set_ylim(*I_RANGE_MA)
    ax.set_title(title)


def plot_resistance(ax, d, r):
    ax.plot(d["R_mAh"], d["R"], "o-", ms=2.5, lw=0.8, color="tab:purple")
    if r["R_dc_mOhm"] is not None:
        ax.axhline(r["R_dc_mOhm"], color="black", lw=0.8, ls="--")
        ax.text(0.01, r["R_dc_mOhm"], f" median {f(r['R_dc_mOhm'], 1)} mΩ", va="bottom", fontsize=7,
                transform=ax.get_yaxis_transform())
    ax.set_xlim(0, max(3600, d["R_mAh"][-1] if len(d["R_mAh"]) else 0))
    ax.set_ylim(*R_RANGE_MOHM)
    ax.set_xlabel("discharged capacity [mAh]")
    ax.set_ylabel("DC resistance R [mΩ]")
    ax.set_title(f"DC internal resistance during the capacity discharge ({len(d['R'])} measurements, "
                 f"load OFF {f(r['R_pulse_s'])} s)")


def plot_overview(ax, a):
    th, U, I, st = a["t_h"], a["U"], a["I"], a["state"]
    change = np.flatnonzero(st[1:] != st[:-1]) + 1
    bounds = np.concatenate(([0], change, [len(st)]))
    for s0, s1 in zip(bounds[:-1], bounds[1:]):
        ax.axvspan(th[s0], th[s1 - 1], color=STATE_COLOR.get(st[s0], "#ffffff"), lw=0, zorder=0)
        if th[s1 - 1] - th[s0] > 0.07 * th[-1]:
            ax.text((th[s0] + th[s1 - 1]) / 2, 0.97, STATE_NAME.get(st[s0], st[s0]), ha="center", va="top",
                    transform=ax.get_xaxis_transform(), fontsize=6.5, color="#555555")
    tt, uu, ii = thin(4000, th, U, I)
    ax.plot(tt, uu / 1000, color="tab:blue", lw=0.8)
    ax.set_ylabel("voltage U [V]", color="tab:blue")
    ax.tick_params(axis="y", colors="tab:blue")
    ax.set_xlabel("time from start [h]")
    ax.set_xlim(0, max(T_WHOLE_H, th[-1]))
    ax.set_ylim(*U_RANGE_V)
    ax2 = ax.twinx()
    ax2.plot(tt, np.abs(ii), color="tab:red", lw=0.6, alpha=0.8)
    ax2.set_ylim(*I_RANGE_MA)
    ax2.set_ylabel("current |I| [mA]", color="tab:red")
    ax2.tick_params(axis="y", colors="tab:red")
    ax2.grid(False)
    ax.set_title("Whole test")


# ---------------------------------------------------------------- protocol ---
def procedure(r, a):
    c, d = a.get("chg", {}), a.get("dis", {})
    per = d.get("R_period_min")
    return "\n".join([
        f"1. Initial discharge with the load to {f(a.get('pre_end_mV'))} mV under load (defined start state), "
        f"rest {f(a.get('REST1', {}).get('min'))} min.",
        f"2. Charge with the BQ24103 charger (CC/CV to 4.2 V, CC current {f(c.get('I_cc'))} mA); full when "
        f"U ≥ {FULL_MV} mV and I ≤ {FULL_MA} mA; rest {f(a.get('REST2', {}).get('min'))} min, then the "
        f"open-circuit voltage is read.",
        f"3. Capacity discharge with a resistive load (mean current {f(r['I_load_mA'])} mA) to "
        f"{f(r['empty_mV'])} mV under load. Capacity and energy are the integrals of current and power.",
        f"4. DC internal resistance during the discharge: load OFF for {f(r['R_pulse_s'])} s"
        f"{f' every {f(per)} min' if per else ''}, R = ΔU / ΔI, result = median. Includes contacts, wiring and "
        f"the sense resistor of the channel.",
        f"5. Rest {f(a.get('REST3', {}).get('min'))} min (voltage recovery), final charge to "
        f"≈ {f(a.get('fin_end_mV'))} mV under charge (transport state).",
    ])


def protocol(path, r, args, footer):
    a = r["a"] or {}
    c, d = a.get("chg"), a.get("dis")
    cid = r["cell_id"]
    cap = r["capacity_mAh"]
    with PdfPages(path) as pdf:
        info = pdf.infodict()
        info["Title"] = f"Cell test report {cid}"
        info["Creator"] = "LiIon4cycler report.py"
        pages = 2 if (c or d) else 1

        # ---- page 1: values
        p = Page(pdf, footer)
        p.text("Li-ion cell test report", size=10, color="#555555", gap=0.02)
        p.text(cid, size=22, weight="bold", gap=0.04)
        sub = [x for x in (args.type, f"rated capacity {f(args.nominal)} mAh" if args.nominal else None) if x]
        p.text(f"Tested {r['t_start']:%Y-%m-%d}" + (" · " + ", ".join(sub) if sub else ""), size=9, gap=0.12)

        line = f"Capacity  {f(cap)} mAh"
        if args.nominal and cap:
            line += f"   ({f(cap / args.nominal * 100, 1)} % of rated)"
        p.text(line, size=18, weight="bold", gap=0.03)
        p.text(f"discharge from full charge to {f(r['empty_mV'] / 1000 if r['empty_mV'] else None, 2)} V at "
               f"{f(r['I_load_mA'])} mA · energy {f(r['energy_Wh'], 2)} Wh · DC resistance "
               f"{f(r['R_dc_mOhm'], 1)} mΩ · status {r['status']}", size=8.5, gap=0.1)

        p.heading("Charge and discharge")
        cc, dd = c or {}, d or {}
        r_rng = f"{f(r['R_min_mOhm'])}–{f(r['R_max_mOhm'])}" if r["R_min_mOhm"] is not None else "–"
        rest2, rest3 = a.get("REST2", {}), a.get("REST3", {})
        u_mean = r["energy_Wh"] / cap * 1e6 if cap and r["energy_Wh"] else None
        rows = [
            ["Charged capacity", f"{f(r['charge_mAh'])} mAh", "Discharged capacity", f"{f(cap)} mAh"],
            ["Charged energy", f"{f(cc.get('Wh'), 2)} Wh", "Discharged energy", f"{f(r['energy_Wh'], 2)} Wh"],
            ["Start voltage", f"{f(cc.get('U_start'))} mV", "Start voltage (under load)",
             f"{f(dd.get('U_start'))} mV"],
            ["CC current", f"{f(cc.get('I_cc'))} mA", "Mean current", f"{f(r['I_load_mA'])} mA"],
            ["CC phase", f"{hours(cc.get('cc_h'))}, {f(cc.get('cc_mAh'))} mAh",
             "End voltage (under load)", f"{f(dd.get('U_end'))} mV"],
            ["CV phase", f"{hours(cc.get('cv_h'))} at {f(cc.get('U_cv'))} mV",
             "Mean voltage (energy / capacity)", f"{f(u_mean)} mV"],
            ["End current", f"{f(cc.get('I_end'))} mA", "Capacity to 3.0 V", f"{f(dd.get('mAh_3V0'))} mAh"],
            ["Charge time", hours(r["t_charge_h"]), "Discharge time", hours(r["t_discharge_h"])],
            ["Open-circuit voltage after rest", f"{f(r['U_ocv_full_mV'])} mV ({f(rest2.get('min'))} min)",
             "Voltage after rest", f"{f(rest3.get('U_end'))} mV ({f(rest3.get('min'))} min)"],
            ["Max. temperature", f"{f(cc.get('T_max'), 1)} °C", "Max. temperature", f"{f(r['T_max_C'], 1)} °C"],
            ["", "", "DC resistance (median)", f"{f(r['R_dc_mOhm'], 1)} mΩ"],
            ["", "", "DC resistance min–max (n)", f"{r_rng} mΩ ({f(r['R_n'])})"],
        ]
        p.table(["Charge", "", "Capacity discharge", ""], rows, [1.9, 1.6, 2.0, 1.6], left_cols=(0, 2),
                bold_cells={(0, 1), (0, 3)})
        p.text("The charge starts from the defined start state after the initial discharge, not from an empty "
               "cell, so the charged capacity is smaller than the discharged one.", size=7, color="#444444")

        p.heading("Other test phases")
        p.table(None, [
            ["Initial discharge", f"{f(a.get('pre_start_mV'))} → {f(a.get('pre_end_mV'))} mV under load, "
                                  f"{f(a.get('pre_mAh'))} mAh, {hours(a.get('pre_h'))}"],
            ["Final charge (transport state)", f"{f(a.get('fin_mAh'))} mAh, {hours(a.get('fin_h'))}, "
                                               f"stopped at {f(a.get('fin_end_mV'))} mV under charge"],
            ["Temperature during discharge",
             f"{f(dd.get('T_start'), 1)} °C at start, max {f(dd.get('T_max'), 1)} °C"],
        ], [2.2, 4.9], left_cols=(0, 1))

        p.heading("Test")
        cal = "calibrated against Rigol DM3058" if r.get("calibrated") == "yes" \
            else f"calibration: {r.get('calibrated') or '–'}"
        p.table(None, [
            ["Cell", cid],
            ["Tester", f"LiIon4cycler, cycler {r['cycler']}, channel {r['ch']} (position {pos(r)})"],
            ["Measurement", f"BQ34Z100 gauge (FW {r.get('gauge_fw') or '–'}), {cal}"],
            ["Test start – end (UTC)", f"{tstr(a.get('t_first') or r['t_start'])} – {tstr(a.get('t_last'))}"],
            ["Log", r["log"]],
        ], [2.2, 4.9], left_cols=(0, 1))
        if a:
            p.text("Procedure (cycling.py):", size=8, weight="bold", gap=0.03)
            p.text(procedure(r, a), size=7.5)
        if d and cap and abs(d["mAh"] - cap) > 0.01 * cap:
            p.text(f"Warning: capacity from the log {f(d['mAh'])} mAh differs from results.csv {f(cap)} mAh.",
                   size=7.5, color="#b00000")
        p.finish(1, pages)
        if pages == 1:
            return

        # ---- page 2: graphs
        p = Page(pdf, footer)
        p.text(f"{cid}: charge and discharge", size=13, weight="bold", gap=0.1)
        if c:
            plot_u_i(p.graph(2.55), c["t_h"], c["U"], c["I"],
                     f"Charge: {f(r['charge_mAh'])} mAh in {hours(r['t_charge_h'])}",
                     "time from charge start [h]", "charge current I [mA]", T_CHARGE_H)
        if d:
            plot_u_i(p.graph(2.55), d["t_h"], d["U"], -d["I"],
                     f"Capacity discharge: {f(cap)} mAh in {hours(r['t_discharge_h'])} (R pulses removed)",
                     "time from discharge start [h]", "discharge current I [mA]", T_DISCHARGE_H)
            if len(d["R"]):
                plot_resistance(p.graph(2.4), d, r)
        plot_overview(p.graph(2.45), a)
        p.finish(2, pages)


# --------------------------------------------------------------------- main ---
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="*", help="cycling_*.csv logs whose cells get a protocol (default: newest run)")
    ap.add_argument("--cells", nargs="+", metavar="ID", help="cell IDs or patterns (FC*, FC0?)")
    ap.add_argument("--results", default=RESULTS_FILE)
    ap.add_argument("--out", default=OUT_DIR, help=f"output directory (default {OUT_DIR})")
    ap.add_argument("--type", help="cell type, e.g. 'LG MJ1'")
    ap.add_argument("--nominal", type=float, help="rated capacity [mAh]")
    args = ap.parse_args()

    runs = select(load_results(args.results), args)
    if not runs:
        sys.exit(f"no run with a cell_id found in {args.results} for the selection")
    print(f"{len(runs)} cells from {', '.join(sorted({r['log'] for r in runs}))}")
    attach_logs(runs)
    os.makedirs(os.path.join(args.out, "protocols"), exist_ok=True)
    footer = f"LiIon4cycler · report.py · generated {datetime.now():%Y-%m-%d %H:%M}"
    for r in runs:
        path = os.path.join(args.out, "protocols", f"{r['cell_id']}_{r['t_start']:%Y%m%d}.pdf")
        protocol(path, r, args, footer)
        print(f"  {path}  {pos(r)}  {f(r['capacity_mAh'])} mAh  {r['status']}")


if __name__ == "__main__":
    main()
