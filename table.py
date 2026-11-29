#!/usr/bin/env python3
"""Values for the cell table (section "4 Capacity and DC resistance"), from results.csv and the logs.

Output: reports/table/<name>.csv, one row per cell, columns in the order of the table:
   A Date                    test start (log time, UTC), dd.mm.yyyy
   B Station ID              cycler.slot as on the bench (02.3 ... FD.0)
   C Charge capacity [mAh]   charge of the test (CHARGE). It starts after the initial discharge to only
                             --empty-pre (3.5 V), so it is NOT the charge from empty: the coulombic
                             efficiency charge/discharge is not meaningful (~74 %).
   D Discharge capacity [mAh]  capacity discharge (DISCHARGE2) to --empty (2.5 V), as in results.csv
   E U0 [V]                  last sample of the pulse with the load OFF
   F U1 under load [V]       last sample under load before the load was switched OFF
   G Pulse current [A]       current step of the pulse (I0 - I1)
   H DC resistance [mOhm]    median of R = (U0 - U1) / (I0 - I1) over the pulses of the capacity discharge
                             with U1 (under load) in --volts (default 3.0-4.0 V)
   I DC resistance corr. FC [mOhm]    H minus the channel offset from the FC batch
   J DC resistance corr. swap [mOhm]  H minus the channel offset from the earlier runs with cells on
                             several channels (r_offsets.csv, written by ./channel_offsets.py with the
                             same voltage range): R as measured by the average channel.  The common
                             resistance of the fixture and the scatter of the contact are not removed.
   K DC resistance corr. contact [mOhm]  R of the cell with the contact removed, assuming the contact
                             (fixture) resistance is constant during the measurement: every pulse is fitted
                             as R = C + k * f(DoD), where f is the common shape of the rise of R with the
                             depth of discharge (median of the selected cells, 0 at 30-60 %, 1 at 85-95 %),
                             C the constant part (contact + constant part of the cell) and k the rise of
                             the cell.  K = k * (median H / median k): the cell's R in proportion to its
                             rise, scaled to the level of the batch.  Relative differences between cells
                             are real (under the assumption), the absolute level is not (needs one
                             four-wire reference measurement).
   L deviation corr. contact [%]  k / median k - 1 (screening: limit e.g. +-15 %)
   M R rise k [mOhm]         k of the fit, with N its standard error
   N R rise k std. error [mOhm]
   O series R [mOhm]         H - K: the part of H not explained by the cell (contact etc.)
   P DC resistance uncertainty [mOhm]  standard uncertainty of H: 1.2533 * sigma / sqrt(n), sigma =
                             1.4826 * MAD of the pulses used
   Q R std 40-60 % [mOhm]    standard deviation of R of the pulses in --window (shows a drift of the
                             contact during the measurement, e.g. FC25, FC29)
then: cell, median / min / max of R in --window and the number of its pulses, the number of pulses in
--volts, R_dc of results.csv (median of ALL pulses, for comparison), time, discharged charge and
depth of discharge of the table's pulse.

U0/U1/I (E-G) are those of the --window pulse (default 40-60 % of the discharged capacity) whose R is
nearest the window median.  Every pulse is computed from the log samples (not the R column of the
log); all of them are in reports/table/<name>_pulses.csv, also corrected.  Voltages are measured on
the board, i.e. R includes contacts, wires and the shunt of the channel (POZNATKY.md).

Graphs (SVG and PNG, reports/table/<name>_*):
  _dc       DC resistance of every cell and per channel: measured, corrected FC, corrected swap
  _curves   R of every pulse vs the voltage under load, measured and the corrections, by channel

Same selection as report.py:
  ./table.py --cells 'FC*'               all runs of the matching cells (quote the *)
  ./table.py cycling_A.csv cycling_B.csv cells of the given logs
  ./table.py --cells 'FC*' --name batch1 output reports/table/batch1.csv
  ./table.py --cells 'FC*' --volts 3.2 3.9   median of the pulses with 3.2 V <= U1 <= 3.9 V
  ./table.py --cells 'FC*' --window 45 55  table's pulse between 45 and 55 % of the discharged capacity
"""
import argparse
import csv
import os
import re
import sys

