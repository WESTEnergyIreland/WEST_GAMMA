"""Hourly redispatch on the nodal network: how much IE wind and solar has to come off to keep circuits within rating.

Northern Ireland is an observed boundary: its wind output, thermal total and the flow across the border are taken from the
system data, so the result is IE constraint only. Curtailment is taken out first, from the record, for the same reason.

`run(year, Options(...))` returns hourly totals, site totals and the binding circuits.
"""
import os
import pickle
import tempfile
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd
from scipy.optimize import linprog

import sites
from fetch import CACHE
from network import Case, Grid, norm
from outages import breaker_outages, circuit_outages

INPUTS = CACHE.parent
STUDY = CACHE / "TYTFS2024_studyfiles"
SHED = 20.0  # MW of cut worth accepting per MW of overload: farms with a shift factor below 1/20 are never used

# assumed merit order of the IE combined cycles, most efficient first; everything else runs after them
MERIT = ["WHITEGATE", "AGH_CCGT", "GI CCGT", "DUBLIN_BAY_P", "BS_HUNTSTOWN", "PBEGG", "HUNT_CT", "HUNT_ST", "TYNAGH"]
# Intact-network constraint groups that span more than one zone or station, from the Wind Dispatch Tool Constraint Group
# Overview (EirGrid and SONI, 1 February 2024), by the circuit they protect
_WEST = ("Ardnacrusha, Booltiagh, Buffy, Castlebar, Cauteen, Corderry, Cunghill, Dallow, Dalton, Derrybrien, Garvagh, "
         "Glenree, Ikerrin, Kill Hill, Knockalough, Lisheen, Moneypoint, Moy, Rathkeale, Salthill, Sliabh Bawn, "
         "Slieve Callan, Sligo, Srahnakilly, Tawnaghmore, Thurles, Tullabrack, Uggool")
_MAYO = "Castlebar, Cunghill, Dalton, Glenree, Moy, Srahnakilly, Tawnaghmore"
_DONEGAL = ("Ardnagappary, Binbane, Cath Fall, Corderry, Cunghill, Garvagh, Glenree, Lenalea, Meentycat, Moy, Mulreavy, "
            "Sligo, Sorne Hill, Tawnaghmore, Trillick")
PUBLISHED = {
    ("LANESBORO", "MULLINGAR"): _WEST,
    ("SHANNONBRIDG", "MAYNOOTH"): _WEST + ", Ardnagappary, Athea, Ballylickey, Bandon, Barrymore, Binbane, Boggeragh, "
    "Carrigdangan, Cath Fall, Charleville, Clahane, Cloghboola, Coolnanoonagh, Coomagearlaghy, Coomataggart, Cordal, "
    "Dromada, Dunmanway, Garrow, Glanlee, Glenlara, Kilpaddoge, Knockacummer, Knockearagh, Lenalea, Macroom, Meentycat, "
    "Midleton, Mulreavy, Oughtragh, Reamore, Sorne Hill, Tobertoreen, Tralee, Trien, Trillick",
    ("FLAGFORD", "SLIGO"): _DONEGAL,
    ("ARVA", "CARRICK"): _DONEGAL + ", Castlebar, Dalton, Sliabh Bawn, Srahnakilly",
    ("CASTLEBAR", "CLOON"): _MAYO,
    ("CASHLA", "DALTON"): _MAYO}
MUST_RUN = [12, 15]  # study-file owners: Edenderry (peat, now biomass), and waste, combined heat and power and biomass
HEADROOM = 700.0  # MW above expected thermal output, about the largest single infeed plus regulation
PST_RANGE = np.deg2rad(30)
# 110 kV circuits uprated during 2025 (EirGrid Transmission Outage Programme 2026 overview): ends, then the date from
# which the outage programme shows the circuit back in service. New rating 178/194/209 MVA (summer/shoulder/winter).
UPRATED = [("FLAGFORD", "SLIABH BAWN", "2025-06-21"), ("LOUTH", "RATRUSSAN", "2025-11-13"),
           ("MOY", "GLENREE", "2025-10-01"), ("DRYBRIDGE", "OLDBRIDGE", "2025-06-05"), ("OLDBRIDGE", "PLATIN", "2025-08-18"),
           ("CRANE", "WEXFORD", "2025-10-03")]
