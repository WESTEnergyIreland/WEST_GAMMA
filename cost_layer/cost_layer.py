"""Cost layer for Gamma: puts euros against a finished Gamma run.

Gamma has no costs. This script reads each scenario's forecast_results.csv, multiplies
capacities and energies by the unit costs in cost_assumptions_*.csv, and writes annual
system cost, present value and levelised system cost (EUR/MWh of demand) for a low, central
and high cost case. Gamma itself is not changed and does not need to be re-run to change a cost.

    python cost_layer.py <scenario_outputs folder> [--end 2050] [--out cost_outputs]

Money is in real base-year EUR. What is counted:
  - Capital: each technology's capacity is tracked in vintages. A new MW pays an annuity
    (capex x capital recovery factor) for its life, at the capex of the year it was built,
    and is rebuilt at the then capex when its life ends. Capacity that Gamma lowers is
    retired oldest first. Capacity present in the first forecast year is assumed half way
    through its life (exclude its capital with --exclude-existing-capex).
  - Fixed O&M on the capacity in each year.
  - Gas fuel and carbon on Gas_Power_TWh_GCV (oil-fired output is not costed).
  - Imports at an import price, less export revenue.
  - Network reinforcement: EUR per kW of capacity added after the first forecast year. The
    grid row's gamma_column lists what counts, for example
    "_added:Wind_Onshore_GW+Wind_Offshore_GW+Solar_Cap_GW". This prices every year.
    The older method, gamma_column "_headroom_increase_MW", prices EUR per kW of zonal
    headroom added and cannot price the years after Gamma removes zonal limits (after 2035
    in the paper scenarios); those years are flagged.
Reported but NOT added to system cost (transfers between consumers and generators):
  - compensation for recoverable grid constraint and for curtailment.
Also reported: the wind and solar cost per MWh available and per MWh actually used, and
the share of wind and solar cost spent on output that is dispatched down.
"""
import argparse
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
CASES = ('low', 'central', 'high')
HEADROOM_LIMITS_REMOVED_MW = 100_000.0


def crf(rate, life):
    """Capital recovery factor: annuity per EUR of capex."""
    if rate == 0:
        return 1.0 / life
    g = (1.0 + rate) ** life
    return rate * g / (g - 1.0)


def load_assumptions(folder):
    tech = pd.read_csv(os.path.join(folder, 'cost_assumptions_technologies.csv'))
    par = pd.read_csv(os.path.join(folder, 'cost_assumptions_parameters.csv')).set_index('parameter')
    return tech, par


def param(par, name, case):
    return float(par.loc[name, case])


def headroom_stock_kw(df):
    """Zonal headroom added since the first forecast year (kW), and a limits-removed flag."""
    cols = [c for c in df.columns if c.startswith('Headroom_') and c.endswith('_MW')]
    if not cols:
        return pd.Series(0.0, index=df.index), pd.Series(False, index=df.index)
    h = df[cols].fillna(0.0)
    removed = (h > HEADROOM_LIMITS_REMOVED_MW).any(axis=1)
    total = h.sum(axis=1)
    base = total.iloc[0]
    stock, last = [], 0.0
    for t, flag in zip(total, removed):
        if not flag:
            last = max(0.0, t - base)
        stock.append(last)  # frozen at the last priced value once limits are removed
    return pd.Series(stock, index=df.index) * 1000.0, removed


def added_stock_kw(df, spec, scale):
    """Capacity added since the first forecast year (kW), summed over the '+'-separated columns."""
    cols = [c.strip() for c in spec.split(':', 1)[1].split('+')]
    missing = [c for c in cols if c not in df.columns]
    if missing:
        sys.exit(f'grid row: column(s) {missing} not in forecast_results.csv')
    total = df[cols].fillna(0.0).sum(axis=1) * scale
    return (total - total.iloc[0]).clip(lower=0.0).cummax()


def annualise(years, stock_kw, capex_by_year, fom_per_kw, life, rate, base_year,
              include_existing_capex=True):
    """Vintage capital accounting. Returns annual capital charge, fixed O&M and capital spend (EUR)."""
    k = crf(rate, life)
    vintages = []  # dicts: built, kw, capex, paid (False for excluded existing capital)
    capital, fom, spend = [], [], []
    for i, (y, s) in enumerate(zip(years, stock_kw)):
        s = 0.0 if not np.isfinite(s) else max(0.0, float(s))
        cap_now = capex_by_year[y]
        spent = 0.0
        if i == 0 and s > 0:
            vintages.append({'built': y - life // 2, 'kw': s, 'capex': cap_now,
                             'paid': include_existing_capex})
        for v in vintages:  # end of life: rebuild at today's capex
            if y - v['built'] >= life:
                v.update(built=y, capex=cap_now, paid=True)
                spent += v['kw'] * cap_now
        current = sum(v['kw'] for v in vintages)
        if s > current + 1e-9:
            vintages.append({'built': y, 'kw': s - current, 'capex': cap_now, 'paid': True})
            spent += (s - current) * cap_now
        elif s < current - 1e-9:
            excess = current - s
            for v in sorted(vintages, key=lambda v: v['built']):
                take = min(v['kw'], excess)
                v['kw'] -= take
                excess -= take
                if excess <= 1e-9:
                    break
            vintages = [v for v in vintages if v['kw'] > 1e-9]
        capital.append(sum(v['kw'] * v['capex'] * k for v in vintages if v['paid']))
        fom.append(s * fom_per_kw)
        spend.append(spent)
    return np.array(capital), np.array(fom), np.array(spend)


