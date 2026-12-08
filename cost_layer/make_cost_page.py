"""Build cost_explorer.html: one offline page of charts from a Gamma run and its cost outputs.

    python cost_layer.py <scenario_outputs>        (first, whenever a cost or the Gamma run changes)
    python make_cost_page.py [<scenario_outputs>] [--end 2050]

Reads cost_outputs/ (written by cost_layer.py) and each scenario's forecast_results.csv, and
writes cost_explorer.html next to this script. The page holds its data and the d3 library
inside the one file, so it opens by double-click with no internet connection. Rerun this script
to refresh it. Nothing is uploaded anywhere.
"""
import argparse
import json
import os

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RUN = os.path.join(HERE, '..', 'WEST_GAMMA-main', 'WEST_GAMMA-main', 'scenario_outputs')
CASES = ('low', 'central', 'high')


def build_data(run_dir, cost_dir, end):
    summary = pd.read_csv(os.path.join(cost_dir, 'cost_summary.csv'))
    annual, totals = [], []
    for sc in summary['Scenario'].unique():
        gamma = pd.read_csv(os.path.join(run_dir, sc, 'forecast_results.csv'))
        gamma = gamma.drop_duplicates('Year', keep='last').set_index('Year')
        for case in CASES:
            cost = pd.read_csv(os.path.join(cost_dir, sc, f'cost_by_year_{case}.csv'))
            for _, r in cost[cost['Year'] <= end].iterrows():
                y = int(r['Year'])
                g = gamma.loc[y]
                parts = {
                    'onshore_eur_bn': r['onshore_wind_EURm'],
                    'offshore_eur_bn': r['offshore_wind_EURm'],
                    'solar_eur_bn': r['solar_pv_EURm'],
                    'storage_eur_bn': r['storage_power_EURm'] + r['storage_energy_EURm'],
                    'firm_network_eur_bn': r['firm_plant_EURm'] + r['interconnector_EURm'] + r['grid_reinforcement_EURm'],
                    'gas_carbon_eur_bn': r['Gas_Fuel_EURm'] + r['Carbon_EURm'] + r['Imports_EURm'] + r['Export_Revenue_EURm'],
                }
                if abs(sum(parts.values()) - r['Total_System_Cost_EURm']) > 0.5:
                    raise ValueError(f"{sc} {case} {y}: components do not add up to the total system cost")
                row = {'scenario': sc, 'case': case, 'year': y, 'network_unpriced': int(bool(r['Network_Limits_Removed']))}
                row.update({k: round(v / 1000.0, 3) for k, v in parts.items()})
                row.update({
                    'total_eur_bn': round(r['Total_System_Cost_EURm'] / 1000.0, 3),
                    'wind_eur_per_mwh_available': round(r['Wind_EUR_per_MWh_Available'], 1),
                    'wind_eur_per_mwh_used': round(r['Wind_EUR_per_MWh_Used'], 1),
                    'wind_dispatch_down_pct': round(r['Wind_Loss_%'], 1),
                    'wind_onshore_gw': round(float(g['Wind_Onshore_GW']), 2),
                    'wind_offshore_gw': round(float(g['Wind_Offshore_GW']), 2),
                    'solar_gw': round(float(g['Solar_Cap_GW']), 2),
                })
                annual.append(row)
    for _, s in summary.iterrows():
        totals.append({
            'scenario': s['Scenario'], 'case': s['Case'], 'from_year': int(s['From']), 'to_year': int(s['To']),
            'pv_system_cost_eur_bn': f"{s['PV_System_Cost_EURbn']:.1f}",
            'levelised_eur_per_mwh': f"{s['Levelised_System_Cost_EUR_per_MWh']:.0f}",
            'pv_gas_carbon_eur_bn': f"{s['PV_Gas_and_Carbon_EURbn']:.1f}",
            'pv_cost_on_dispatched_down_eur_bn': f"{s['PV_RES_Cost_on_Dispatched_Down_EURbn']:.1f}",
            'cumulative_co2_mt': f"{s['Cumulative_CO2_Mt']:.0f}",
        })
    num = lambda v: int(v) if float(v) == int(v) else float(v)
    tech = pd.read_csv(os.path.join(HERE, 'cost_assumptions_technologies.csv')).fillna('')
    par = pd.read_csv(os.path.join(HERE, 'cost_assumptions_parameters.csv')).fillna('')
    tech_rows = [{'technology': t['technology'], 'cost_basis': t['cost_basis'], 'life_years': num(t['life_years']),
                  'capex_change_pct_per_year': num(t['capex_change_pct_per_year']), 'note': str(t['note']),
                  **{k: num(t[k]) for k in ('capex_low', 'capex_central', 'capex_high', 'fom_low', 'fom_central', 'fom_high')}}
                 for _, t in tech.iterrows()]
    par_rows = [{'parameter': r['parameter'], 'unit': str(r['unit']), 'note': str(r['note']),
                 'low': num(r['low']), 'central': num(r['central']), 'high': num(r['high'])} for _, r in par.iterrows()]
    src_path = os.path.join(HERE, 'cost_sources.csv')
    sources = pd.read_csv(src_path).fillna('').astype(str).to_dict('records') if os.path.exists(src_path) else []
    return {'annual': annual, 'summary': totals, 'tech': tech_rows, 'par': par_rows, 'sources': sources}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('run_dir', nargs='?', default=DEFAULT_RUN, help="Gamma's scenario_outputs folder")
    ap.add_argument('--end', type=int, default=2050, help='last year shown (default 2050)')
    ap.add_argument('--costs', default=os.path.join(HERE, 'cost_outputs'), help='cost_layer.py output folder')
    args = ap.parse_args()

    data = build_data(args.run_dir, args.costs, args.end)
    with open(os.path.join(HERE, 'cost_explorer_template.html'), encoding='utf-8') as fh:
        page = fh.read()
    with open(os.path.join(HERE, 'd3.v7.9.0.min.js'), encoding='utf-8') as fh:
        d3 = fh.read()
    built = pd.Timestamp.now().strftime('%d %B %Y, %H:%M')
    page = (page.replace('/*__D3__*/', d3)
                .replace('__DATA__', json.dumps(data, separators=(',', ':')).replace('</', '<\\/'))
                .replace('__BUILT__', built))
    out = os.path.join(HERE, 'cost_explorer.html')
    with open(out, 'w', encoding='utf-8') as fh:
        fh.write(page)
    print(f"Wrote {out}: {len(data['annual'])} yearly rows, {len(data['summary'])} totals, built {built}")


if __name__ == '__main__':
    main()