# Derryiron's busbar was uprated in 2025 (CP1272, complete); its sections, 134 to 165 MVA in the study case, are not
# limited after the temporary tee beside the station was removed.
DERRYIRON_BUSBAR = "2025-10-06"
NEW_RATING = {"summer": 178.0, "shoulder": 194.0, "winter": 209.0}


@dataclass(frozen=True)
class Options:
    boundary: bool = True       # recorded interconnector and border flows, hydro and curtailment, and minimum units
    weather: bool = True        # ERA5 wind per farm instead of one capacity factor for the island
    outages: bool = True        # published outage programme, day by day
    transformers: bool = True   # monitor and trip grid transformers as well as lines
    controllable: bool = True   # farms EirGrid lists as not controllable stay on
    n1_limit: float = 1.1       # post-contingency limit as a fraction of rating
    margin: float = 1.0         # operating margin applied to both limits
    commitment: bool = True     # only units already on (assumed merit order, 700 MW of headroom) move freely to relieve the
    #                             network; starting another counts the same as cutting a farm. False = every unit is free
    ties: str = "open"          # 110 kV phase-shifter ties to Northern Ireland: "open" (scheduled at zero flow) or "free"
    group: float | None = None  # EirGrid-style groups: cut pro rata all farms with at least this share of the largest
    #                             shift factor; None = least-cut redispatch
    connected: bool = True      # farms enter service on the dates in farm_connections.csv
    published: bool = False     # with `group`: use EirGrid's published membership for the circuits in PUBLISHED
    opened: tuple = ()          # circuits kept open all year, as (station, station) pairs: a test of sectionalising
    observed: str | None = None  # pickled hourly availability by farm (see semo.observed): replaces the weather and the farm
    #                             list, and results are kept by farm and day
    plant: bool = True          # with `observed`: power stations are on when SEMO metered them, not in the assumed order
    breakers: bool = True       # with `observed`: outages from SEMO's daily list of open breakers, not the annual programme
    days: tuple | None = None   # restrict to these days of the year (0-based)


@lru_cache
def hourly(year, observed=None):
    """Recorded system data for the year on local clock hours, MW, with the UTC hour of the year for the weather."""
    s = pd.read_excel(CACHE / f"system_{year}.xlsx")
    s.columns = [str(k).strip() for k in s.columns]
    t = pd.to_datetime(s.iloc[:, 0])
    s = s[t.dt.year == year]
    t = t[t.dt.year == year]

    def col(name):
        return pd.to_numeric(s[name], errors="coerce") if name in s else pd.Series(np.nan, s.index)

    h = pd.DataFrame({
        "ie_demand": col("IE Demand"), "ni_demand": col("NI Demand"), "ni_wind": col("NI Wind Generation"),
        "ni_solar": col("NI Solar Generation"), "ie_solar": col("IE Solar Availability"),
        "hydro": col("IE Hydro"), "ewic": col("EWIC I/C"), "greenlink": col("Greenlink I/C"), "moyle": col("Moyle I/C"),
        "border": col("Inter-Jurisdictional Flow"), "offset": col("GMT Offset"), "ie_gen": col("IE Generation"),
        "ie_wind_avail": col("IE Wind Availability"), "ie_wind_gen": col("IE Wind Generation"),
        "ie_solar_gen": col("IE Solar Generation"), "ni_gen": col("NI Generation")}).groupby(t.dt.floor("h")).mean()
    for tech, f in (("", "system_dd_hourly_ie.csv"), ("solar_", "system_dd_hourly_ie_solar.csv")):
        d = pd.read_csv(INPUTS / f, parse_dates=["datetime"]).drop_duplicates("datetime").set_index("datetime")
        for k in ("av", "curtailment", "constraint"):
            h[f"{tech}{k}"] = d[f"{k}_mwh"].reindex(h.index)
    if observed:  # wind record from SEMO; solar curtailment is not taken out
        o = pd.read_pickle(observed)
        h["av"] = h.ie_wind_avail.where(h.index.isin(o["farms"].index))
        h["curtailment"], h["constraint"] = o["curtailment"].reindex(h.index), o["constraint"].reindex(h.index)
    h = h[h["av"].notna() & h.ie_demand.notna()]
    h = h.fillna(0.0)
    start = pd.Timestamp(year, 1, 1)
    h["utc"] = np.clip(((h.index - start) / pd.Timedelta("1h")).astype(int) - h.offset.round().astype(int), 0, None)
    return h


