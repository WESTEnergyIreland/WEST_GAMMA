"""Checks on the nodal transmission model (analysis/nodal) that need no downloaded data."""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "analysis" / "nodal"))
import sites  # noqa: E402
from network import Grid  # noqa: E402
from outages import Matcher, same, station  # noqa: E402


def toy():
    """Six stations at 110 kV: a ring A-B-C-D-E, and F hanging off C."""
    bus = pd.DataFrame({"name": list("ABCDEF"), "kv": 110.0, "ide": 1, "area": 1, "vm": 1.0, "va": 0.0},
                       index=pd.Index(range(1, 7), name="i"))
    ends = [(1, 2, 0.10), (2, 3, 0.05), (3, 4, 0.08), (4, 5, 0.12), (5, 1, 0.07), (3, 6, 0.09)]
    branch = pd.DataFrame([(f, t, "1", x, 100.0, 1, 0.0, "line") for f, t, x in ends],
                          columns="f t ck x rate st shift kind".split())
    load = pd.Series({1: 60.0, 4: 40.0})
    gen = pd.DataFrame({"bus": [6], "id": ["1"], "pg": [100.0], "st": [1], "pmax": [100.0], "owner": [16]})
    return SimpleNamespace(bus=bus, branch=branch, load=load, gen=gen)


P = np.array([-60.0, 10, 0, -40, -10, 100])


def test_flows_balance_at_every_station():
    c = toy()
    g = Grid(c)
    flow = g.ptdf @ P + g.f0
    net = np.zeros(6)
    for f, k in zip(flow, g.mon):
        net[c.branch.f[k] - 1] += f
        net[c.branch.t[k] - 1] -= f
    assert np.allclose(net, P)


def test_outage_factors_match_a_fresh_solution():
    c = toy()
    g = Grid(c)
    flow, lost = g.ptdf @ P, g.ptdf_out @ P
    for k in range(5):  # the ring; losing the radial 3-6 islands F
        post = pd.Series(flow + g.lodf[:, k] * lost[k], g.mon).drop(g.out[k])
        fresh = Grid(c, [g.out[k]])
        assert np.allclose(post, pd.Series(fresh.ptdf @ P, fresh.mon)[post.index])


def test_radial_outage_leaves_its_station_disconnected():
    g = Grid(toy(), [5])
    assert list(g.connected) == [True] * 5 + [False]


def test_farm_output_sums_to_the_record_within_capacity():
    rng = np.random.default_rng(0)
    cap = rng.uniform(5, 100, 30)
    total = rng.uniform(0, 1, 200) * cap.sum()
    for shape in (rng.uniform(0, 1, (200, 30)), np.ones((200, 30))):
        p = sites.share(shape, cap, total)
        assert np.allclose(p.sum(1), np.minimum(total, 0.999 * cap.sum()), rtol=1e-3)
        assert (p <= cap + 1e-9).all() and (p >= 0).all()


def test_outage_names():
    assert station("GALWAY GIS 110") == "GALWAY"
    assert same("BALLYVOUSKIL", "BALLYVOUSKILL") and not same("CASHLA", "CASTLEBAR")
    m = Matcher(toy())
    m.key = pd.Series(["ALPHA", "BRAVO", "CHARLIE", "DELTA", "ECHOO", "FOXTROT"], m.key.index)
    assert m.match("110kV FEEDER - CHARLIE 110-FOXTROT 110-1") == [5]
    assert m.match("110kV FEEDER - CHARLIE 110-CHARLIE GIS 110-1") is None


def test_outage_of_a_circuit_since_looped_into_a_station():
    m = Matcher(toy())
    m.key = pd.Series(["ALPHA", "BRAVO", "CHARLIE", "DELTA", "ECHOO", "FOXTROT"], m.key.index)
    m.real = set(range(1, 7))
    label = "110kV FEEDER - BRAVO 110-DELTA 110-1"
    assert m.match(label) == [2]  # one leg of Bravo-Charlie-Delta, the higher reactance
    m.named = {2}  # the programme lists Charlie-Delta itself, so the outage is on the other route
    assert m.match(label) == [3]


def test_farms_enter_service_between_their_two_dates():
    names = ["Derrinlough Wind Farm", "Croaghonagh 1 Windfarm (Merged with Carrickalangan)", "a farm connected before 2022"]
    share = lambda day: sites.built(names, pd.Timestamp(day))
    assert share("2023-06-30").tolist() == [0, 0, 1]
    assert np.allclose(share("2024-07-01"), [182 / 365, 0, 1])
    assert share("2025-06-30").tolist() == [1, 0, 1]


def test_constraint_comes_before_curtailment_and_ends_on_release():
    import semo
    day = pd.Timestamp("2026-11-22")
    times = pd.date_range(day, periods=4, freq="h")
    orders = [(day, 60.0, "LOCL"), (day + pd.Timedelta("1h"), 50.0, "CURL"), (day + pd.Timedelta("2h"), 60.0, "LCLO"),
              (day + pd.Timedelta("3h"), 50.0, "CRLO")]
    constraint, curtailment = semo.split(np.full(4, 100.0), *semo.limits(orders, times))
    assert constraint.tolist() == [40, 40, 0, 0]
    assert curtailment.tolist() == [0, 10, 50, 0]


def test_every_semo_unit_has_a_farm_on_eirgrids_list():
    from pathlib import Path
    nodal = Path(sites.__file__).parent
    farms = pd.read_csv(nodal / "controllable_2026.csv").query("type == 'wind'")
    units = pd.read_csv(nodal / "semo_farms.csv")
    assert farms.name.is_unique and units.unit.is_unique
    assert set(units.farm) <= set(farms.name)
    assert set(farms.zone) == {"MID", "NE", "NW", "SE", "SW", "W"}


def test_open_breakers_take_out_the_section_next_to_the_station():
    from outages import breaker_outages
    c = toy()
    c.bus["name"] = ["ALPHA", "BRAVO", "CHARLIE", "DELTA", "ECHOO", "FOXTROT"]
    codes = {"ALP": "ALPHA", "BRV": "BRAVO", "DLT": "DELTA"}
    table = pd.DataFrame({"day": 1, "breaker": ["ALP1BRV1ICBK", "BRV1ALP1ICBK", "ALP1DLT1ICBK", "ALP1T141ICBK", "3L4"]})
    # a circuit is opened from either end; Alpha to Delta runs through a tee point, and only the section at Alpha opens;
    # 110/38 kV transformers are not modelled
    assert breaker_outages(table, c, codes).branches.tolist() == [[0], [0], [4], None, None]


def test_standby_transformer_replaces_one_that_is_out():
    c = toy()
    c.bus.loc[7] = c.bus.loc[8] = c.bus.loc[1]
    c.bus.loc[[1, 7, 8], "name"] = ["CORDUFF", "CORDUFF HOT", "CORDUFF"]
    c.bus.loc[8, "kv"] = 220.0
    more = pd.DataFrame([(8, 1, "1", 0.05, 250.0, 1, 0.0, "trafo3"), (8, 7, "4", 0.05, 250.0, 1, 0.0, "trafo3"),
                         (1, 7, "1", 0.0001, 9999.0, 0, 0.0, "line")], columns=c.branch.columns)
    c.branch = pd.concat([c.branch, more], ignore_index=True)
    assert Grid(c).connected.all()
    assert 8 not in Grid(c, [0]).mon and Grid(c, [6]).connected.all()  # 220 kV bus stays fed through the standby


def test_semo_station_codes_are_unique():
    from pathlib import Path
    assert pd.read_csv(Path(sites.__file__).with_name("semo_station_codes.csv")).code.is_unique
