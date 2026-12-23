"""Match EirGrid's published transmission outage programme to circuits in the study-file network."""
import difflib
import re
from collections import deque

import pandas as pd

from network import norm

# Derryiron was rebuilt in 2025 (EirGrid CP1272). Its Thornsberry and Maynooth circuits were joined at a temporary tee and
# now pass Timahoe and Knockdrin, which the end-2024 case does not have. Each is mapped back to Derryiron.
REBUILT = {"TIMAHOE": "DERRYIRON", "KNOCKDRIN": "DERRYIRON"}
ALIAS = {"CATHALEENSFALL": "CATHFALL", "CARRICKONSHANNON": "CARRICKONSH"}


def station(name):
    """Station key: no voltage, busbar section, GIS or tee suffix."""
    s = re.sub(r"\b(GIS|TEE|\d{2,3})\b", "", str(name).upper())
    s = re.sub(r"[ _]+([A-F]\d?|T\d?|PST|LOOP|\d)$", "", s.strip())
    s = norm(s)
    return ALIAS.get(s, s)


def same(raw, wanted):
    """Study-file names are cut at 12 characters, so compare on the shorter of the two."""
    if not raw or not wanted:
        return False
    if raw == wanted:
        return True
    k = min(len(raw), len(wanted))
    if k >= 5 and raw[:k] == wanted[:k]:
        return True
    return k >= 6 and difflib.SequenceMatcher(None, raw, wanted[:len(raw)]).ratio() >= 0.84


def read_programme(path):
    df = pd.read_excel(path, sheet_name="GEN_ALL")
    df.columns = [c.strip() for c in df.columns]
    for c in ("Start", "Finish"):
        df[c] = pd.to_datetime(df[c], dayfirst=True, errors="coerce")
    df = df.dropna(subset=["Start", "Finish"])
    return df[df["Outage Status"].astype(str).str.startswith(("Scheduled", "Proposed", "Tentative"))]