def season(day):
    """Study case and rating used on a date: winter, summer, or the winter case at the mean of both ratings."""
    m = day.month
    return "summer" if 5 <= m <= 8 or (m == 9 and day.day < 24) else "winter" if m in (12, 1, 2) else "shoulder"


class Fleet:
    """Injections by site for one study case."""

    def __init__(self, case, by_farm=False):
        self.case, bus = case, case.bus
        f = (sites.controllable_2026 if by_farm else sites.farms)(case).dropna(subset=["bus"])
        f["bus"] = f.bus.astype(int)
        keys = ["type", "bus", "controllable", "zone"] + ["name"] * by_farm
        self.farms = f.groupby(keys, as_index=False).mec.sum()
        self.farms = self.farms.sort_values("type", ascending=False).reset_index(drop=True)
        self.list = f.merge(self.farms.reset_index(names="row")[keys + ["row"]], on=keys)
        self.is_wind = (self.farms.type == "wind").values
        self.latlon = sites.coordinates(case)
        self.ni_wind = sites.ni_wind(case)
        ll = self.latlon.reindex(self.ni_wind.index)
        self.latlon.loc[ll.index[ll.lat < 54]] = [54.7, -7.2]  # names shared with stations in the south
        g = case.gen.assign(name=case.gen.bus.map(bus.name))
        ie = g[g.owner.isin([8, 9, 10, 11, 12, 15]) & (g.pmax > 0)].groupby("bus").agg(
            pmax=("pmax", "sum"), owner=("owner", "first"), name=("name", "first"))
        self.thermal = ie
        self.hydro = g[(g.owner == 13) & (g.pmax > 0)].groupby("bus").pmax.sum()
        ni = g[g.owner.isin([37, 38, 40]) & (g.pmax > 0)]
        self.ni_thermal = ni[(ni.owner == 37) | (ni.owner == 40)].groupby("bus").pmax.sum()
        area = case.load.index.map(bus.area)
        self.load_ie, self.load_ni = case.load[area <= 12], case.load[area > 12]

        def at(name, kv):
            return bus.index[(bus.name.str.startswith(name)) & (bus.kv == kv)][0]
        self.links = {"ewic": at("PORTAN", 380), "greenlink": at("GREAT ISLAND", 220), "moyle": at("BALLYCR", 275)}

    def capacity(self, day):
        """MW of each row of `farms` in service on a day."""
        mw = self.list.mec * sites.built(self.list["name"], day)
        return mw.groupby(self.list.row).sum().reindex(self.farms.index).values

    def minimum(self, ie_wind):
        """Minimum stable output of the units EirGrid's operational constraints keep on (four IE units, two of them in
        Dublin, and Tynagh or Moneypoint below 1,000 MW of wind); 45% of capacity assumed for a combined cycle."""
        t = self.thermal
        low = pd.Series(0.0, t.index)
        on = ["DUBLIN_BAY_P", "BS_HUNTSTOWN", "WHITEGATE", "GI CCGT"] + (["TYNAGH"] if ie_wind < 1000 else [])
        low[t.name.isin(on)] = 0.45 * t.pmax
        low[t.name.isin(["SEAL_ROCK"])] = 0.7 * t.pmax
        low[t.owner.isin(MUST_RUN)] = np.maximum(low, 0.6 * t.pmax)
        return low


def committed(thermal, low, total):
    """Units on, and their minimum outputs, when `total` MW is met in the assumed merit order with HEADROOM to spare."""
    rank = thermal.name.map(lambda n: next((k for k, m in enumerate(MERIT) if n.startswith(m)), len(MERIT))).values
    pmax = thermal.pmax.values
    on = low > 0
    for i in np.argsort(rank, kind="stable"):
        if pmax[on].sum() >= total + HEADROOM:
            break
        on[i] = True
    return on, np.where(on & (rank < len(MERIT)), np.maximum(low, 0.45 * pmax), low)


def _rates(case, other):
    """Ratings of `case` averaged with those of the other season's case, circuit by circuit."""
    key = ["f", "t", "ck"]
    m = case.branch.reset_index().merge(other.branch.drop_duplicates(key)[key + ["rate"]], on=key, how="left",
                                        suffixes=("", "_o")).set_index("index")
    return m.rate.where(m.rate_o.isna() | (m.rate == 0), (m.rate + m.rate_o) / 2)