def cost_scenario(df, tech, par, case, include_existing_capex):
    df = df[df['Data_Type'] == 'Forecast'].sort_values('Year').reset_index(drop=True)
    years = df['Year'].astype(int).tolist()
    rate = param(par, 'discount_rate', case)
    base_year = int(param(par, 'base_year', case))
    out = pd.DataFrame({'Year': years})
    headroom_kw, limits_removed = headroom_stock_kw(df)
    uses_headroom = (tech['gamma_column'] == '_headroom_increase_MW').any()
    out['Network_Limits_Removed'] = limits_removed.values & uses_headroom

    capital_total = np.zeros(len(df))
    for _, t in tech.iterrows():
        name = t['technology']
        if t['gamma_column'] == '_headroom_increase_MW':
            stock = headroom_kw.values
        elif str(t['gamma_column']).startswith('_added:'):
            stock = added_stock_kw(df, t['gamma_column'], float(t['column_scale_to_kw'])).values
        elif t['gamma_column'] in df.columns:
            stock = df[t['gamma_column']].fillna(0.0).values * float(t['column_scale_to_kw'])
        else:
            print(f"   warning: column {t['gamma_column']} not in results; {name} not costed")
            stock = np.zeros(len(df))
        capex0 = float(t[f'capex_{case}'])
        chg = float(t['capex_change_pct_per_year']) / 100.0
        capex_by_year = {y: capex0 * (1.0 + chg) ** (y - base_year) for y in years}
        cap, fom, spend = annualise(years, stock, capex_by_year, float(t[f'fom_{case}']),
                                    int(t['life_years']), rate, base_year, include_existing_capex)
        out[f'{name}_EURm'] = (cap + fom) / 1e6
        out[f'{name}_capital_spend_EURm'] = spend / 1e6
        capital_total += cap + fom

    twh = 1e6  # MWh per TWh
    gas_mwh = df['Gas_Power_TWh_GCV'].fillna(0.0).values * twh
    co2_price = np.minimum(
        param(par, 'carbon_price_base', case)
        + param(par, 'carbon_price_change', case) * (np.array(years) - base_year),
        param(par, 'carbon_price_cap', case))
    co2_t = gas_mwh * param(par, 'gas_emission_factor', case)
    out['Gas_Fuel_EURm'] = gas_mwh * param(par, 'gas_price', case) / 1e6
    out['Carbon_EURm'] = co2_t * co2_price / 1e6
    out['CO2_Mt'] = co2_t / 1e6
    out['Imports_EURm'] = df.get('Import_TWh', 0.0).fillna(0.0).values * twh * param(par, 'import_price', case) / 1e6
    out['Export_Revenue_EURm'] = -df.get('Export_TWh', 0.0).fillna(0.0).values * twh * param(par, 'export_price', case) / 1e6

    tech_cols = [f'{n}_EURm' for n in tech['technology']]
    out['Total_System_Cost_EURm'] = out[tech_cols + ['Gas_Fuel_EURm', 'Carbon_EURm',
                                                     'Imports_EURm', 'Export_Revenue_EURm']].sum(axis=1)
    dem = df['Dem_TWh'].values
    out['Demand_TWh'] = dem
    out['System_Cost_EUR_per_MWh'] = out['Total_System_Cost_EURm'] / dem  # EURm/TWh = EUR/MWh

    # Transfers (not system cost)
    out['Constraint_Compensation_EURm'] = (df['Recoverable_Grid_Constraint_TWh'].fillna(0.0).values
                                           * twh * param(par, 'constraint_compensation', case) / 1e6)
    out['Curtailment_Compensation_EURm'] = (df['Operational_Curtailment_Oversupply_TWh'].fillna(0.0).values
                                            * twh * param(par, 'curtailment_compensation', case) / 1e6)

    # Wind and solar cost per MWh available and per MWh used
    wind_cost = out['onshore_wind_EURm'] + out['offshore_wind_EURm']
    solar_cost = out['solar_pv_EURm']
    wind_used = df['Wind_Gen_TWh'].values
    wind_loss = df['TotLoss_%'].values / 100.0
    solar_used = df['Solar_Gen_TWh'].values
    solar_loss = df['Solar_TotLoss_%'].values / 100.0
    with np.errstate(divide='ignore', invalid='ignore'):
        out['Wind_Loss_%'] = wind_loss * 100
        out['Wind_EUR_per_MWh_Available'] = wind_cost / (wind_used / (1.0 - wind_loss))
        out['Wind_EUR_per_MWh_Used'] = wind_cost / wind_used
        out['Solar_Loss_%'] = solar_loss * 100
        out['Solar_EUR_per_MWh_Available'] = solar_cost / (solar_used / (1.0 - solar_loss))
        out['Solar_EUR_per_MWh_Used'] = solar_cost / solar_used
    out['RES_Cost_on_Dispatched_Down_Output_EURm'] = wind_cost * wind_loss + solar_cost * solar_loss
    out['Discount_Factor'] = 1.0 / (1.0 + rate) ** (np.array(years) - base_year)
    return out


