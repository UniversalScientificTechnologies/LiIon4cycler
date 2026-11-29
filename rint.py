#!/usr/bin/env python3
"""Quick DC internal resistance test of the 4 cells of one cycler (~35 s for all 4 at once).

Sequence (all channels together, chargers OFF):
  1. OCV: one readout of every cell at rest
  2. load ON for --settle s (default 10): the gauge wakes up, the voltage under load settles
  3. --pulses times (default 4): read U_on/I_on under load, load OFF, read U_off/I_off exactly
     --off s later (default 3 s, as cycling.py), load ON again for --on s (default 3)
     R = (U_off - U_on) / (I_off - I_on)
  4. loads OFF; result = median of the pulses (also min, max, std)
Total: settle + pulses * (off + on) = 10 + 4 * 6 = 34 s; the cell loses ~3 mAh.

Like the R of cycling.py, R includes contacts, wires and the sense resistor of the channel, and it is
measured with the same 3 s OFF time.  The load is ON for seconds instead of minutes, so the voltage
under load is less polarised and R comes out somewhat lower than R_dc of cycling.py: compare
results of this test only with each other.  R of a cell depends on its state of charge: measure at a
rest voltage of 3.4-4.0 V (warning outside), where R is nearly constant.

Typical use: screening of a batch, re-measuring a cell on another channel, checking a contact
(take the cell out and in again and repeat), or a reference cell moved through all channels.

Output (in data/):
  rint_results.csv   one line per cell and test (appended): time, cycler, channel (02.3 ...), cell,
                     OCV, R median/min/max/std, number of pulses, load current, the single R values
  rint_SERIAL_YYYYmmdd_HHMMSS.csv   every readout of the test (log)

Usage:
  ./rint.py --cells FC01,FC02,FC03,FC04   cells on ch0..ch3 (empty = no cell id)
  ./rint.py --cycler 9BFD --cells ,,A7,   several cyclers: select one; only ch2 has an ID
  ./rint.py --pulses 6 --settle 20        more pulses, longer settle
  ./rint.py --channels 2,3                test only ch2 and ch3
Channels without a cell (gauge not responding, or OCV < 2000 mV) are skipped; a channel whose gauge
stops responding during the test is dropped (its load OFF), the others continue.
"""
import argparse
import csv
import os
import statistics
import sys
import time
from datetime import datetime

import hwtest as hw
from cycling import CHANNELS, Chargers, Loads, read_cell

SETTLE_S = 10.0         # load ON before the first pulse
PULSES = 4              # number of R pulses
OFF_S = 3.0             # load OFF time per pulse (as cycling.py RINT_OFF_S)
ON_S = 3.0              # load ON time between pulses
OFF_MIN_S = 1.5         # shorter: the 1 s gauge values would still include the load-ON period
MIN_DI_MA = 100         # current step needed for a valid pulse
NO_CELL_MV = 2000       # OCV below: no cell in the slot
OCV_RANGE_MV = (3400, 4000)     # R nearly constant here; outside a warning
RESULTS_FILE = hw.data_path("rint_results.csv")
RESULT_COLUMNS = ["time", "cycler", "ch", "position", "cell_id", "OCV_mV", "T_C", "R_mOhm", "R_min_mOhm",
                  "R_max_mOhm", "R_std_mOhm", "n", "I_load_mA", "U_load_mV", "settle_s", "off_s", "on_s",
                  "calibrated", "R_values_mOhm", "note"]


def write_results(rows, path=RESULTS_FILE):
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=RESULT_COLUMNS, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerows(rows)