class Year:
    def __init__(self, year, opt):
        self.year, self.opt = year, opt
        sv, wp = (Case(STUDY / f"TYTFS2024_{k}2024_V33.raw") for k in ("SV", "WP"))
        shoulder = Case(STUDY / "TYTFS2024_WP2024_V33.raw")
        shoulder.branch["rate"] = _rates(wp, sv)
        self.fleet = {k: Fleet(c, bool(opt.observed)) for k, c in (("summer", sv), ("winter", wp), ("shoulder", shoulder))}
        self.h = hourly(year, opt.observed)
        self.observed = pd.read_pickle(opt.observed)["farms"] if opt.observed else None
        lo, hi = self.fleet["summer"], self.fleet["winter"]
        self.span = {k: (getattr(lo, k).sum(), getattr(hi, k).sum()) for k in ("load_ie", "load_ni")}
        self.loads = {k: pd.concat([getattr(lo, k), getattr(hi, k)], axis=1, keys=["a", "b"]).fillna(0) for k in self.span}
        self.outages = {k: circuit_outages(CACHE / f"outages_{year}.xlsx", f.case).dropna(subset=["branches"])
                        for k, f in self.fleet.items()} if opt.outages else None
        self.breakers = None
        if opt.outages and opt.observed and opt.breakers:
            codes = pd.read_csv(sites.Path(__file__).with_name("semo_station_codes.csv")).set_index("code").station
            table = pd.read_pickle(opt.observed)["breakers"]
            self.breakers = {k: breaker_outages(table, f.case, codes) for k, f in self.fleet.items()}
        self.plant = self._plant() if opt.observed and opt.plant else None

    def _plant(self):
        """Metered output by bus and hour; units sharing a meter split it by capacity."""
        t, p = pd.read_pickle(self.opt.observed)["plant"], self.fleet["winter"].thermal.pmax
        out, self.metered = pd.DataFrame(0.0, self.h.index, p.index), []
        for u in pd.read_csv(sites.Path(__file__).with_name("semo_plant.csv")).itertuples():
            buses = [int(b) for b in str(u.bus).split()]
            self.metered += buses
            for b in buses:
                out[b] += t[u.unit].reindex(out.index).fillna(0) * p[b] / p[buses].sum()
        return out

    def out(self, name, day):
        if not self.outages:
            return ()
        if self.breakers:
            o = self.breakers[name]
            return tuple(sorted({i for b in o.branches[o.day == day].dropna() for i in b}))
        o = self.outages[name]
        hit = o[(o.Start <= day) & (o.Finish >= day)]
        return tuple(sorted({i for b in hit.branches for i in b}))

    def load(self, which, demand):
        """Nodal demand: shares interpolated between the summer valley and winter peak cases, scaled to the hour."""
        a, b = self.span[which]
        w = np.clip((demand - a) / (b - a), 0, 1)
        p = self.loads[which]
        p = p.a * (1 - w) + p.b * w
        return p / p.sum() * demand


