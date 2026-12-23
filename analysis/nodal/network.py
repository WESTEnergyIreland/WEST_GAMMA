"""Transmission network from EirGrid's Ten-Year Transmission Forecast Statement study files (PSS/E v33 .raw).

Case  : one parsed .raw file.
Grid  : DC load flow of a case with a set of circuits out of service: shift factors and line outage factors.
"""
import csv
import io
import re

import numpy as np
import pandas as pd
import scipy.sparse as sp
import scipy.sparse.linalg as sla
from scipy.sparse.csgraph import connected_components

WIND_OWNERS, NI_WIND_OWNERS = range(16, 23), (42, 43, 44)
# buses either side of the phase-shifting transformers at Strabane, Enniskillen and Carrickmines
PST = ["STRABANE", "STRA_PST", "ENNISKIL", "ENNK_PST", "CARRICKMINES", "CKMN_PST"]
MIN_X = 1e-4  # p.u.; couplers and zero-impedance ties are given this reactance


def norm(name):
    return re.sub(r"[^A-Z]", "", str(name).upper())


def _fields(line):
    return [x.strip().strip("'").strip() for x in next(csv.reader(io.StringIO(line), quotechar="'"))]


class Case:
    def __init__(self, path):
        sections, cur = [], []
        for line in open(path, encoding="latin1").read().splitlines()[3:]:
            if line.strip().startswith("0 /"):
                sections.append(cur)
                cur = []
            else:
                cur.append(line)
        rows = [_fields(x) for x in sections[0]]
        self.bus = pd.DataFrame(
            [(int(r[0]), r[1], float(r[2]), int(r[3]), int(r[4]), float(r[7]), float(r[8])) for r in rows],
            columns="i name kv ide area vm va".split()).set_index("i")
        self.load = pd.DataFrame([(int(r[0]), float(r[5])) for r in map(_fields, sections[1]) if int(r[2])],
                                 columns=["bus", "p"]).groupby("bus").p.sum()
        self.gen = pd.DataFrame([(int(r[0]), r[1], float(r[2]), int(r[14]), float(r[16]), int(r[18]))
                                 for r in map(_fields, sections[3])], columns="bus id pg st pmax owner".split())
        branches = [(int(r[0]), abs(int(r[1])), r[2], float(r[4]), float(r[6]), int(r[13]), 0.0, "line")
                    for r in map(_fields, sections[4])]
        branches += self._transformers(sections[5])
        self.branch = pd.DataFrame(branches, columns="f t ck x rate st shift kind".split())

    def _transformers(self, lines):
        out, stars, k, star = [], [], 0, -1

        def on_system_base(x, sbase, cz):
            return x if cz == 1 else x * 100 / sbase

        while k < len(lines):
            head, z = _fields(lines[k]), [float(v) for v in _fields(lines[k + 1])[:11]]
            i, j, third, cz, status = int(head[0]), int(head[1]), int(head[2]), int(head[5]), int(head[11])
            w1 = _fields(lines[k + 2])
            if third == 0:
                out.append((i, j, head[3], on_system_base(z[1], z[2], cz), float(w1[3]), status, float(w1[2]), "trafo"))
                k += 4
                continue
            windings = [w1, _fields(lines[k + 3]), _fields(lines[k + 4])]
            x12, x23, x31 = (on_system_base(z[n], z[n + 1], cz) for n in (1, 4, 7))
            legs = ((x12 + x31 - x23) / 2, (x12 + x23 - x31) / 2, (x23 + x31 - x12) / 2)
            off = {0: (1, 2, 3), 1: (), 2: (2,), 3: (3,), 4: (1,)}[status]
            stars.append((star, "STAR", 0.0, 1 if status else 4, 0, z[9], z[10]))
            for n, (bus, x, w) in enumerate(zip((i, j, third), legs, windings), 1):
                out.append((bus, star, head[3], x, float(w[3]), 0 if n in off else 1, float(w[2]), "trafo3"))
            star -= 1
            k += 5
        if stars:
            self.bus = pd.concat([self.bus, pd.DataFrame(stars, columns=["i", *self.bus.columns]).set_index("i")])
        return out


