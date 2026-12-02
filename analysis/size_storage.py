"""
size_storage.py - long-duration storage needed on top of a Gamma run.

Reads the 15-minute series that Gamma writes with GAMMA_NET_EXPORT_YEARS=<year>
(scenario_outputs/<scenario>/net_series_<year>.csv) and finds how much long-duration
storage (GWh) would be needed, for a given power rating (GW) and efficiency, to meet the
firm residual that is left after wind, solar and the scenario's own batteries.

The store charges only from wind and solar that Gamma curtails (as Gamma's batteries do)
and discharges into the firm residual. It is run greedily in time order, which gives the
smallest store for a given unmet-energy target.

Results are given in GWh and in days, two ways:
  days at full output     = GWh / GW / 24
  days of average demand  = GWh / (annual demand / 365)

Usage (from the repository root):
  python analysis/size_storage.py scenario_outputs/NetZero_2045_RES/net_series_2045.csv
  python analysis/size_storage.py <csv> --power-gw 3 6 9 --charge-eff 0.65 --discharge-eff 0.65
  python analysis/size_storage.py <csv> --mode per-year      # Gamma's rule: 50% charge at the start of each weather year
"""
import argparse
import os
import sys

import numpy as np
import pandas as pd

DT_H = 0.25  # 15-minute intervals


def load(path, access):
    df = pd.read_csv(path, parse_dates=['datetime'])
    df = df.sort_values(['weather_year', 'datetime']).reset_index(drop=True)
    need = {'weather_year', 'demand_mw', 'vre_avail_mw', 'constrained_mw', 'curtailed_mw', 'residual_mw'}
    missing = need - set(df.columns)
    if missing:
        sys.exit(f"{path} is missing columns: {sorted(missing)}")
    curt = df['curtailed_mw'].to_numpy(float)
    if access == 'gamma':
        # Gamma's battery access rule: only the unconstrained share of output reaches the fleet,
        # times the 0.92 standalone/hybrid weighting (10% hybrid).
        avail = df['vre_avail_mw'].to_numpy(float)
        unc = np.divide(avail - df['constrained_mw'].to_numpy(float), avail,
                        out=np.zeros_like(avail), where=avail > 0)
        curt = curt * np.clip(unc, 0, 1) * min(1.0, 0.1 * 1.10 + 0.9 * 0.90)
    return df, np.maximum(curt, 0.0), np.maximum(df['residual_mw'].to_numpy(float), 0.0)


def simulate(surplus, deficit, year_start, e_mwh, p_mw, eta_c, eta_d, mode):
    """Greedy chronological dispatch. Returns unmet MW series, SOC series, charge and discharge MWh."""
    n = len(surplus)
    unmet = deficit.copy()
    soc_series = np.empty(n)
    passes = 2 if mode == 'continuous' else 1      # continuous: second pass starts from the end state
    soc = 0.5 * e_mwh
    for _ in range(passes):
        ch_tot = dis_tot = 0.0
        for i in range(n):
            if mode == 'per-year' and year_start[i]:
                soc = 0.5 * e_mwh
            s, d = surplus[i], deficit[i]
            if s > 0.0:
                c = min(p_mw, s, (e_mwh - soc) / (DT_H * eta_c))
                soc += c * DT_H * eta_c
                ch_tot += c * DT_H
                unmet[i] = d
            elif d > 0.0:
                x = min(p_mw, d, soc * eta_d / DT_H)
                soc -= x * DT_H / eta_d
                dis_tot += x * DT_H
                unmet[i] = d - x
            else:
                unmet[i] = 0.0
            soc_series[i] = soc
    return unmet, soc_series, ch_tot, dis_tot