def _day(y, day):
    opt, hours = y.opt, y.h[y.h.index.normalize() == day]
    name = season(day)
    fl = y.fleet[name]
    out = y.out(name, day)
    if opt.ties == "open":
        b = fl.case.branch
        out += tuple(b.index[(b.f.map(fl.case.bus.name) == "LETTERKENNY") & (b.t.map(fl.case.bus.name) == "STRA_PST")
                             | (b.f.map(fl.case.bus.name) == "CORRACLASSY") & (b.t.map(fl.case.bus.name) == "ENNK_PST")])
    for one, two in opt.opened:
        b, station_ = fl.case.branch, fl.case.bus.name
        out += tuple(b.index[(b.f.map(station_) == one) & (b.t.map(station_) == two) & (b.kind == "line")])
    grid = Grid(fl.case, out, opt.transformers)
    ix, n = grid.ix, len(grid.ids)
    rate = grid.rate.copy()
    for a, b, since in UPRATED:
        if day >= pd.Timestamp(since):
            rate[[a in grid.names[k] and b in grid.names[k] and "110" in grid.names[k] for k in grid.mon]] = NEW_RATING[name]
    if day >= pd.Timestamp(DERRYIRON_BUSBAR):
        rate[[grid.names[k].startswith("DERRYIRON - DERRYIRON") for k in grid.mon]] = 999.0
    ok = pd.Series(grid.connected, grid.ids)

    def live(buses):
        return ok.reindex(buses).fillna(False).values.astype(bool)

    fm = fl.farms
    there = live(fm.bus)
    cap = np.where(there, fl.capacity(day) if opt.connected else fm.mec.values, 0.0)
    wind = fl.is_wind
    th = fl.thermal[live(fl.thermal.index)]
    fbus, tbus = ix[fm.bus.where(there, th.index[0])].values, ix[th.index].values
    H = np.c_[grid.ptdf[:, np.r_[fbus, tbus]], grid.pst]
    HO = np.c_[grid.ptdf_out[:, np.r_[fbus, tbus]], grid.pst_out]
    limit0, limit1 = rate * opt.margin, rate * opt.n1_limit * opt.margin
    pm, po = np.where(np.abs(grid.lodf) > 0.01)  # pairs where the outage moves at least 1% of its flow on to the circuit
    factor = grid.lodf[pm, po]
    if opt.weather and y.observed is None:
        cf = sites.profiles_at(y.year, fl.latlon.loc[fm.bus[wind]], hours.utc.values)
        ncf = sites.profiles_at(y.year, fl.latlon.loc[fl.ni_wind.index], hours.utc.values)
    else:
        cf, ncf = np.ones((len(hours), wind.sum())), np.ones((len(hours), len(fl.ni_wind)))
    w_total = (hours["av"] - (hours.curtailment if opt.boundary else 0)).clip(lower=0).values
    if y.observed is None:
        W = sites.share(cf, cap[wind], w_total)
    else:  # farms without a SEMO unit share what is left of the recorded total by capacity
        W = y.observed.reindex(index=hours.index, columns=fm.name[wind]).values * there[wind]
        rest = np.isnan(W)
        left_over = np.maximum(w_total - np.nansum(W, axis=1), 0)
        W = np.where(rest, sites.share(cf, np.where(rest[0], cap[wind], 0), left_over), W)
    s_total = (hours.ie_solar - (hours.solar_curtailment if opt.boundary else 0)).clip(lower=0).values
    S = cap[~wind] / max(cap[~wind].sum(), 1.0) * s_total[:, None]  # no solar farm is connected before 2023
    nw = live(fl.ni_wind.index)
    N = sites.share(ncf[:, nw], fl.ni_wind.values[nw], hours.ni_wind.values)
    fixed = ~fm.controllable.values if opt.controllable else np.zeros(len(fm), bool)
    nf, nt, ns = len(fm), len(th), grid.pst.shape[1]
    pool, keys, rows, binds = [], {}, [], Counter()
    cut_sum = np.zeros(nf)
    avail_sum = np.zeros(nf)

    station = fm.bus.map(fl.case.bus.name).map(norm)

    @lru_cache(None)
    def listed(m):
        """Farms in EirGrid's published group for a circuit, or None where it has none."""
        name = grid.names[grid.mon[m]]
        for ends, members in PUBLISHED.items():
            if all(e in name for e in ends):
                keys = [norm(x) for x in members.split(", ")]
                return np.array([any(s.startswith(k[:8]) for k in keys) for s in station])
        return None

    for k, r in enumerate(hours.itertuples()):
        base = np.zeros(n)

        def put(p):
            q = p[live(p.index)]
            np.add.at(base, ix[q.index].values, q.values)

        put(-y.load("load_ie", r.ie_demand))
        put(-y.load("load_ni", r.ni_demand))
        np.add.at(base, ix[fl.ni_wind.index[nw]].values, N[k])
        if opt.boundary:
            put(fl.hydro / fl.hydro.sum() * r.hydro)
            for link, b in fl.links.items():
                put(pd.Series({b: getattr(r, link)}))
            ni_th = max(r.ni_demand - r.ni_wind - r.moyle - r.border, 0)
        else:
            ni_th = max(r.ni_demand - r.ni_wind, 0)
        put(fl.ni_thermal / fl.ni_thermal.sum() * ni_th)
        P = np.r_[W[k], S[k]]
        need = -base.sum()  # what IE wind, solar and thermal have to supply between them
        lo, hi, start = np.zeros(nt), th.pmax.values, np.zeros(nt)
        if opt.boundary:
            lo = fl.minimum(W[k].sum())[th.index].values
            spare = need - P.sum()
            if opt.commitment:
                on, lo = committed(th, lo, spare)
                start = np.where(on, 0.0, 1.0)
            if y.plant is not None:  # metered units: must-run plant at its output, the rest free down to minimum load
                p, must = y.plant.loc[r.Index, th.index].values, np.isin(th.owner, MUST_RUN)
                metered = np.isin(th.index, y.metered)
                on = np.where(metered, p > 5, must)
                start = np.where(on, 0.0, 1.0)
                lo = np.where(metered, np.where(must, p, np.minimum(p, 0.45 * th.pmax)), np.where(must, 0.6 * th.pmax, 0))
                hi = np.where(metered & must, p, th.pmax)
            if lo.sum() > spare:  # recorded output had fewer units on: scale them down rather than cut wind for it
                lo = lo * max(spare, 0) / lo.sum()
        surplus = max(P.sum() + lo.sum() - need, 0)  # only without the recorded boundary
        f0, fo0 = grid.ptdf @ (base + grid.inj0) + grid.f0, grid.ptdf_out @ (base + grid.inj0) + grid.fo0
        movable = np.where(fixed & (surplus == 0), 0, P)

        def violations(x):
            """Overloads above 0.5 MW, largest first: every intact one, and the worst contingency for each circuit."""
            flow, lost = H @ x + f0, HO @ x + fo0
            v0 = np.abs(flow) - limit0
            hits = [(v0[m], m, -1, np.sign(flow[m])) for m in np.where(v0 > 0.5)[0]]
            post = flow[pm] + factor * lost[po]
            over = np.abs(post) - limit1[pm]
            worst = set()
            for i in sorted(np.where(over > 0.5)[0], key=lambda i: -over[i]):
                if pm[i] not in worst:
                    worst.add(pm[i])
                    hits.append((over[i], pm[i], po[i], np.sign(post[i])))
            return sorted(hits, reverse=True)

        def row(m, o, s):
            if (m, o, s) not in keys:
                a = H[m] if o < 0 else H[m] + grid.lodf[m, o] * HO[o]
                keys[m, o, s] = len(pool)
                pool.append(s * a)
            c = f0[m] if o < 0 else f0[m] + grid.lodf[m, o] * fo0[o]
            return pool[keys[m, o, s]], (limit0 if o < 0 else limit1)[m] - s * c

        # variables: cut per farm (MW) or per group (fraction of output), thermal output, phase-shifter angle, and the
        # overload left on each active limit
        active, x = {}, None
        for _ in range(30):
            q = list(active)
            z = len(q)
            pairs = [row(*c) for c in q]
            if opt.group is None:
                G, top = np.eye(nf)[:, movable > 0], movable[movable > 0]
            else:
                G = _groups([p[0] for p in pairs], movable, nf, th.pmax.values, opt.group,
                            [listed(m) for m, _, _ in q] if opt.published else None)
                if surplus:
                    G = np.c_[G, movable]  # surplus is shared by all farms
                top = np.ones(G.shape[1])
            ng = G.shape[1]
            A, b = np.zeros((0, ng + nt + ns + z)), []
            if z:
                a = np.array([p[0] for p in pairs])
                A = np.c_[-a[:, :nf] @ G, a[:, nf:], -np.eye(z)]
                b = [p[1] - p[0][:nf] @ P for p in pairs]
            if opt.group is not None and ng > 1:  # no farm is cut by more than its output
                member = np.unique(G[movable > 0] > 0, axis=0)
                member = member[member.sum(1) > 1]
                A = np.r_[A, np.c_[member, np.zeros((len(member), nt + ns + z))]]
                b = np.r_[b, np.ones(len(member))]
            res = linprog(np.r_[G.sum(0), start, np.zeros(ns), np.full(z, SHED)], A_ub=A if len(A) else None,
                          b_ub=b if len(A) else None,
                          A_eq=np.r_[-G.sum(0), np.ones(nt), np.zeros(ns + z)][None], b_eq=[need - P.sum()],
                          bounds=np.c_[np.r_[np.zeros(ng), lo, np.full(ns, -PST_RANGE), np.zeros(z)],
                                       np.r_[top, hi, np.full(ns, PST_RANGE), np.full(z, np.inf)]], method="highs")
            if res.status:
                x = None
                break
            cut = G @ res.x[:ng]
            x = np.r_[P - cut, res.x[ng:ng + nt + ns]]
            new = [(m, o, s) for _, m, o, s in violations(x) if (m, o, s) not in active]
            if not new:
                break
            active.update(dict.fromkeys(new))
        if x is None:
            rows.append((hours.index[k], W[k].sum(), np.nan, np.nan, np.nan, np.nan))
            continue
        left = res.x[ng + nt + ns:].sum()
        tight = [c for c, m in zip(active, res.ineqlin.marginals) if m < -1e-6] if active else []
        if cut.sum() > 1:
            for m, o, s in tight:
                binds[grid.names[grid.mon[m]], "intact" if o < 0 else grid.names[grid.out[o]]] += 1
        cut_sum += cut
        avail_sum += P
        rows.append((hours.index[k], W[k].sum(), cut[wind].sum(), S[k].sum(), cut[~wind].sum(), left))
    return rows, cut_sum, avail_sum, binds


