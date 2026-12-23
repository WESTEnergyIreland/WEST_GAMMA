"""Station-by-station test, 24 October to 30 November 2026: SEMO's availability for each farm in place of the weather, the
outages that SEMO listed on those days, and the constraint each farm was actually instructed.

Usage: python analysis/nodal/window.py        (about six minutes; needs fetch.py 2026, then semo.py FOLDER)
Writes analysis/output/nodal/{window_runs,window_stations}.csv.
"""
from pathlib import Path

import pandas as pd

from dispatch import CACHE, INPUTS, Options, run

OUT = INPUTS.parent / "analysis" / "output" / "nodal"
SEEN = str(CACHE / "observed_2026.pkl")
RUNS = [("Assumed merit order", Options(observed=SEEN, plant=False)),
        ("Metered power stations", Options(observed=SEEN)),
        ("Metered power stations, EirGrid's annual outage programme", Options(observed=SEEN, breakers=False)),
        ("Metered power stations, intact network", Options(observed=SEEN, outages=False)),
        ("Metered power stations, post-contingency limit 100% of rating", Options(observed=SEEN, n1_limit=1.0)),
        ("Metered power stations, EirGrid's published groups", Options(observed=SEEN, group=0.5, published=True))]


def tables(results):
    seen = pd.read_pickle(SEEN)
    place = pd.read_csv(Path(__file__).with_name("controllable_2026.csv")).query("type == 'wind'").set_index("name")
    southwest = [f for f in seen["cut"] if place.zone[f] == "SW"]
    runs, stations = [], None
    for name, (hours, site, _, h) in results.items():
        cut, avail = seen["cut"].reindex(h.index), seen["farms"].reindex(h.index)
        up = avail[southwest] > 1
        wide = ((cut[southwest] > 0.02 * avail[southwest]) & up).sum(axis=1) > 0.5 * up.sum(axis=1)
        row = {"run": name, "model_pct": 100 * hours.wind_cut.sum() / h.av.sum(),
               "recorded_pct": 100 * cut.sum().sum() / h.av.sum(),
               "daily_correlation": hours.wind_cut.groupby(hours.index.normalize()).sum().corr(
                   cut.sum(axis=1).groupby(h.index.normalize()).sum()),
               "wide_hours": wide.sum(), "wide_model_gwh": hours.wind_cut[wide].sum() / 1e3,
               "wide_recorded_gwh": cut[wide].sum().sum() / 1e3, "other_model_gwh": hours.wind_cut[~wide].sum() / 1e3,
               "other_recorded_gwh": cut[~wide].sum().sum() / 1e3}
        t = site[(site.type == "wind") & site["name"].isin(cut.columns)]
        t = t.groupby("name")[["cut", "avail"]].sum()
        t = t.assign(zone=place.zone, station=place.node, recorded=cut.sum(), available=avail.sum())
        for z, g in t.groupby("zone"):
            row[z + "_model"], row[z + "_recorded"] = 100 * g.cut.sum() / g.avail.sum(), 100 * g.recorded.sum() / g.available.sum()
        runs.append(row)
        g = t.groupby(["zone", "station"])[["cut", "avail", "recorded", "available"]].sum()
        if stations is None:
            stations = pd.DataFrame({"available_mwh": g.available, "recorded_pct": 100 * g.recorded / g.available})
        stations[name] = 100 * g.cut / g.avail
    return pd.DataFrame(runs).round(2), stations.round(1).reset_index()


if __name__ == "__main__":
    runs, stations = tables({name: run(2026, opt) for name, opt in RUNS})
    runs.to_csv(OUT / "window_runs.csv", index=False)
    stations.to_csv(OUT / "window_stations.csv", index=False)
    print(runs.T.to_string())