def summarise(e_mwh, p_mw, unmet, soc, ch, dis, n_years, demand_twh_yr):
    return {
        'Power_GW': p_mw / 1000,
        'Energy_GWh': e_mwh / 1000,
        'Days_at_full_output': e_mwh / p_mw / 24 if p_mw > 0 else np.nan,
        'Days_of_average_demand': (e_mwh / 1000) / (demand_twh_yr * 1000 / 365),
        'Unmet_firm_TWh_yr': unmet.sum() * DT_H / 1e6 / n_years,
        'Unmet_share_of_demand_%': 100 * unmet.sum() * DT_H / 1e6 / n_years / demand_twh_yr,
        'Residual_firm_peak_GW': unmet.max() / 1000,
        'Charged_TWh_yr': ch / 1e6 / n_years,
        'Discharged_TWh_yr': dis / 1e6 / n_years,
    }


def smallest_store(surplus, deficit, year_start, p_mw, eta_c, eta_d, mode, target_mwh, e_max_mwh):
    """Smallest E (MWh) whose unmet energy is at or below target_mwh; None if e_max is not enough."""
    def unmet_at(e):
        return simulate(surplus, deficit, year_start, e, p_mw, eta_c, eta_d, mode)[0].sum() * DT_H
    if unmet_at(e_max_mwh) > target_mwh + 1e-6:
        return None
    lo, hi = 0.0, e_max_mwh
    while hi - lo > max(1000.0, 0.002 * hi):      # to 1 GWh or 0.2%
        mid = 0.5 * (lo + hi)
        if unmet_at(mid) <= target_mwh + 1e-6:
            hi = mid
        else:
            lo = mid
    return hi


