#!/usr/bin/env python3
"""Channel offsets of the DC resistance R_dc, for the correction in table.py.

Output: r_offsets.csv, one row per channel (02.3 ... FD.0), offset from the mean of the 8 channels [mOhm]
  swap   from the runs where the same cells were measured on several channels (cells that are not
         --batch, i.e. C1-C4, FD0-FD3, 41-44, runs 10.-19. 11. 2026): least squares fit of
         R = cell + channel + run (run effect per cycler), channel offsets summing to zero.  The
         original 02 ch3 board (polymer fuse, before 16. 11. 2026) is a separate channel and not used.
  fc     from the batch --batch (default FC*): every cell measured once, cells assigned to the
         channels at random, so the mean R of a channel minus the mean of all channels is its offset
         (assumes the cell differences average out; with 5 cells per channel the error is the
         spread of the channel / sqrt(5)).
plus their standard errors and the number of rows used.  R of a run is the median of its pulses with
the voltage under load in --volts (default 3.0-4.0 V), computed from the logs as in table.py.

Corrected R = measured R - offset (i.e. R as measured by the average channel).  Neither correction
removes the common resistance of the fixture (contacts, wires, shunt) nor the scatter of the contact
when a cell is inserted again.

Usage:
  ./channel_offsets.py                   writes r_offsets.csv
  ./channel_offsets.py --batch 'FC*'     batch for the fc offsets
  ./channel_offsets.py --volts 3.2 3.9   pulses used (must be the same as in table.py)
"""
import argparse
import csv
import fnmatch
import statistics as st
from datetime import datetime

import numpy as np

import report as rp
import table

CHANNELS = ["02.3", "02.2", "02.1", "02.0", "FD.3", "FD.2", "FD.1", "FD.0"]
OLD_02_CH3_UNTIL = datetime(2026, 11, 16, 12)       # 02 ch3 board replaced (POZNATKY.md)
OUT_FILE = "r_offsets.csv"


def channel(r):
    c = f"{rp.short(r['cycler'])}.{r['ch']}"
    return c + "old" if c == "02.3" and r["t_start"] < OLD_02_CH3_UNTIL else c


def swap_offsets(rows):
    """Fit R = cell + channel + run on rows of cells measured on several channels."""
    cells = sorted({r["cell_id"] for r in rows})
    runs = sorted({(rp.short(r["cycler"]), r["t_start"].date()) for r in rows})
    first = {}
    for cy, d in runs:
        first.setdefault(cy, (cy, d))
    cols = ([("cell", c) for c in cells] + [("ch", c) for c in CHANNELS[:-1]] + [("ch", "02.3old")]
            + [("run", x) for x in runs if x not in first.values()])
    idx = {c: i for i, c in enumerate(cols)}
    X = np.zeros((len(rows), len(cols)))
    y = np.array([r["R"] for r in rows])
    for i, r in enumerate(rows):
        X[i, idx[("cell", r["cell_id"])]] = 1
        c = channel(r)
        if c == CHANNELS[-1]:                       # sum of the 8 channel offsets = 0
            for k in CHANNELS[:-1]:
                X[i, idx[("ch", k)]] = -1
        else:
            X[i, idx[("ch", c)]] = 1
        run = (rp.short(r["cycler"]), r["t_start"].date())
        if ("run", run) in idx:
            X[i, idx[("run", run)]] = 1
    b, _, rank, _ = np.linalg.lstsq(X, y, rcond=None)
    s2 = float(((y - X @ b) ** 2).sum() / (len(y) - rank))
    cov = s2 * np.linalg.pinv(X.T @ X)
    k = [idx[("ch", c)] for c in CHANNELS[:-1]]
    off = {c: float(b[i]) for c, i in zip(CHANNELS[:-1], k)}
    se = {c: float(np.sqrt(cov[i, i])) for c, i in zip(CHANNELS[:-1], k)}
    off[CHANNELS[-1]] = -sum(off.values())
    se[CHANNELS[-1]] = float(np.sqrt(cov[np.ix_(k, k)].sum()))
    n = {c: sum(channel(r) == c for r in rows) for c in CHANNELS}
    return off, se, n, float(np.sqrt(s2))


def batch_offsets(rows):
    """Channel mean minus the mean of the channel means (every cell once, random assignment)."""
    by = {c: [r["R"] for r in rows if channel(r) == c] for c in CHANNELS}
    means = {c: st.mean(v) for c, v in by.items() if v}
    grand = st.mean(means.values())
    off = {c: means[c] - grand for c in means}
    se = {c: st.stdev(v) / np.sqrt(len(v)) if len(v) > 1 else None for c, v in by.items() if v}
    return off, se, {c: len(v) for c, v in by.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--batch", default="FC*", help="cells of the batch for the fc offsets (default FC*)")
    ap.add_argument("--results", default=rp.RESULTS_FILE)
    ap.add_argument("--out", default=OUT_FILE)
    ap.add_argument("--volts", nargs=2, type=float, default=list(table.VOLTS), metavar=("FROM", "TO"),
                    help="pulses used: voltage under load [V] (default 3.0 4.0, as table.py)")
    args = ap.parse_args()

    rows = [r for r in rp.load_results(args.results) if r.get("cell_id") and r["status"] == "OK"
            and r["empty_mV"] == 2500]
    logs = {}
    for r in rows:
        df = table.read_log(r["log"], logs)
        r["R"] = table.r_median(table.pulses(df, r["ch"]), args.volts)[0] if df is not None else None
    rows = [r for r in rows if r["R"] is not None]
    batch = [r for r in rows if fnmatch.fnmatchcase(r["cell_id"], args.batch)]
    other = [r for r in rows if r not in batch]
    s_off, s_se, s_n, s_res = swap_offsets(other)
    f_off, f_se, f_n = batch_offsets(batch)

    with open(args.out, "w", newline="") as fh:
        fh.write(f"# Channel offsets of R_dc from the mean of the 8 channels [mOhm]; corrected R = R - offset.\n"
                 f"# swap: fit R = cell + channel + run over {len(other)} measurements of cells measured on several channels"
                 f" (residual sd {s_res:.1f} mOhm).\n"
                 f"# R = median of the pulses at {args.volts[0]:g}-{args.volts[1]:g} V under load.\n"
                 f"# fc: channel mean - mean of channel means over the batch {args.batch} ({len(batch)} cells).\n"
                 f"# Written by channel_offsets.py {datetime.now():%Y-%m-%d %H:%M}.\n")
        w = csv.writer(fh)
        w.writerow(["channel", "swap", "swap_se", "swap_n", "fc", "fc_se", "fc_n"])
        for c in CHANNELS:
            w.writerow([c, rp.f(s_off[c], 1), rp.f(s_se[c], 1), s_n[c], rp.f(f_off.get(c), 1),
                        rp.f(f_se.get(c), 1), f_n.get(c, 0)])
    print(f"{'channel':>8} {'swap':>14} {'fc':>14}")
    for c in CHANNELS:
        print(f"{c:>8} {s_off[c]:+7.1f} ± {s_se[c]:4.1f} {f_off[c]:+7.1f} ± {f_se[c]:4.1f}")
    print(f"  {args.out}")


if __name__ == "__main__":
    main()
