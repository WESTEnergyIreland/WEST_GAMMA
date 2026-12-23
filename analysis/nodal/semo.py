"""Constraint and curtailment by wind farm from SEMO's public reports, which stay online for about 60 days.

Usage: python analysis/nodal/semo.py FOLDER     downloads what SEMO has online now into FOLDER, then writes
                                                analysis/output/nodal/semo_stations.csv for the farms in semo_units.csv
"""
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

LIST, FILES = "https://reports.sem-o.com/api/v1/documents/static-reports?", "https://reports.sem-o.com/documents/"
# dispatch instructions (D+1, D+4), availability, metering, transmission outages
REPORTS = ["BM-037", "BM-038", "BM-101", "BM-086", "BM-088"]
HERE = Path(__file__).parent
FIELD = re.compile(r'(\w+)="([^"]*)"')


def fetch(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for report in REPORTS:
        page, pages = 1, 1
        while page <= pages:
            ask = urllib.parse.urlencode(dict(DPuG_ID=report, page_size=100, page=page, sort_by="PublishTime", order_by="ASC"))
            found = json.load(urllib.request.urlopen(LIST + ask, timeout=60))
            pages = found["pagination"]["totalPages"]
            for item in found["items"]:
                path = folder / Path(item["ResourceName"]).name
                if not path.exists():
                    path.write_bytes(urllib.request.urlopen(FILES + urllib.parse.quote(item["ResourceName"]), timeout=60).read())
                    time.sleep(0.1)
            page += 1


def read(folder, pattern, keys, units):
    rows = []
    for path in sorted(folder.glob(pattern)):
        for line in path.open():
            if 'ROW="' in line:
                r = dict(FIELD.findall(line))
                if r.get("ResourceName") in units:
                    rows.append([r.get(k) for k in keys])
    return pd.DataFrame(rows, columns=keys)


def limits(orders, times):
    """Local (LOCL) and system (CURL) limits in force at each time, MW; infinite when released (LCLO, CRLO) or not set."""
    local = system = np.inf
    at, held = [np.datetime64("1900-01-01")], [(np.inf, np.inf)]
    for t, mw, code in orders:
        if code == "LOCL":
            local = mw
        elif code == "LCLO":
            local = np.inf
        elif code == "CURL":
            system = mw
        elif code == "CRLO":
            system = np.inf
        else:
            continue
        at.append(np.datetime64(t))
        held.append((local, system))
    held = np.array(held)[np.searchsorted(np.array(at, dtype="datetime64[ns]"), times.values, side="right") - 1]
    return held[:, 0], held[:, 1]


def split(available, local, system):
    """Constraint, then curtailment of what is left, MW."""
    constraint = np.clip(available - local, 0, None)
    return constraint, np.clip(np.minimum(available, local) - system, 0, None)


def by_unit(folder, units):
    """5-minute times and, for each unit, available, constrained, curtailed and metered MW and whether a local limit is on."""
    keys = ["EffTime", "InstrIssueTime", "ResourceName", "DispatchInstructionMW", "InstructionCombinationCode"]
    orders = pd.concat([read(folder, f"PUB_DailyDispatchInstr{d}_*", keys, units) for d in ("D1", "D4")])
    orders = orders.drop_duplicates().assign(EffTime=lambda d: pd.to_datetime(d.EffTime),
                                             InstrIssueTime=lambda d: pd.to_datetime(d.InstrIssueTime),
                                             mw=lambda d: d.DispatchInstructionMW.astype(float))
    half = {}
    for name, pattern, field in (("available", "PUB_AvgOutturnAvail_*", "AvgOutturnAvail"),
                                 ("metered", "PUB_DailyMeterDataD1_*", "MeteredMW")):
        d = read(folder, pattern, ["StartTime", "ResourceName", field], units)
        d = d.drop_duplicates(["StartTime", "ResourceName"], keep="last")
        half[name] = d.assign(StartTime=pd.to_datetime(d.StartTime), v=d[field].astype(float)).pivot(
            index="StartTime", columns="ResourceName", values="v")
    first = max(half["metered"].index.min().ceil("D"), half["available"].index.min().ceil("D"))
    times = pd.date_range(first, half["metered"].index.max().ceil("D"), freq="5min", inclusive="left")
    out = {}
    for u in units:
        mine = orders[orders.ResourceName == u].sort_values(["EffTime", "InstrIssueTime"], kind="stable")
        local, system = limits(zip(mine.EffTime, mine.mw, mine.InstructionCombinationCode), times)
        a = half["available"][u].reindex(times, method="ffill", limit=5).fillna(0).values
        con, cur = split(a, local, system)
        # the metering report gives MWh per half hour, not MW: twice its value matches output under a limit
        m = 2 * half["metered"][u].reindex(times, method="ffill", limit=5).values
        out[u] = a, con, cur, m, np.isfinite(local)
    return times, out


def observed(folder, target):
    """Hourly availability by farm, net of curtailment, for `Options(observed=target)`, on local clock hours, with the
    constraint and curtailment of all the units in semo_farms.csv, and the metered output of the power stations in
    semo_plant.csv by unit. SEMO's times are UTC."""
    farm = pd.read_csv(HERE / "semo_farms.csv").set_index("unit").farm
    times, units = by_unit(folder, farm.index)

    def local_hours(d):
        d.index = d.index.tz_localize("UTC").tz_convert("Europe/Dublin")
        d = d.resample("h").mean()
        d.index = d.index.tz_localize(None)
        return d[~d.index.duplicated()]

    def hourly(k):
        return local_hours(pd.DataFrame({u: v[k] for u, v in units.items()}, index=times)).T.groupby(farm).sum().T

    plant = pd.read_csv(HERE / "semo_plant.csv").unit
    m = read(folder, "PUB_DailyMeterDataD1_*", ["StartTime", "ResourceName", "MeteredMW"], set(plant))
    m = m.drop_duplicates(["StartTime", "ResourceName"], keep="last")
    m = m.assign(StartTime=pd.to_datetime(m.StartTime), v=2 * m.MeteredMW.astype(float))  # MWh per half hour to MW
    m = local_hours(m.pivot(index="StartTime", columns="ResourceName", values="v").clip(lower=0))

    a, con, cur = (hourly(k) for k in range(3))
    pd.to_pickle({"farms": a - cur, "cut": con, "constraint": con.sum(axis=1), "curtailment": cur.sum(axis=1),
                  "plant": m, "breakers": breakers(folder)}, target)


def breakers(folder):
    """Transmission breakers listed as open at noon (UTC) on each day, from the last list published for that day. The list
    covers planned and unplanned outages, unlike EirGrid's annual programme."""
    rows = {}
    for path in sorted(folder.glob("PUB_DailyTransOutageSchedule_*")):  # in order of publication
        text = path.read_text()
        day = pd.Timestamp(re.search(r' Date="([\d-]+)"', text)[1])
        noon = day + pd.Timedelta("12h")
        items = [dict(FIELD.findall(line)) for line in text.splitlines() if 'ROW="' in line]
        rows[day] = {r["EquipmentName"] for r in items
                     if pd.Timestamp(r["StartTime"]) <= noon < pd.Timestamp(r["EndTime"])}
    days = pd.date_range(min(rows), max(rows))
    held = pd.Series(rows).reindex(days).ffill()  # a day with no list keeps the one before
    return pd.DataFrame([(d, b) for d, names in held.items() for b in sorted(names)], columns=["day", "breaker"])


def stations(folder):
    units = pd.read_csv(HERE / "semo_units.csv").set_index("unit")
    times, parts = by_unit(folder, units.index)
    out = []
    for u, farm in units.iterrows():
        a, con, cur, m, limited = parts[u]
        on = limited & ~np.isnan(m)
        out.append((farm.zone, farm.station, a.max(), a.sum() / 12, con.sum() / 12, cur.sum() / 12,
                    (a - con - cur)[on].sum() / 12, m[on].sum() / 12))
    cols = ["available_mwh", "constraint_mwh", "curtailment_mwh", "expected_under_limit_mwh", "metered_under_limit_mwh"]
    t = pd.DataFrame(out, columns=["zone", "station", "highest_available_mw", *cols])
    t = t.groupby(["zone", "station"], sort=False).sum().reset_index()
    t.insert(3, "constraint_pct", (100 * t.constraint_mwh / t.available_mwh).round(1))
    t.insert(4, "curtailment_pct", (100 * t.curtailment_mwh / t.available_mwh).round(1))
    t.insert(0, "to", times[-1].date())
    t.insert(0, "from", times[0].date())
    return t.round(1)


if __name__ == "__main__":
    where = Path(sys.argv[1])
    fetch(where)
    observed(where, HERE.parents[1] / "Data_inputs" / "nodal_cache" / "observed_2026.pkl")
    stations(where).to_csv(HERE.parents[1] / "analysis" / "output" / "nodal" / "semo_stations.csv", index=False)