def longest_drawdown(soc, dt_index):
    """Longest spell from a full-store peak to the following minimum, in days, with dates."""
    best = (0.0, None, None, 0.0)
    peak_i = 0
    for i in range(1, len(soc)):
        if soc[i] >= soc[peak_i]:
            peak_i = i
        drop = soc[peak_i] - soc[i]
        if drop > best[3]:
            best = ((i - peak_i) * DT_H / 24, dt_index[peak_i], dt_index[i], drop)
    return best


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('csv')
    ap.add_argument('--power-gw', type=float, nargs='+', default=[6.0])
    ap.add_argument('--charge-eff', type=float, default=0.65, help='default 0.65 (about 42%% round trip)')
    ap.add_argument('--discharge-eff', type=float, default=0.65)
    ap.add_argument('--mode', choices=['continuous', 'per-year'], default='continuous',
                    help='continuous: one store across all weather years in order; '
                         'per-year: 50%% charge at the start of each weather year, as Gamma')
    ap.add_argument('--access', choices=['gamma', 'all'], default='gamma',
                    help="gamma: Gamma's battery access rule; all: every curtailed MW can charge")
    ap.add_argument('--target-share', type=float, default=0.0,
                    help='allowed unmet firm energy, %% of demand (default 0 = no firm generation)')
    ap.add_argument('--firm-gw', type=float, default=0.0,
                    help='firm (green peaking) plant kept, GW: storage only covers the residual above it '
                         '(e.g. 3 for the slide\'s 3 GW of green peakers)')
    ap.add_argument('--sweep-gwh', type=float, nargs='*',
                    default=[0, 50, 100, 200, 400, 600, 1000, 2000, 5000])
    ap.add_argument('--e-max-gwh', type=float, default=50000)
    args = ap.parse_args()

    df, surplus, deficit = load(args.csv, args.access)
    deficit0 = deficit.copy()
    firm_kept_mwh = np.minimum(deficit, args.firm_gw * 1000).sum() * DT_H
    deficit = np.maximum(deficit - args.firm_gw * 1000, 0.0)
    wy = df['weather_year'].to_numpy()
    year_start = np.r_[True, wy[1:] != wy[:-1]]
    n_years = len(np.unique(wy))
    demand_twh_yr = df['demand_mw'].sum() * DT_H / 1e6 / n_years
    eta_c, eta_d = args.charge_eff, args.discharge_eff
    out_dir = os.path.dirname(os.path.abspath(args.csv))
    stem = os.path.splitext(os.path.basename(args.csv))[0]

    print(f"{args.csv}: {n_years} weather years, demand {demand_twh_yr:.1f} TWh/yr "
          f"({demand_twh_yr * 1000 / 365:.0f} GWh/day)")
    print(f"Before long-duration storage: firm residual {deficit0.sum() * DT_H / 1e6 / n_years:.2f} TWh/yr, "
          f"peak {deficit0.max() / 1000:.2f} GW; curtailed wind+solar it can charge from "
          f"{surplus.sum() * DT_H / 1e6 / n_years:.2f} TWh/yr ({args.access} access)")
    if args.firm_gw > 0:
        print(f"Firm plant kept: {args.firm_gw:g} GW, generating {firm_kept_mwh / 1e6 / n_years:.2f} TWh/yr; "
              f"storage sized for the residual above it ({deficit.sum() * DT_H / 1e6 / n_years:.2f} TWh/yr, "
              f"peak {deficit.max() / 1000:.2f} GW)")
    print(f"Round trip {100 * eta_c * eta_d:.0f}%, mode {args.mode}, target unmet <= {args.target_share}% of demand\n")
    if surplus.sum() * eta_c * eta_d < deficit.sum() * (1 - args.target_share / 100):
        print("! Curtailed energy x round-trip efficiency is less than the firm residual: no store of any size "
              "meets the target at these settings. The sweep below shows how far storage gets.\n")

    rows, sizing = [], []
    target_mwh = args.target_share / 100 * df['demand_mw'].sum() * DT_H
    for p_gw in args.power_gw:
        p = p_gw * 1000
        if args.target_share == 0 and p < deficit.max():
            print(f"{p_gw:g} GW: below the residual peak ({deficit.max() / 1000:.2f} GW), so some firm output "
                  f"is always needed; use more GW, --firm-gw or --target-share")
        for e_gwh in args.sweep_gwh:
            unmet, soc, ch, dis = simulate(surplus, deficit, year_start, e_gwh * 1000, p, eta_c, eta_d, args.mode)
            rows.append(summarise(e_gwh * 1000, p, unmet, soc, ch, dis, n_years, demand_twh_yr))
        e_req = smallest_store(surplus, deficit, year_start, p, eta_c, eta_d, args.mode,
                               target_mwh, args.e_max_gwh * 1000)
        if e_req is None:
            print(f"{p_gw:g} GW: target not met even at {args.e_max_gwh:g} GWh")
            sizing.append({'Power_GW': p_gw, 'Energy_GWh': np.nan, 'Note': 'not achievable'})
            continue
        unmet, soc, ch, dis = simulate(surplus, deficit, year_start, e_req, p, eta_c, eta_d, args.mode)
        s = summarise(e_req, p, unmet, soc, ch, dis, n_years, demand_twh_yr)
        days, t0, t1, drop = longest_drawdown(soc, df['datetime'].to_numpy())
        s.update({'Longest_drawdown_days': days, 'Drawdown_from': pd.Timestamp(t0).date() if t0 is not None else '',
                  'Drawdown_to': pd.Timestamp(t1).date() if t1 is not None else '',
                  'Drawdown_GWh': drop / 1000})
        sizing.append(s)
        print(f"{p_gw:g} GW: {s['Energy_GWh']:,.0f} GWh needed = {s['Days_at_full_output']:.1f} days at full output "
              f"= {s['Days_of_average_demand']:.1f} days of average demand; residual firm peak "
              f"{s['Residual_firm_peak_GW']:.2f} GW; longest drawdown {days:.1f} days "
              f"({s['Drawdown_from']} to {s['Drawdown_to']}, {drop / 1000:,.0f} GWh)")

    sweep = pd.DataFrame(rows)
    print("\nSweep:")
    print(sweep.round(2).to_string(index=False))
    sweep.round(4).to_csv(os.path.join(out_dir, f'{stem}_storage_sweep.csv'), index=False)
    pd.DataFrame(sizing).to_csv(os.path.join(out_dir, f'{stem}_storage_required.csv'), index=False)
    print(f"\nSaved {stem}_storage_sweep.csv and {stem}_storage_required.csv in {out_dir}")


if __name__ == '__main__':
    main()