import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

import report as rp  # noqa: E402

COLS = ["Date", "Station ID", "Charge capacity [mAh]", "Discharge capacity [mAh]", "U0 [V]",
        "U1 under load [V]", "Pulse current [A]", "DC resistance [mOhm]",
        "DC resistance corr. FC [mOhm]", "DC resistance corr. swap [mOhm]",
        "DC resistance corr. contact [mOhm]", "deviation corr. contact [%]", "R rise k [mOhm]",
        "R rise k std. error [mOhm]", "series R [mOhm]",
        "DC resistance uncertainty [mOhm]", "R std 40-60 % [mOhm]",
        "cell", "R window median [mOhm]", "R window min [mOhm]", "R window max [mOhm]", "window pulses",
        "pulses in voltage range", "R_dc results.csv [mOhm]", "pulse after [min]", "discharged at pulse [mAh]",
        "DoD at pulse [%]"]
PULSE_COLS = ["cell", "date", "station", "pulse", "after [min]", "discharged [mAh]", "DoD [%]", "window",
              "in voltage range", "U1 load [mV]", "I1 load [mA]", "U0 off [mV]", "I0 off [mA]", "OFF samples",
              "pulse current [mA]", "R [mOhm]", "R corr. FC [mOhm]", "R corr. swap [mOhm]",
              "R corr. contact [mOhm]"]
MIN_DI_MA = 50              # smaller current step: no R
VOLTS = (3.0, 4.0)          # default range of U1 (under load) of the pulses for the DC resistance [V]
OFFSETS_FILE = "r_offsets.csv"
LOG_COLS = ["elapsed_s", "ch", "state", "load", "U_mV", "I_mA"]
CHANNELS = ["02.3", "02.2", "02.1", "02.0", "FD.3", "FD.2", "FD.1", "FD.0"]
CH_COLORS = dict(zip(CHANNELS, ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728",
                                "#9467bd", "#8c564b", "#e377c2", "#17becf"]))
VARIANTS = [("raw", "measured", "#555555"), ("fc", "corrected FC", "#d62728"), ("swap", "corrected swap", "#1f77b4"),
            ("contact", "corrected contact", "#2ca02c")]
DOD_BINS = np.arange(0, 100.01, 2.5)        # template of the rise of R with the depth of discharge
FIT_DOD = (5, 97)                           # pulses used for the fit R = C + k * f(DoD) [%]


def load_offsets(path=OFFSETS_FILE):
    """r_offsets.csv -> {channel: {"fc": offset, "swap": offset}} [mOhm]; {} without the file."""
    if not os.path.exists(path):
        print(f"  WARNING: {path} not found (./channel_offsets.py), no corrected DC resistance")
        return {}
    with open(path, newline="") as fh:
        return {row["channel"]: {k: rp.num(row[k]) for k in ("fc", "swap")}
                for row in csv.DictReader(line for line in fh if not line.startswith("#"))}


def pulses(df, ch):
    """All R pulses of the capacity discharge (DISCHARGE2), computed from the log samples:
    U1/I1 = last sample under load before the load was switched OFF, U0/I0 = last sample of the
    OFF period; R = (U0 - U1) / (I0 - I1).  Only complete pulses (load ON before and after)."""
    d = df[(df.ch == ch) & (df.state == "DISCHARGE2")]
    if d.empty:
        return []
    t, U, I = d.elapsed_s.to_numpy(float), d.U_mV.to_numpy(float), d.I_mA.to_numpy(float)
    load = d.load.to_numpy()
    q = np.cumsum(np.clip(-I, 0, None) * np.diff(t, prepend=t[0]) / 3600)
    edge = np.diff(np.concatenate(([1], load, [1])))
    out = []
    for a, b in zip(np.flatnonzero(edge == -1), np.flatnonzero(edge == 1)):   # OFF samples a..b-1
        if a == 0 or b >= len(load):
            continue                                                         # incomplete pulse
        j, k = a - 1, b - 1
        di = I[k] - I[j]
        if abs(di) < MIN_DI_MA:
            continue
        out.append({"t_min": (t[k] - t[0]) / 60, "q_mAh": q[j], "n_off": b - a, "U1": U[j], "I1": I[j],
                    "U0": U[k], "I0": I[k], "I": di, "R": (U[k] - U[j]) / di * 1000})
    return out