class Grid:
    """DC network of `case` with the branch indices in `out` switched off, and a standby transformer switched in where
    another at its station is out."""

    def __init__(self, case, out=(), transformers=True):
        bus, br = case.bus, case.branch.copy()
        br.loc[list(out), "st"] = 0
        # the study case holds one Corduff transformer on hot standby behind an open coupler to a bus named CORDUFF HOT
        name, lost = br.f.map(bus.name), br.loc[list(out)]
        for i in br.index[(br.st == 0) & (br.kind == "line") & br.t.map(bus.name).str.endswith(" HOT")]:
            if (lost.kind.eq("trafo3") & lost.f.map(bus.name).str.startswith(name[i])).any():
                br.loc[i, "st"] = 1
        live = bus.ide != 4
        br = br[(br.st == 1) & br.f.map(live) & br.t.map(live)]
        x = np.where(br.x.abs() < MIN_X, MIN_X, br.x)
        self.ids = bus.index[live]
        self.ix = pd.Series(range(len(self.ids)), self.ids)
        F, T = self.ix[br.f].values, self.ix[br.t].values
        n, m = len(self.ids), len(br)
        A = sp.csr_matrix((np.r_[np.ones(m), -np.ones(m)], (np.r_[range(m), range(m)], np.r_[F, T])), shape=(m, n))
        _, lab = connected_components(A.T @ A)
        main = np.where(lab == np.argmax(np.bincount(lab)))[0]
        self.connected = np.zeros(n, bool)
        self.connected[main] = True
        keep = main[1:]
        lu = sla.splu((A.T @ sp.diags(1 / x) @ A).tocsc()[keep][:, keep])
        kv = np.minimum(br.f.map(bus.kv).values, br.t.map(bus.kv).values)
        kind, live_main = br.kind.values, self.connected[F]
        # contingencies and monitored branches: circuits with both ends at 110 kV or above, and the high-voltage
        # leg of three-winding grid transformers (its flow and outage are those of the whole transformer)
        leg = (kind == "trafo3") & (br.f.map(bus.kv).values >= 220)
        hv = (((kv >= 110) & (kind != "trafo3")) | (leg if transformers else False)) & live_main
        c_out = np.where(hv & (x > 5 * MIN_X))[0]
        rate = br.rate.values
        mon = np.where(hv & (rate > 0) & (rate < 9000))[0]
        union = np.union1d(mon, c_out)
        rhs = np.zeros((n, len(union)))
        rhs[keep] = lu.solve(A[union].T.toarray()[keep])
        ptdf = (rhs / x[union]).T
        pos = {k: i for i, k in enumerate(union)}
        self.mon, self.out = br.index[mon], br.index[c_out]
        self.rate = rate[mon]
        self.ptdf, self.ptdf_out = ptdf[[pos[k] for k in mon]], ptdf[[pos[k] for k in c_out]]
        num = self.ptdf[:, F[c_out]] - self.ptdf[:, T[c_out]]
        den = 1 - (self.ptdf_out[np.arange(len(c_out)), F[c_out]] - self.ptdf_out[np.arange(len(c_out)), T[c_out]])
        radial = np.abs(den) < 1e-6
        self.lodf = np.where(radial, 0, num / np.where(radial, 1, den))
        self.lodf[mon[:, None] == c_out[None, :]] = 0
        # phase shifters
        shift = np.deg2rad(br["shift"].values)
        self.inj0 = 100 * (A.T @ (shift / x))
        self.f0 = -100 * shift[mon] / x[mon]
        self.fo0 = -100 * shift[c_out] / x[c_out]
        # effect on every flow of one radian more on each phase-shifting transformer, which the control room can move
        pst = np.where((kind == "trafo") & br.f.map(bus.name).isin(PST).values & br.t.map(bus.name).isin(PST).values
                       & (br.f.map(bus.name).values != br.t.map(bus.name).values) & self.connected[F])[0]
        unit = np.zeros((n, len(pst)))
        unit[F[pst], range(len(pst))], unit[T[pst], range(len(pst))] = 100 / x[pst], -100 / x[pst]
        self.pst = self.ptdf @ unit - np.where(mon[:, None] == pst, 100 / x[pst], 0)
        self.pst_out = self.ptdf_out @ unit - np.where(c_out[:, None] == pst, 100 / x[pst], 0)
        label = dict(zip(bus.index, bus.name))
        self.names = {i: f"{label[f]} - {label[t]} {int(k)}" for i, f, t, k in zip(br.index, br.f, br.t, kv)}
