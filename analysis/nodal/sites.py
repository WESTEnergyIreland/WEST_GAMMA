"""Where wind and solar farms sit on the network, and how much each could produce hour by hour."""
import difflib
import json
import re
from collections import deque
from pathlib import Path

import numpy as np
import pandas as pd

from fetch import CACHE
from network import NI_WIND_OWNERS, norm

INPUTS = CACHE.parent
# spelling, then nodes built since the end-2024 study case, placed at the neighbouring station they connect to
NODE_ALIAS = {"CATHALEENSFALL": "CATHFALL", "STONESTOWN": "DERRYCARNEY", "DROMBEG": "TRALEE", "MULGEETH": "DUNFIRT",
              "TIMAHOE": "DERRYIRON", "RATHNASKILLOGE": "DUNGARVAN", "KNOCKDRIN": "DERRYIRON", "RATTIN": "KINNEGAD",
              "TIMONEY": "IKERRIN", "BENDINSTOWN": "KELLIS", "GORTALEVA": "CASHLA"}


def locate(case, nodes):
    """Bus of each named 110 kV node as a dictionary."""
    bus = case.bus
    hv = bus[(bus.kv >= 110) & (bus.index > 0) & (bus.index < 70000) & (bus.ide != 4)].sort_values("kv")
    names = {}
    for i, n in hv.name.items():
        names.setdefault(norm(n), i)

    def find(node):
        key = norm(re.sub(r"\d+ ?kV", "", str(node)))
        key = NODE_ALIAS.get(key, key)
        if key in names:
            return names[key]
        for k, i in names.items():
            if len(k) >= 4 and (key.startswith(k) or k.startswith(key)):
                return i
        close = difflib.get_close_matches(key, names, 1, 0.75)
        return names[close[0]] if close else np.nan

    return {n: find(n) for n in pd.unique(pd.Series(nodes))}


def farms(case):
    """Connected IE wind and solar farms (EirGrid ECP-GSS-1 generation list) with the bus of their 110 kV node."""
    g = pd.read_excel(INPUTS / "ECP-GSS-1-IE-Generation-List.xlsx", header=1).iloc[:, :10]
    g.columns = "name area node type so status process mec control priority".split()
    g["mec"] = pd.to_numeric(g.mec, errors="coerce")
    g = g.dropna(subset=["node", "mec"])
    g = g[g.status.astype(str).str.strip().str.lower() == "connected"]
    g["type"] = np.where(g.type.str.lower().str.contains("wind"), "wind",
                         np.where(g.type.str.lower().str.contains("solar"), "solar", "other"))
    g = g[g.type != "other"]
    g["bus"] = g.node.map(locate(case, g.node))
    zone = pd.read_csv(INPUTS / "area_zone_map.csv").set_index("area").zone
    g["zone"] = g.area.map(zone)
    # EirGrid's dispatch down regions differ from the ECP areas at these stations (its own farm list, controllable_2026.csv)
    g.loc[g.node.isin(["Corderry", "Garvagh", "Sliabh Bawn"]), "zone"] = "W"
    g.loc[g.node == "Barrymore", "zone"] = "SE"
    g.loc[g.node == "Moneypoint", "zone"] = "W"
    g["controllable"] = g.control.astype(str).str.strip() == "Y"
    return g.reset_index(drop=True)


def controllable_2026(case):
    """EirGrid's own list of controllable farms at the end of 2026, by dispatch down region and station
    (controllable_2026.csv), with the uncontrollable farms of `farms`."""
    f = pd.read_csv(Path(__file__).with_name("controllable_2026.csv"))
    f["bus"] = f.node.map(locate(case, f.node))
    f["controllable"] = True
    rest = farms(case)
    rest = rest[~rest.controllable & (rest.type == "wind")]
    return pd.concat([f, rest], ignore_index=True)[["name", "node", "type", "mec", "zone", "controllable", "bus"]]


def built(names, day):
    """Share of each farm's capacity in service on a day: a straight line between the two dates in farm_connections.csv.
    Farms that are not in that file were connected by July 2022 and are in service throughout."""
    c = pd.read_csv(Path(__file__).with_name("farm_connections.csv"), parse_dates=["start", "full"]).set_index("name")
    c = c.reindex(names)
    share = (day - c.start) / (c.full - c.start)
    return share.clip(0, 1).fillna(1.0).values


