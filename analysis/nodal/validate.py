"""Nodal model against recorded IE wind constraint: the 2025 step-by-step build-up, 2021 to 2025, and six sensitivities.

Usage: python analysis/nodal/validate.py        (about 35 minutes on four cores; needs fetch.py 2021 2022 2023 2024 2025)
Writes analysis/output/nodal/{runs,zones,months,circuits}.csv.
"""
import pandas as pd

from dispatch import INPUTS, Options, run, summary

OUT = INPUTS.parent / "analysis" / "output" / "nodal"
START = dict(boundary=False, weather=False, outages=False, transformers=False, controllable=False, commitment=False,
             ties="free", connected=False)
STEPS = [("Trial set-up", {}),
         ("+ recorded trade, hydro, curtailment and minimum units", dict(boundary=True)),
         ("+ ERA5 wind at each farm", dict(weather=True)),
         ("+ 2025 outage programme", dict(outages=True)),
         ("+ grid transformers", dict(transformers=True)),
         ("+ uncontrollable farms stay on", dict(controllable=True)),
         ("+ cross-border 110 kV ties at zero flow", dict(ties="open")),
         ("+ only committed units redispatch", dict(commitment=True)),
         ("+ farms only from their connection (full model)", dict(connected=True))]

LOUTH = (("DRYBRIDGE", "LOUTHA"), ("MEATH HILL", "LOUTHB"))


def jobs():
    now = dict(START)
    for name, change in STEPS:
        now |= change
        yield 2025, name, Options(**now)
    for year in (2021, 2022, 2023, 2024):
        yield year, "Full model", Options()
    yield 2025, "Full model, intact network", Options(outages=False)
    yield 2025, "Full model, post-contingency limit 100% of rating", Options(n1_limit=1.0)
    yield 2025, "Full model, cuts by constraint group", Options(group=0.5)
    yield 2025, "Full model, EirGrid's published groups", Options(group=0.5, published=True)
    yield 2025, "Full model, two 110 kV lines open at Louth", Options(opened=LOUTH)
    yield 2025, "Full model, Kinnegad-Mullingar 110 kV open", Options(opened=(("KINNEGAD", "MULLINGAR"),))


def recorded_zones(year):
    """Recorded constraint of controllable wind by zone, % of available (annual column of zonal_dd_percentages.csv)."""
    z = pd.read_csv(INPUTS / "zonal_dd_percentages.csv", header=None)
    col = 1 + 13 * (year - 2020)
    zones, out = None, {}
    for r in z.iloc[1:].itertuples(index=False):
        if str(r[0]).strip() == "Constraints":
            out[zones] = float(str(r[col]).strip("%"))
        elif str(r[0]).strip() in ("MID", "NE", "NW", "SE", "SW", "W"):
            zones = str(r[0]).strip()
        elif str(r[0]).strip() not in ("Curtailments", "Curtailment"):
            zones = "other"
    out.pop("other", None)
    return out


def tables(results):
    """Tidy tables from {(year, name): run(...) result}."""
    runs, zones, months, circuits = [], [], [], []
    for (year, name), r in results.items():
        s = summary(r)
        runs.append((year, name, s["model %"], s["recorded %"], s["daily correlation"], s["overload left GWh"], s["failed"]))
        rec = recorded_zones(year)
        zones += [(year, name, z, v, rec.get(z)) for z, v in s["zones"].items()]
        months += [(year, name, m, a, b) for m, (a, b) in enumerate(zip(s["months"], s["recorded months"]), 1)]
        circuits += [(year, name, *k, v) for k, v in r[2].most_common(15)]
    return {"runs": pd.DataFrame(runs, columns=["year", "run", "model_pct", "recorded_pct", "daily_correlation",
                                                "overload_left_gwh", "hours_failed"]).round(3),
            "zones": pd.DataFrame(zones, columns=["year", "run", "zone", "model_pct", "recorded_pct"]),
            "months": pd.DataFrame(months, columns=["year", "run", "month", "model_pct", "recorded_pct"]),
            "circuits": pd.DataFrame(circuits, columns=["year", "run", "circuit", "on_loss_of", "hours_binding"])}


if __name__ == "__main__":
    done = {}
    for year, name, opt in jobs():
        done[year, name] = run(year, opt)
        print(year, name, {k: v for k, v in summary(done[year, name]).items() if k.endswith("%")}, flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    for k, t in tables(done).items():
        t.to_csv(OUT / f"{k}.csv", index=False)