def summarise(scenario, case, out, start, end):
    w = out[(out['Year'] >= start) & (out['Year'] <= end)]
    df_ = w['Discount_Factor']
    pv_cost = (w['Total_System_Cost_EURm'] * df_).sum()
    pv_dem = (w['Demand_TWh'] * df_).sum()
    row = {
        'Scenario': scenario, 'Case': case, 'From': int(w['Year'].min()), 'To': int(w['Year'].max()),
        'PV_System_Cost_EURbn': pv_cost / 1e3,
        'Levelised_System_Cost_EUR_per_MWh': pv_cost / pv_dem,
        'PV_Gas_and_Carbon_EURbn': ((w['Gas_Fuel_EURm'] + w['Carbon_EURm']) * df_).sum() / 1e3,
        'PV_Network_Reinforcement_EURbn': (w['grid_reinforcement_EURm'] * df_).sum() / 1e3,
        'PV_RES_Cost_on_Dispatched_Down_EURbn': (w['RES_Cost_on_Dispatched_Down_Output_EURm'] * df_).sum() / 1e3,
        'PV_Constraint_Compensation_EURbn (transfer)': (w['Constraint_Compensation_EURm'] * df_).sum() / 1e3,
        'Cumulative_CO2_Mt': w['CO2_Mt'].sum(),
        'Years_With_Network_Unpriced': int(w['Network_Limits_Removed'].sum()),
    }
    for y in (2030, 2040, 2050):
        r = w[w['Year'] == y]
        if len(r):
            r = r.iloc[0]
            row[f'{y}_System_EUR_per_MWh'] = r['System_Cost_EUR_per_MWh']
            row[f'{y}_Wind_EUR_per_MWh_Avail'] = r['Wind_EUR_per_MWh_Available']
            row[f'{y}_Wind_EUR_per_MWh_Used'] = r['Wind_EUR_per_MWh_Used']
    return row


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('outputs', help="Gamma's scenario_outputs folder")
    ap.add_argument('--assumptions', default=HERE, help='folder with cost_assumptions_*.csv')
    ap.add_argument('--out', default=os.path.join(HERE, 'cost_outputs'))
    ap.add_argument('--start', type=int, default=None, help='first year of the PV window (default: first forecast year)')
    ap.add_argument('--end', type=int, default=2050, help='last year of the PV window')
    ap.add_argument('--scenarios', nargs='*', help='only these scenario folders')
    ap.add_argument('--exclude-existing-capex', action='store_true',
                    help='do not charge capital for capacity present in the first forecast year')
    a = ap.parse_args(argv)

    tech, par = load_assumptions(a.assumptions)
    names = sorted(d for d in os.listdir(a.outputs)
                   if os.path.isfile(os.path.join(a.outputs, d, 'forecast_results.csv')))
    if a.scenarios:
        names = [n for n in names if n in a.scenarios]
    if not names:
        sys.exit(f'No scenario folders with forecast_results.csv in {a.outputs}')

    os.makedirs(a.out, exist_ok=True)
    rows = []
    for name in names:
        print(f'{name}')
        df = pd.read_csv(os.path.join(a.outputs, name, 'forecast_results.csv'))
        for case in CASES:
            out = cost_scenario(df, tech, par, case, not a.exclude_existing_capex)
            os.makedirs(os.path.join(a.out, name), exist_ok=True)
            out.round(4).to_csv(os.path.join(a.out, name, f'cost_by_year_{case}.csv'), index=False)
            start = a.start if a.start is not None else int(out['Year'].min())
            rows.append(summarise(name, case, out, start, a.end))
    summary = pd.DataFrame(rows)
    summary.round(2).to_csv(os.path.join(a.out, 'cost_summary.csv'), index=False)

    pd.set_option('display.width', 200)
    show = summary[summary['Case'] == 'central'][[
        'Scenario', 'From', 'To', 'PV_System_Cost_EURbn', 'Levelised_System_Cost_EUR_per_MWh',
        'PV_Gas_and_Carbon_EURbn', 'PV_RES_Cost_on_Dispatched_Down_EURbn', 'Years_With_Network_Unpriced']]
    print('\nCENTRAL CASE (draft costs - do not quote)')
    print(show.round(1).to_string(index=False))
    print(f'\nWritten: {os.path.join(a.out, "cost_summary.csv")} and <scenario>/cost_by_year_<case>.csv')


if __name__ == '__main__':
    main()