def ni_wind(case):
    g = case.gen[case.gen.owner.isin(NI_WIND_OWNERS)]
    return g.groupby("bus").pmax.sum()


def coordinates(case):
    """Latitude and longitude per bus: by station name, otherwise that of the electrically nearest named station."""
    sites = json.loads((CACHE / "stations.json").read_text())
    by_name = {}
    for _, name, _, _, lat, lon in sites["s"]:
        by_name.setdefault(norm(name), (lat, lon))
    bus = case.bus

    def look(name):
        k = norm(re.sub(r"(_[A-Z]\d?|\d+)$", "", str(name)))
        if len(k) < 3:
            return None
        if k in by_name:
            return by_name[k]
        return next((v for q, v in by_name.items() if min(len(q), len(k)) >= 5 and (q.startswith(k) or k.startswith(q))),
                    None)

    known = {i: look(n) for i, n in bus.name[(bus.kv >= 110)].items()}
    known = {i: v for i, v in known.items() if v}
    adj = {}
    for f, t in zip(case.branch.f, case.branch.t):
        adj.setdefault(f, []).append(t)
        adj.setdefault(t, []).append(f)
    out = {}
    for i in bus.index:
        queue, seen = deque([i]), {i}
        while queue:
            n = queue.popleft()
            if n in known:
                out[i] = known[n]
                break
            for q in adj.get(n, []):
                if q not in seen:
                    seen.add(q)
                    queue.append(q)
    return pd.DataFrame(out, index=["lat", "lon"]).T


def power(ws):
    """Smoothed farm power curve on 100 m wind speed (fraction of capacity). Only its shape matters: the island total is
    scaled every hour to the recorded availability."""
    p = np.clip((ws ** 3 - 3.0 ** 3) / (12.0 ** 3 - 3.0 ** 3), 0, 1)
    return np.where(ws > 27, 0.0, p)


def profiles(d, latlon):
    """Capacity factor shape per site from ERA5, smoothed for the spread of turbines in a farm."""
    ws, lat, lon = d["ws"], d["lat"], d["lon"]
    i = np.clip((lat[0] - latlon.lat.values) / 0.25, 0, len(lat) - 1.001)
    j = np.clip((latlon.lon.values - lon[0]) / 0.25, 0, len(lon) - 1.001)
    i0, j0 = i.astype(int), j.astype(int)
    a, b = i - i0, j - j0
    w = (ws[:, i0, j0] * (1 - a) * (1 - b) + ws[:, i0 + 1, j0] * a * (1 - b)
         + ws[:, i0, j0 + 1] * (1 - a) * b + ws[:, i0 + 1, j0 + 1] * a * b)
    nodes, weights = np.array([-1.7, 0, 1.7]), np.array([1, 4, 1]) / 6
    return sum(k * power(np.clip(w + 1.0 * n, 0, None)) for n, k in zip(nodes, weights))


def share(shape, cap, total):
    """Scale shape x cap (hours x sites) so that each hour sums to `total`, with no site above its capacity."""
    p = np.maximum(shape, 1e-3) * cap
    total = np.minimum(total, 0.999 * cap.sum())[:, None]
    p = p * total / p.sum(1, keepdims=True)
    for _ in range(12):  # sites that reach capacity stay there; the rest take up what is left
        full = p >= cap
        room = np.where(full, 0, p).sum(1, keepdims=True)
        need = total - np.where(full, cap, 0).sum(1, keepdims=True)
        p = np.where(full, cap, p * np.maximum(need, 0) / np.maximum(room, 1e-9))
    p = np.minimum(p, cap)
    return p


_WEATHER = {}


def profiles_at(year, latlon, hours):
    """`profiles` for chosen hours of the year, loading each year's file once."""
    if year not in _WEATHER:
        _WEATHER[year] = dict(np.load(CACHE / f"era_{year}.npz"))
    d = _WEATHER[year]
    return profiles({"ws": d["ws"][hours], "lat": d["lat"], "lon": d["lon"]}, latlon)