def _groups(limits, movable, nf, thermal, threshold, known=None):
    """One constraint group per active limit, as in the Wind Dispatch Tool: every controllable farm whose shift factor,
    against plant elsewhere, is at least `threshold` of the largest is cut by the same fraction of its output."""
    groups = []
    for k, a in enumerate(limits):
        e = a[:nf] - a[nf:nf + len(thermal)] @ thermal / thermal.sum()
        e = np.where(movable > 0, e, 0)
        member = (e >= max(threshold * e.max(initial=0), 1 / SHED))
        if known and known[k] is not None:
            member = known[k] & (e > 0)
        if member.any():
            groups.append(np.where(member, movable, 0))
    return np.unique(np.array(groups), axis=0).T if groups else np.zeros((nf, 0))


def run(year, opt=Options(), workers=None):
    y = Year(year, opt)
    days = pd.DatetimeIndex(sorted(set(y.h.index.normalize())))
    if opt.days is not None:
        days = days[list(opt.days)]
    workers = workers or os.cpu_count()
    tmp, pids = tempfile.mkdtemp(), []
    for w in range(workers):  # fork shares the loaded cases with the workers
        pid = os.fork()
        if pid == 0:
            code = 1
            try:
                with open(f"{tmp}/{w}", "wb") as f:
                    pickle.dump([(d if opt.observed else d.month, *_day(y, d)) for d in days[w::workers]], f)
                code = 0
            except BaseException:
                import traceback
                traceback.print_exc()
            finally:
                os._exit(code)
        pids.append(pid)
    if any([os.waitpid(p, 0)[1] for p in pids]):
        raise RuntimeError("a worker failed; its traceback is above")
    parts = [d for w in range(workers) for d in pickle.load(open(f"{tmp}/{w}", "rb"))]
    hours = pd.DataFrame([r for d in parts for r in d[1]],
                         columns=["time", "wind", "wind_cut", "solar", "solar_cut", "left"]).set_index("time").sort_index()
    farms = y.fleet["winter"].farms
    site = pd.concat([farms.assign(month=d[0], cut=d[2], avail=d[3]) for d in parts])
    site = site.groupby(["type", "bus", "controllable", "zone", "month"] + ["name"] * bool(opt.observed), as_index=False)[["cut", "avail"]].sum()
    binds = sum((d[4] for d in parts), Counter())
    return hours, site, binds, y.h


def summary(result):
    """Modelled and recorded IE wind constraint: annual %, by zone (controllable farms) and by month, % of available."""
    hours, site, _, h = result
    ok = hours.wind_cut.notna()
    rec = h.loc[hours.index[ok]]
    w = site[site.type == "wind"]
    z = w[w.controllable].groupby("zone")[["cut", "avail"]].sum()
    m, r = hours[ok].groupby(hours.index[ok].month).sum(), rec.groupby(rec.index.month).sum()
    return {"model %": 100 * hours.wind_cut[ok].sum() / rec["av"].sum(),
            "recorded %": 100 * rec.constraint.sum() / rec["av"].sum(),
            "solar %": 100 * hours.solar_cut.sum() / max(rec.ie_solar.sum(), 1), "failed": int((~ok).sum()),
            "zones": (100 * z.cut / z.avail).round(1).to_dict(),
            "months": (100 * m.wind_cut / r["av"]).round(1).tolist(),
            "recorded months": (100 * r.constraint / r["av"]).round(1).tolist(),
            "daily correlation": hours.wind_cut.groupby(hours.index.normalize()).sum().corr(
                rec.constraint.groupby(rec.index.normalize()).sum()),
            "overload left GWh": hours.left.sum() / 1e3}