def in_volts(p, volts):
    return volts[0] * 1000 <= p["U1"] <= volts[1] * 1000


def r_median(ps, volts=VOLTS):
    """Median R of the pulses with U1 in volts, its standard uncertainty and the number of pulses."""
    R = np.array([p["R"] for p in ps if in_volts(p, volts)])
    if not R.size:
        return None, None, 0
    med = float(np.median(R))
    return med, 1.2533 * 1.4826 * float(np.median(np.abs(R - med))) / np.sqrt(R.size), int(R.size)


def read_log(name, cache):
    if name not in cache:
        path = rp.log_path(name)
        cache[name] = pd.read_csv(path, usecols=LOG_COLS) if os.path.exists(path) else None
    return cache[name]


def rise_template(cells):
    """Common shape f(DoD) of R: median over the cells of R - R(30-60 %), per DoD bin, normalised to
    1 at 85-95 %.  Returns (bin centres, f) without empty bins."""
    ctr = (DOD_BINS[:-1] + DOD_BINS[1:]) / 2
    prof = []
    for ps in cells:
        d = np.array([p["dod"] for p in ps])
        R = np.array([p["R"] for p in ps])
        mid = (d >= 30) & (d <= 60)
        if not mid.any():
            continue
        m0 = np.median(R[mid])
        prof.append([np.median(R[(d >= a) & (d < b)]) - m0 if ((d >= a) & (d < b)).any() else np.nan
                     for a, b in zip(DOD_BINS[:-1], DOD_BINS[1:])])
    if len(prof) < 3:
        return None
    f = np.nanmedian(np.array(prof), axis=0)
    ok = ~np.isnan(f)
    ctr, f = ctr[ok], f[ok]
    f = np.array([np.median(f[max(0, i - 1):i + 2]) for i in range(len(f))])    # running median of 3
    end = (ctr >= 85) & (ctr <= 95)
    return (ctr, f / np.mean(f[end])) if end.any() and np.mean(f[end]) > 0 else None


def fit_rise(ps, tmpl):
    """Robust fit of the pulses: R = C + k * f(DoD).  Returns C, k, standard error of k [mOhm]."""
    if tmpl is None:
        return None, None, None
    d = np.array([p["dod"] for p in ps])
    R = np.array([p["R"] for p in ps])
    m = (d >= FIT_DOD[0]) & (d <= FIT_DOD[1])
    if m.sum() < 10:
        return None, None, None
    A = np.c_[np.ones(m.sum()), np.interp(d[m], *tmpl)]
    w = np.ones(m.sum())
    for _ in range(6):                                   # Huber weights: outlying pulses count less
        b = np.linalg.lstsq(A * w[:, None], R[m] * w, rcond=None)[0]
        e = R[m] - A @ b
        sig = 1.4826 * np.median(np.abs(e)) or 1e-6
        w = np.sqrt(np.minimum(1, 1.5 * sig / np.maximum(np.abs(e), 1e-9)))
    se = sig * np.sqrt(np.linalg.inv(A.T @ A)[1, 1])
    return float(b[0]), float(b[1]), float(se)