class Matcher:
    def __init__(self, case):
        self.case, bus, br = case, case.bus, case.branch
        self.key = bus.name.map(station)
        hv = br[(br.kind == "line") & (br.st == 1) & (br.f.map(bus.kv) >= 110)]
        self.hv = hv
        self.adj = {}
        for r in hv.itertuples():
            self.adj.setdefault(r.f, []).append((r.t, r.Index, r.ck))
            self.adj.setdefault(r.t, []).append((r.f, r.Index, r.ck))
        other = br[(br.kind != "line")]
        self.named = set()  # branches the programme names directly
        self.real = set(case.load.index) | set(case.gen.bus) | set(other.f) | set(other.t)

    def buses(self, wanted, kv):
        b = self.case.bus
        return [i for i in b.index[(b.kv == kv)] if i in self.adj and same(self.key[i], wanted)]

    def path(self, a, b, kv, ck):
        """Branches between two stations, passing only through tee points."""
        goal = set(self.buses(b, kv))
        best = None
        for start in self.buses(a, kv):
            queue = deque([(start, [])])
            seen = {start}
            while queue:
                node, used = queue.popleft()
                if node in goal and used:
                    if best is None or len(used) < len(best):
                        best = used
                    break
                if used and node in self.real:
                    continue
                if len(used) >= 4:
                    continue
                nxt = sorted(self.adj[node], key=lambda e: str(e[2]).strip() != str(ck))
                for t, idx, _ in nxt:
                    if t not in seen:
                        seen.add(t)
                        queue.append((t, used + [idx]))
        return best

    def direct(self, label):
        m = re.match(r"(\d{3})kV FEEDER - (.+)-(\w+)$", label)
        if not m:
            return False
        ends = [station(e) for e in re.split(r"(?<=\d{3})-|(?<=tee)-", m[2]) if e]
        return self.path(ends[0], ends[-1], {400: 380.0}.get(int(m[1]), float(m[1])), m[3]) is not None

    def looped(self, a, b, kv):
        """One leg of the route from a to b through up to two other stations. Legs that the programme lists as circuits of
        their own belong to another route, so the route with the fewest of those is taken, then the shortest."""
        goal, routes = set(self.buses(b, kv)), []
        reactance = self.case.branch.x

        def walk(node, used, seen):
            if node in goal and used:
                routes.append(used)
            elif len(used) < 4:
                for t, idx, _ in self.adj[node]:
                    if t not in seen:
                        walk(t, used + [idx], seen | {t})

        for start in self.buses(a, kv):
            walk(start, [], {start})
        if not routes:
            return None
        best = min(routes, key=lambda r: (sum(i in self.named for i in r), sum(reactance[i] for i in r)))
        stations = sum(t in self.real for i in best[:-1] for t in (self.case.branch.t[i], self.case.branch.f[i]))
        if len(best) > 3 and stations > 4:
            return None
        br = self.case.branch
        free = [i for i in best if i not in self.named and self.key[br.f[i]] != self.key[br.t[i]]] or best
        return [max(free, key=lambda i: reactance[i])]

    def match(self, label):
        """Branch indices for one programme entry; None where it is a circuit that cannot be found."""
        m = re.match(r"(\d{3})kV FEEDER - (.+)-(\w+)$", label)
        if m:
            kv = {400: 380.0}.get(int(m[1]), float(m[1]))
            ends = [e for e in re.split(r"(?<=\d{3})-|(?<=tee)-", m[2]) if e]
            if len(ends) < 2:
                return None
            if [station(e) for e in (ends[0], ends[-1])] == ["KNOCKDRIN", "TIMAHOE"]:
                ends[0] = "MAYNOOTH 110"  # the section towards Maynooth
            a, b_ = (REBUILT.get(station(e), station(e)) for e in (ends[0], ends[-1]))
            if a == b_:
                return None  # busbar connection within one station
            hit = self.path(a, b_, kv, m[3])
            if hit is None:
                # a station has since been looped into the circuit: open one leg, which breaks the through route
                # and leaves the new station connected from its other side
                hit = self.looped(a, b_, kv)
            return hit
        m = re.match(r"TRANSFORMER - (.+?) (\d{3})-(.+) (\d{3})-T?(\w+)$", label)
        if m:
            b, br = self.case.bus, self.case.branch
            hi, lo = sorted(({400: 380.0}.get(int(v), float(v)) for v in (m[2], m[4])), reverse=True)
            two = br[(br.kind == "trafo") & (br.st == 1)]
            kf, kt = two.f.map(b.kv), two.t.map(b.kv)
            two = two[((kf == hi) & (kt == lo)) | ((kf == lo) & (kt == hi))]
            three = br[(br.kind == "trafo3") & (br.st == 1) & (br.f.map(b.kv) == hi)]
            stars = set(br.t[(br.kind == "trafo3") & (br.f.map(b.kv) == lo)])
            t = pd.concat([two, three[three.t.isin(stars)]])
            t = t[[same(self.key[f], station(m[1])) for f in t.f]]
            digits = re.sub(r"\D", "", m[5])
            n = int(digits[-1]) if digits else 1
            named = t[t.ck.astype(str).str.strip() == str(n)]
            t = named if len(named) else t
            return [t.index[(n - 1) % len(t)]] if len(t) else None
        return None


def circuit_outages(path, case):
    """Table of circuit and grid-transformer outages with matched branches, and the share of outage days matched."""
    df = read_programme(path)
    df = df[df["Feeder ID"].astype(str).str.match(r"(\d{3}kV FEEDER|TRANSFORMER) - ")].copy()
    matcher = Matcher(case)
    direct = [matcher.match(x.strip()) for x in df["Feeder ID"]]
    matcher.named = {i for x, m in zip(df["Feeder ID"], direct) if m and matcher.direct(x.strip()) for i in m}
    df["branches"] = [matcher.match(x.strip()) for x in df["Feeder ID"]]
    df["days"] = (df.Finish - df.Start).dt.days + 1
    return df[["Feeder ID", "Start", "Finish", "days", "branches"]].reset_index(drop=True)
