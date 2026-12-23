# Nodal transmission model

An optional layer beside Gamma's seven zones. It works out, hour by hour, how much wind and solar in Ireland (IE) has to be held back to keep every 110 kV, 220 kV and 400 kV circuit within its rating, including after the loss of any one circuit. Nothing in `Gamma.py` calls it and no existing Gamma result changes.

## Result

Percentages are IE wind constraint as a share of IE available wind energy. No parameter was adjusted to match the record.

| Year | Recorded (%) | Model (%) | Correlation of daily energy |
|---|---|---|---|
| 2021 | 4.5 | 2.0 | 0.82 |
| 2022 | 4.8 | 3.3 | 0.80 |
| 2023 | 4.2 | 2.9 | 0.71 |
| 2024 | 5.1 | 2.7 | 0.66 |
| 2025 | 6.7 | 4.7 | 0.84 |

The model is below the record in every year, so it is not used in place of Gamma's zone limits.

Build-up for 2025, each row adding to the one above:

| Step | Model (%) |
|---|---|
| Trial set-up: intact network, one capacity factor for the island, no trade | 1.4 |
| Recorded trade, hydro, curtailment and minimum units | 0.7 |
| ERA5 wind at each farm | 2.2 |
| 2025 outage programme | 3.9 |
| Grid transformers | 4.1 |
| Uncontrollable farms stay on | 4.1 |
| Cross-border 110 kV ties at zero flow | 4.5 |
| Only committed units redispatch (full model) | 4.7 |

Zones for 2025, controllable farms, % of their available energy:

| Zone | Recorded | Model |
|---|---|---|
| NW | 13.0 | 12.2 |
| W | 10.2 | 8.1 |
| MID | 12.0 | 4.0 |
| NE | 0.4 | 6.3 |
| SE | 1.6 | 2.8 |
| SW | 1.9 | 1.1 |

Sensitivities for 2025: 2.6% without outages, 4.9% when farms are cut in EirGrid-style groups instead of by the least amount (with either the model's own group membership or EirGrid's published one), and 6.5% when post-contingency flow is held to 100% of rating instead of 110%. The last is close to the recorded total, but the zones do not match (MID 5.6% against 12.0%, NE 8.3% against 0.4%, NW 16.9% against 13.0%). It is a sensitivity and not a calibration.

### Midlands and north-east

Three 2025 outages near Derryiron and Cushaling were missing or on the wrong circuit in the first version. Correcting them moved MID from 3.3% to 4.0%. EirGrid's published groups move it to 4.1%. Most of the MID shortfall remains and its cause is not established. Cauteen, Lisheen, Thurles, Ikerrin and Kill Hill hold 36% of available controllable MID wind, and the model cuts 0.8% there against 5.7% at the other MID stations. EirGrid lists voltage constraint groups at Cauteen and Thurles, which a real-power model cannot reproduce. Voltage is therefore a candidate, but if the other stations were right those five would need a 23% cut to reach the recorded MID figure. The record used here is by zone, so this cannot be tested by station.

The NE overshoot looks like a separate error. On nine sample days in October and November 2025 it comes mainly from the 110 kV circuits around Louth (Drybridge-Louth, Meath Hill-Louth, Gorman-Meath Hill) on loss of the Gorman-Louth 220 kV circuit, while the MID cuts come from circuits around Cushaling, Rinawade and Lanesboro. EirGrid's published groups for the north-east cover other circuits. Splitting of the 110 kV network at Louth, which is not modelled, is a possible reason.

Tables are in `analysis/output/nodal/`.

## Method

1. **Network** (`network.py`). DC load flow on EirGrid's 2024 study cases (winter peak and summer valley), all-island, with shift factors and line outage factors. Lines and grid transformers are both monitored and tripped. Ratings follow EirGrid's seasons; spring and autumn use the mean of the summer and winter ratings. Circuits uprated during 2025 take their new rating from the date they returned to service.
2. **Outages** (`outages.py`). Each circuit in EirGrid's Transmission Outage Programme is matched by name to the network and switched off on its published dates. Where a station has since been built into a circuit, one leg of the new route is opened.
3. **Farms and weather** (`sites.py`). Connected IE wind and solar farms from the ECP-GSS-1 generation list are placed on their 110 kV node. ERA5 100 m wind speed sets how output is spread between wind farms each hour. The total is scaled to recorded availability, so ERA5 does not change the energy available.
4. **Dispatch** (`dispatch.py`). Recorded curtailment is removed first. Interconnector flows, the flow across the border, hydro, demand and Northern Ireland generation are as recorded. A linear programme then moves thermal plant and, where that is not enough, cuts wind and solar by the smallest amount that clears the overloads. A farm is used only if at least 5% of its cut reaches the overloaded circuit. Post-contingency flows may reach 110% of rating.

Assumptions that are ours, not EirGrid's: the thermal merit order, 700 MW of headroom on committed units, minimum output of 45% of capacity for a combined cycle, the wind farm power curve, and solar output spread by capacity.

## Limits

- The network is the end-2024 case in every year. For 2021 to 2023 it contains circuits and stations that were not yet built.
- The outage programmes online for 2021 to 2023 are plans from February to April of each year, not outcomes. The 2024 file covers only part of the year. The 2025 file (3 November 2025) covers the full year. Forced outages are in none of them.
- Real power only. Voltage limits, which EirGrid lists for Cauteen, Ballylickey and Thurles, are not modelled.
- Station reconfiguration (sectionalising) is not modelled. EirGrid uses it to reduce constraint, so the model can overstate constraint in places.
- Northern Ireland constraint is not modelled. NI output is an input.
- Distribution network limits are not modelled.

## Running it

```
pip install fsspec h5py aiohttp                              # only for the ERA5 download
python analysis/nodal/fetch.py 2021 2022 2023 2024 2025      # about 160 MB kept in Data_inputs/nodal_cache/ (not committed)
python analysis/nodal/validate.py                            # tables in analysis/output/nodal/
```

`dispatch.run(year, Options(...))` runs one year. It uses `os.fork`, so on Windows it needs WSL.

## Data and acknowledgements

This model uses data published by EirGrid plc and SONI Limited, which is gratefully acknowledged. EirGrid and SONI have not reviewed or endorsed the model or its results, and make no warranty for the data. The files are downloaded from their publisher and are not redistributed here.

- EirGrid and SONI, *All-Island Ten-Year Transmission Forecast Statement 2024*, study files: network, ratings, demand by station, generators.
- EirGrid, *Transmission Outage Programme*, 2021 to 2025 editions, and *Transmission Outage Programme 2026 Overview* (2025 uprates).
- EirGrid and SONI, *System Data Quarter Hourly*, 2020 to 2025.
- EirGrid and SONI, *Wind Dispatch Tool Constraint Group Overview*, 1 February 2024: how constraint groups are formed, and their membership.
- EirGrid, ECP-GSS-1 generation list and dispatch down records (already in `Data_inputs/`).
- Station coordinates: EirGrid Transmission Development Plan 2024 map, as extracted in O. Doherty's `ecp-dashboard` repository on GitHub. It shows no licence, so the file is downloaded and not copied here.
- ERA5: Hersbach, H. *et al.* (2020). The ERA5 global reanalysis. *Quarterly Journal of the Royal Meteorological Society*, 146(730), 1999-2049. https://doi.org/10.1002/qj.3803. Contains modified Copernicus Climate Change Service information, read from the NSF NCAR archive. Neither the European Commission nor ECMWF is responsible for any use made of it.