# ------------------------------------------------------------------ graphs ---
def plot_dc(path, cells, volts, title):
    """DC resistance of every cell (top) and per channel (bottom): measured and both corrections."""
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(max(12, 0.32 * len(cells)), 9), gridspec_kw={"height_ratios": [3, 2]})
    x = np.arange(len(cells))
    for n, (k, label, col) in enumerate(VARIANTS):
        v = np.array([c[k] if c[k] is not None else np.nan for c in cells])
        if np.all(np.isnan(v)):
            continue
        a1.plot(x + (n - 1.5) * 0.18, v, "o", ms=5, color=col,
                label=f"{label}: mean {np.nanmean(v):.1f}, σ {np.nanstd(v, ddof=1):.1f}, "
                      f"range {np.nanmin(v):.1f}–{np.nanmax(v):.1f} mΩ")
        a1.axhline(np.nanmean(v), color=col, lw=0.6, ls="--")
    for i, c in enumerate(cells):
        a1.vlines(i, min(c[k] for k, _, _ in VARIANTS if c[k] is not None),
                  max(c[k] for k, _, _ in VARIANTS if c[k] is not None), color="#bbbbbb", lw=0.8, zorder=0)
    a1.set_xticks(x)
    a1.set_xticklabels([f"{c['id']} {c['pos']}" for c in cells], rotation=90, fontsize=7)
    a1.set_xlim(-0.7, len(cells) - 0.3)
    a1.set_ylabel("DC resistance [mΩ]")
    a1.set_title(f"DC resistance (median of the pulses at U under load {volts[0]:g}–{volts[1]:g} V) – {title}")
    a1.grid(axis="y", alpha=0.3)
    a1.legend(fontsize=8, loc="upper right")

    for n, (k, label, col) in enumerate(VARIANTS):
        for j, ch in enumerate(CHANNELS):
            v = [c[k] for c in cells if c["pos"] == ch and c[k] is not None]
            if v:
                xs = j + (n - 1.5) * 0.2 + np.linspace(-0.05, 0.05, len(v))
                a2.plot(xs, v, "o", ms=4, color=col, alpha=0.8, label=label if j == 0 else None)
                a2.hlines(np.mean(v), j + (n - 1.5) * 0.2 - 0.08, j + (n - 1.5) * 0.2 + 0.08, color=col, lw=2)
    a2.set_xticks(range(len(CHANNELS)))
    a2.set_xticklabels(CHANNELS)
    a2.set_xlim(-0.6, len(CHANNELS) - 0.4)
    a2.set_ylabel("DC resistance [mΩ]")
    a2.set_title("per channel (bar = mean of the channel)", fontsize=10)
    a2.grid(axis="y", alpha=0.3)
    a2.legend(fontsize=8, ncol=4, loc="upper right")
    fig.tight_layout()
    for ext in ("svg", "png"):
        fig.savefig(f"{path}.{ext}", dpi=110)
    plt.close(fig)


def plot_curves(path, cells, volts, title):
    """R of every pulse vs the voltage under load: measured and both corrections, colour = channel."""
    fig, axes = plt.subplots(1, len(VARIANTS), figsize=(6 * len(VARIANTS), 6), sharey=True)
    for ax, (k, label, _) in zip(axes, VARIANTS):
        for c in cells:
            off = 0 if k == "raw" else c["series"] if k == "contact" else c["off"].get(k)
            if off is None:
                continue
            U = np.array([p["U1"] for p in c["ps"]]) / 1000
            R = np.array([p["R"] for p in c["ps"]]) - off
            ax.plot(U, R, "-", lw=0.8, alpha=0.7, color=CH_COLORS.get(c["pos"], "black"))
        ax.axvspan(volts[0], volts[1], color="#888888", alpha=0.12)
        ax.set_xlim(4.2, 2.5)
        ax.set_ylim(40, 220)
        ax.set_xlabel("voltage under load U1 [V]")
        ax.set_title(label)
        ax.grid(alpha=0.3)
    axes[0].set_ylabel("R of the pulse [mΩ]")
    for ch in CHANNELS:
        axes[0].plot([], [], color=CH_COLORS[ch], label=ch)
    axes[0].legend(fontsize=8, ncol=2, title="channel", loc="upper left")
    fig.suptitle(f"R of every pulse of the capacity discharge (shaded: {volts[0]:g}–{volts[1]:g} V, used for "
                 f"the median) – {title}")
    fig.tight_layout()
    for ext in ("svg", "png"):
        fig.savefig(f"{path}.{ext}", dpi=110)
    plt.close(fig)