def run(bus, args):
    ids = (args.cells.split(",") + [""] * 4)[:4] if args.cells else [""] * 4
    chans = [int(c) for c in args.channels.split(",")] if args.channels else list(CHANNELS)
    short = args.serial[-2:]
    chargers = Chargers()                       # all chargers OFF
    loads = Loads(bus)                          # all loads OFF
    stamp = datetime.now()
    logname = stamp.strftime(f"rint_{args.serial}_%Y%m%d_%H%M%S.csv")
    logf = open(hw.data_path(logname), "w", newline="")
    log = csv.writer(logf)
    log.writerow(["time", "elapsed_s", "ch", "phase", "load", "U_mV", "I_mA", "T_C", "R_mOhm", "cal"])
    t0 = time.time()

    def read(ch, phase, load_on, r=""):
        d = read_cell(bus, ch)
        log.writerow([datetime.now().isoformat(timespec="milliseconds"), round(time.time() - t0, 2), ch, phase,
                      int(load_on), d["U_mV"], d["I_mA"], d["T_C"], r, int(d["cal"])])
        return d

    res = {}
    failed = {}                                 # ch -> error text; its load is OFF, no further pulses
    try:
        for ch in chans:                        # 1. OCV at rest
            try:
                d = read(ch, "OCV", False)
            except OSError as e:                # the gauge is powered by the cell: no cell = no answer
                print(f"  ch{ch}: gauge not responding ({e}) - no cell in the slot? skipped")
                continue
            if d["U_mV"] < NO_CELL_MV:
                print(f"  ch{ch}: no cell ({d['U_mV']} mV), skipped")
                continue
            note = ""
            if not OCV_RANGE_MV[0] <= d["U_mV"] <= OCV_RANGE_MV[1]:
                note = f"OCV outside {OCV_RANGE_MV[0]}-{OCV_RANGE_MV[1]} mV"
                print(f"  ch{ch}: WARNING: {note} ({d['U_mV']} mV), R depends on the state of charge here")
            res[ch] = {"OCV": d["U_mV"], "T": d["T_C"], "R": [], "I": [], "U": [], "note": note}
        if not res:
            print("No cell found.")
            return 1
        tested = list(res)

        def fail(ch, phase, e):
            loads.set(ch, False)
            failed[ch] = f"read error in {phase}: {e}"
            print(f"  ch{ch}: {failed[ch]} - load OFF, channel dropped")
        print(f"Cycler {args.serial}: testing " + ", ".join(f"ch{ch} {ids[ch] or '-'}" for ch in tested)
              + f"; {args.settle:g} s settle + {args.pulses} x ({args.off:g} s OFF + {args.on:g} s ON)")

        for ch in tested:                       # 2. load ON, settle
            loads.set(ch, True)
        time.sleep(args.settle)

        for n in range(args.pulses):            # 3. pulses
            t_off, on = {}, {}
            for ch in [c for c in tested if c not in failed]:
                try:
                    d = read(ch, f"ON{n + 1}", True)
                except OSError as e:
                    fail(ch, f"ON{n + 1}", e)
                    continue
                on[ch] = d
                loads.set(ch, False)
                t_off[ch] = time.time()
            for ch in [c for c in tested if c in t_off]:
                time.sleep(max(0.0, t_off[ch] + args.off - time.time()))
                try:
                    d = read(ch, f"OFF{n + 1}", False)
                except OSError as e:
                    fail(ch, f"OFF{n + 1}", e)
                    continue
                loads.set(ch, True)
                i_off = d["I_mA"] if d["I_inst"] else 0
                di = i_off - on[ch]["I_mA"]
                if abs(di) >= MIN_DI_MA:
                    r = round((d["U_mV"] - on[ch]["U_mV"]) / di * 1000, 1)
                    res[ch]["R"].append(r)
                    res[ch]["I"].append(-on[ch]["I_mA"])
                    res[ch]["U"].append(on[ch]["U_mV"])
                    log.writerow([datetime.now().isoformat(timespec="milliseconds"), round(time.time() - t0, 2),
                                  ch, f"R{n + 1}", 1, "", "", "", r, ""])
                else:
                    print(f"  ch{ch}: pulse {n + 1}: current step only {di} mA, no R")
            print(f"  pulse {n + 1}/{args.pulses}: " + "  ".join(
                f"ch{ch} {res[ch]['R'][-1] if res[ch]['R'] else '-'} mOhm" for ch in tested if ch not in failed))
            if all(ch in failed for ch in tested):
                print("All channels dropped.")
                break
            if n < args.pulses - 1:
                time.sleep(args.on)
    finally:
        try:
            loads.all_off()
        except OSError as e:
            print(f"WARNING: could not switch loads OFF ({e}) - LOADS MAY STILL BE ON, power-cycle I2CPWM01!")
        chargers.all_off()
        try:
            hw.mux_select(bus, None)
        except OSError:
            pass
        logf.close()

    for ch, msg in failed.items():
        res[ch]["note"] = "; ".join(x for x in (res[ch]["note"], msg) if x)
    rows = []
    print(f"\nResults ({RESULTS_FILE}, log {logname}):")
    for ch, a in res.items():
        R = a["R"]
        row = {"time": stamp.isoformat(timespec="seconds"), "cycler": args.serial, "ch": ch,
               "position": f"{short}.{ch}", "cell_id": ids[ch], "OCV_mV": a["OCV"], "T_C": a["T"],
               "n": len(R), "settle_s": args.settle, "off_s": args.off, "on_s": args.on,
               "calibrated": "yes" if ch in getattr(bus, "cal", {}) else "no", "note": a["note"],
               "R_values_mOhm": " ".join(f"{r:g}" for r in R)}
        if R:
            row.update(R_mOhm=round(statistics.median(R), 1), R_min_mOhm=min(R), R_max_mOhm=max(R),
                       R_std_mOhm=round(statistics.stdev(R), 1) if len(R) > 1 else "",
                       I_load_mA=round(statistics.mean(a["I"])), U_load_mV=round(statistics.mean(a["U"])))
        rows.append(row)
        print(f"  {short}.{ch} {ids[ch] or '-':<8} OCV {a['OCV']} mV  R {row.get('R_mOhm', '-')} mOhm "
              f"(min {row.get('R_min_mOhm', '-')}, max {row.get('R_max_mOhm', '-')}, n {len(R)}, "
              f"I {row.get('I_load_mA', '-')} mA)" + (f"  {a['note']}" if a["note"] else ""))
    write_results(rows)
    print(f"Total {time.time() - t0:.0f} s")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cells", metavar="ID0,ID1,ID2,ID3", help="cell labels of ch0..ch3")
    ap.add_argument("--channels", metavar="LIST", help="channels to test, e.g. 2,3 (default all)")
    ap.add_argument("--pulses", type=int, default=PULSES, help=f"number of R pulses (default {PULSES})")
    ap.add_argument("--settle", type=float, default=SETTLE_S, metavar="S",
                    help=f"load ON before the first pulse in seconds (default {SETTLE_S:g})")
    ap.add_argument("--off", type=float, default=OFF_S, metavar="S",
                    help=f"load OFF time per pulse in seconds (default {OFF_S:g}, min {OFF_MIN_S:g})")
    ap.add_argument("--on", type=float, default=ON_S, metavar="S",
                    help=f"load ON time between pulses in seconds (default {ON_S:g})")
    hw.add_cycler_arg(ap)
    args = ap.parse_args()
    if args.off < OFF_MIN_S:
        ap.error(f"--off must be at least {OFF_MIN_S:g} s")
    if args.pulses < 1:
        ap.error("--pulses must be at least 1")
    bus, args.serial = hw.open_cycler(args, auto=True)
    try:
        return run(bus, args)
    except KeyboardInterrupt:
        print("\nInterrupted by user (loads and chargers OFF)")
        return 130


if __name__ == "__main__":
    sys.exit(main())
