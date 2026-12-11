# Gamma cost layer

Puts euros against a finished Gamma run. Gamma is not changed and does not need re-running
to change a cost: edit the two CSVs and run this script again (a few seconds).

```
python cost_layer.py ..\scenario_outputs
python make_cost_page.py
python cost_layer.py <scenario_outputs> --end 2040 --scenarios EirGrid_Extended
python cost_layer.py <scenario_outputs> --exclude-existing-capex
```

Writes `cost_outputs/cost_summary.csv` (one row per scenario and cost case) and
`cost_outputs/<scenario>/cost_by_year_{low,central,high}.csv`.

`make_cost_page.py` writes the charts to `cost_explorer.html`. To view them, open
`cost_explorer.html` in a web browser (Chrome, Edge or Firefox): double-click it, or run
`start cost_explorer.html`. The charts are drawn by JavaScript, so an editor's preview pane may
show the page without them. Do not open `cost_explorer_template.html`: it holds no data.

## ALL COST VALUES ARE PLACEHOLDERS

Every number in `cost_assumptions_technologies.csv` and `cost_assumptions_parameters.csv` is
an order-of-magnitude placeholder. Replace them with sourced values (and cite them) before any
result is quoted. Money is real base-year EUR.

## What is counted

| Item                                                                                 | From Gamma column                                                           | Treatment                                                                                   |
| ------------------------------------------------------------------------------------ | --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| Onshore, offshore wind, solar, storage (power + energy), firm plant, interconnectors | capacity columns named in the technology CSV                                | vintage annuity at capex x CRF(discount rate, life), rebuilt at end of life; plus fixed O&M |
| Network reinforcement                                                                | rise in the sum of `Headroom_*_MW` after the first forecast year            | as above, EUR per kW of headroom                                                            |
| Gas fuel and carbon                                                                  | `Gas_Power_TWh_GCV`                                                         | gas price; emission factor x carbon price path                                              |
| Imports / exports                                                                    | `Import_TWh`, `Export_TWh`                                                  | price / revenue (zero unless Gamma ran with `GAMMA_IC_DISPATCH=1`)                          |
| Constraint and curtailment compensation                                              | `Recoverable_Grid_Constraint_TWh`, `Operational_Curtailment_Oversupply_TWh` | reported as transfers, **not** added to system cost                                         |

Key outputs: total system cost per year; present value over the window; levelised system cost
(PV cost / PV demand, EUR/MWh); wind and solar cost per MWh available vs per MWh used
(the gap is the cost of dispatch-down); the part of wind and solar cost spent on output that
is dispatched down.

## Limits

- **Network cost after 2035 in the paper scenarios is missing.** EirGrid_Extended and
  Historical_Trend remove zonal limits from 2036 (+1,000 GW headroom, a bounding case). That
  grid is not priced; those years are flagged (`Network_Limits_Removed`,
  `Years_With_Network_Unpriced`). Compare scenarios with limits kept, or add a lump-sum cost.
- System cost, not prices. Gamma has no market, so nothing here is a wholesale price or a
  generator's revenue.
- Costs a given scenario; does not find the cheapest one.
- Existing capacity in the first forecast year is charged capital as if half way through its
  life (use `--exclude-existing-capex` to treat it as sunk). Firm plant uses
  `Firm_Capacity_Net_of_IC_Credit_GW` so interconnectors are not counted twice.
- Oil-fired output and non-power gas are not costed. The cases move all costs (and the
  discount rate) together; for one-at-a-time sensitivity, edit the CSV.

To fold into the WEST repository: `cost_layer.py` to `analysis/`, the CSVs to `Data_inputs/`,
on a branch with a pull request (per `WORKFLOW.md`).