# -------------------------------------------------------------------- main ---
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="*", help="cycling_*.csv logs whose cells are exported (default: newest run)")
    ap.add_argument("--cells", nargs="+", metavar="ID", help="cell IDs or patterns (FC*, FC0?)")
    ap.add_argument("--results", default=rp.RESULTS_FILE)
    ap.add_argument("--out", default=rp.OUT_DIR, help=f"output directory (default {rp.OUT_DIR})")
    ap.add_argument("--name", help="file name (default: first-last cell, e.g. FC01-FC40)")
    ap.add_argument("--volts", nargs=2, type=float, default=list(VOLTS), metavar=("FROM", "TO"),
                    help="pulses for the DC resistance: voltage under load [V] (default 3.0 4.0)")
    ap.add_argument("--window", nargs=2, type=float, default=[40, 60], metavar=("FROM", "TO"),
                    help="table's pulse: discharged charge in %% of the cell's capacity (default 40 60)")
    args = ap.parse_args()

    runs = rp.select(rp.load_results(args.results), args)
    if not runs:
        sys.exit(f"no run with a cell_id found in {args.results} for the selection")
    runs.sort(key=lambda r: (r["cell_id"], r["t_start"]))
    logs = {}
    offsets = load_offsets()
    rows, prow, cells = [], [], []
    for r in runs:                                       # pass 1: pulses of every cell
        df = read_log(r["log"], logs)
        ps = pulses(df, r["ch"]) if df is not None else []
        if not ps:
            print(f"  WARNING: {r['cell_id']}: no R pulse found in {r['log']}")
        cap = r["capacity_mAh"] or (max(p["q_mAh"] for p in ps) if ps else None)
        for p in ps:
            p["dod"] = p["q_mAh"] / cap * 100 if cap else None
            p["win"] = p["dod"] is not None and args.window[0] <= p["dod"] <= args.window[1]
        pos = rp.pos(r)
        med, u_med, n_v = r_median(ps, args.volts)
        off = offsets.get(pos, {})
        corr = {k: med - off[k] if med is not None and off.get(k) is not None else None for k in ("fc", "swap")}
        cells.append({"r": r, "id": r["cell_id"], "pos": pos, "raw": med, "u_med": u_med, "n_v": n_v, **corr,
                      "ps": [p for p in ps if p["dod"] is not None], "off": off})

    # contact correction: R = C + k * f(DoD) with a common shape f; K = k scaled to the batch level
    tmpl = rise_template([c["ps"] for c in cells])
    for c in cells:
        c["C"], c["k"], c["k_se"] = fit_rise(c["ps"], tmpl)
    ks = [c["k"] for c in cells if c["k"] is not None and c["k"] > 0]
    raws = [c["raw"] for c in cells if c["raw"] is not None]
    k_med = float(np.median(ks)) if ks else None
    scale = float(np.median(raws)) / k_med if ks and raws else None
    for c in cells:
        ok = c["k"] is not None and scale is not None
        c["contact"] = c["k"] * scale if ok else None
        c["dev"] = (c["k"] / k_med - 1) * 100 if ok else None
        c["series"] = c["raw"] - c["contact"] if ok and c["raw"] is not None else None
    if tmpl is None:
        print("  WARNING: too few cells for the rise template, no contact correction")

    for c in cells:                                      # pass 2: rows
        r, ps, pos, off = c["r"], c["ps"], c["pos"], c["off"]
        win = [p for p in ps if p["win"]]
        if ps and not win:
            print(f"  WARNING: {r['cell_id']}: no pulse in {args.window[0]:g}-{args.window[1]:g} %")
        Rw = np.array([p["R"] for p in win])
        med_w = float(np.median(Rw)) if win else None
        # U0/U1/I for the table: the window pulse whose R is nearest the window median
        p = min(win, key=lambda p: abs(p["R"] - med_w)) if win else {}
        g = lambda k, sc=1, nd=0: rp.f(p[k] / sc, nd) if k in p else rp.f(None)  # noqa: E731
        rows.append([f"{r['t_start']:%d.%m.%Y}", pos, rp.f(r["charge_mAh"]), rp.f(r["capacity_mAh"]),
                     g("U0", 1000, 4), g("U1", 1000, 4), g("I", 1000, 3), rp.f(c["raw"], 1),
                     rp.f(c["fc"], 1), rp.f(c["swap"], 1),
                     rp.f(c["contact"], 1), rp.f(c["dev"], 1), rp.f(c["k"], 1), rp.f(c["k_se"], 1),
                     rp.f(c["series"], 1), rp.f(c["u_med"], 1),
                     rp.f(float(Rw.std(ddof=1)) if len(win) > 1 else None, 1),
                     r["cell_id"], rp.f(med_w, 1), rp.f(Rw.min() if win else None, 1),
                     rp.f(Rw.max() if win else None, 1), len(win), c["n_v"], rp.f(r["R_dc_mOhm"], 1),
                     g("t_min", 1, 1), g("q_mAh"), g("dod", 1, 1)])
        for n, p in enumerate(ps, 1):
            prow.append([r["cell_id"], f"{r['t_start']:%d.%m.%Y}", pos, n, rp.f(p["t_min"], 1), rp.f(p["q_mAh"]),
                         rp.f(p["dod"], 1), int(p["win"]), int(in_volts(p, args.volts)), rp.f(p["U1"]),
                         rp.f(p["I1"]), rp.f(p["U0"]), rp.f(p["I0"]), p["n_off"], rp.f(p["I"]), rp.f(p["R"], 1),
                         *[rp.f(p["R"] - off[k] if off.get(k) is not None else None, 1) for k in ("fc", "swap")],
                         rp.f(p["R"] - c["series"] if c["series"] is not None else None, 1)])

    ids = [r["cell_id"] for r in runs]
    name = args.name or (ids[0] if len(set(ids)) == 1 else f"{ids[0]}-{ids[-1]}")
    base = os.path.join(args.out, "table", re.sub(r"[^\w.-]", "_", name))
    os.makedirs(os.path.dirname(base), exist_ok=True)
    for path, cols, data in ((base + ".csv", COLS, rows), (base + "_pulses.csv", PULSE_COLS, prow)):
        with open(path, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            w.writerows(data)
    plot_dc(base + "_dc", cells, args.volts, name)
    plot_curves(base + "_curves", cells, args.volts, name)

    print(f"  DC resistance: median of the pulses with {args.volts[0]:g} V <= U under load <= {args.volts[1]:g} V")
    show = [17, 1, 7, 8, 9, 10, 11, 12, 13]
    for row in [COLS] + rows:
        print("  " + "  ".join(f"{str(row[i]):>{min(len(COLS[i]), 10)}}" for i in show))
    for k, label, _ in VARIANTS:
        v = [c[k] for c in cells if c[k] is not None]
        if len(v) > 1:
            print(f"  {label:>15}: mean {np.mean(v):.1f}  σ {np.std(v, ddof=1):.1f}  range {min(v):.1f}–{max(v):.1f} mΩ")
    print(f"  {base}.csv\n  {base}_pulses.csv  (every pulse)\n  {base}_dc.svg/.png  {base}_curves.svg/.png")


if __name__ == "__main__":
    main()
