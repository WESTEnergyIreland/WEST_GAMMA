# Nodal transmission model

An optional layer beside Gamma's seven zones. It works out, hour by hour, how much wind and solar in Ireland (IE) has to be held back to keep every 110 kV, 220 kV and 400 kV circuit within its rating, including after the loss of any one circuit. Nothing in `Gamma.py` calls it and no existing Gamma result changes.

## Result

Percentages are IE wind constraint as a share of IE available wind energy. No parameter was adjusted to match the record.

| Year | Recorded (%) | Model (%) | Correlation of daily energy |
|---|---|---|---|
| 2021 | 4.5 | 1.4 | 0.86 |
| 2022 | 4.8 | 2.6 | 0.79 |
| 2023 | 4.2 | 2.5 | 0.76 |
| 2024 | 5.1 | 2.8 | 0.68 |
| 2025 | 6.7 | 4.5 | 0.82 |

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
| Only committed units redispatch | 4.7 |
| Farms only from their connection (full model) | 4.5 |

Zones for 2025, controllable farms, % of their available energy:

| Zone | Recorded | Model |
|---|---|---|
| NW | 13.0 | 7.8 |
| W | 10.2 | 9.4 |
| MID | 12.0 | 3.0 |
| NE | 0.4 | 6.6 |
| SE | 1.6 | 3.2 |
| SW | 1.9 | 1.4 |

Sensitivities for 2025: 2.4% without outages, 4.6% when farms are cut in EirGrid-style groups instead of by the least amount (with either the model's own group membership or EirGrid's published one), and 6.2% when post-contingency flow is held to 100% of rating instead of 110%. The last is close to the recorded total, but the zones do not match (MID 4.5% against 12.0%, NE 8.6% against 0.4%). It is a sensitivity and not a calibration.

### Midlands and north-east

MID remains far below the record and its cause is not established. EirGrid's published groups move it from 3.0% to 3.1%. 
SEMO's dispatch instructions show where the cuts fall (`semo.py`, `analysis/output/nodal/semo_stations.csv`). SEMO keeps about 60 days online, so this covers 24 October to 22 December 2026 and not 2025. Percentages are of each group's own available wind energy.

| Midlands stations | SEMO, 24 Oct to 22 Dec 2026 (%) | Model, Nov and Dec 2025 (%) | Model, all 2025 (%) |
|---|---|---|---|
| Mount Lucas, Cushaling, Philipstown, Derryiron | 16.7 | 9.8 | 6.2 |
| Lisheen, Kill Hill, Cauteen, Thurles | 3.9 | 0.7 | 1.2 |

The first group holds 49% of the available energy of the MID farms identified and 75% of their constraint. Voltage limits at Cauteen and Thurles are therefore not the main reason for the MID shortfall in that period. Mount Lucas, Moanvane, Cloncreen and Yellow River are cut in the same hours 72% to 90% of the time, which points to a common constraint. The circuit is not identified. The Wind Dispatch Tool overview used here is from February 2024, before Yellow River, Derrinlough and Cushaling wind farm were connected. In the same period the NE farms at Ratrussan, Shankill and Lislea had no constraint at all, against 5% to 8% in the model for 2025.

Method: constraint is availability above the local limit in force (LOCL, until LCLO); curtailment is what a system limit (CURL, until CRLO) takes from the rest. Under a local limit, metered output is 97.5% of what this gives. Metering is published in MWh per half hour although the field is named MW. Units are matched to stations by name, or by unit code and size where the register has no name; Moanvane is matched by size only.

NE is far above the record. Outages take it from 0.4% to 3.3% in the build-up, and holding the cross-border 110 kV ties at zero flow takes it from 3.5% to 5.8%. Opening Drybridge-Louth and Meath Hill-Louth all year lowers it from 6.6% to 4.1%, so the 110 kV network at Louth explains part of the overshoot at most. There is no published statement that EirGrid opens these lines, so this is a test and not part of the model. The circuit that binds for most hours in the north-east is Garballagh-Gorman on loss of Corduff-Gallanstown (631 hours).

EirGrid does say that it opens the Kinnegad circuit at Mullingar to reduce constraint in the west. Opening it all year changes no zone by more than 0.2 points.

Tables are in `analysis/output/nodal/`.

## Method

1. **Network** (`network.py`). DC load flow on EirGrid's 2024 study cases (winter peak and summer valley), all-island, with shift factors and line outage factors. Lines and grid transformers are both monitored and tripped. Ratings follow EirGrid's seasons; spring and autumn use the mean of the summer and winter ratings. Circuits uprated during 2025 take their new rating from the date they returned to service.
2. **Outages** (`outages.py`). Each circuit in EirGrid's Transmission Outage Programme is matched by name to the network and switched off on its published dates. Where a station has since been built into a circuit, one leg of the new route is opened.
3. **Farms and weather** (`sites.py`). Connected IE wind and solar farms from the ECP-GSS-1 generation list are placed on their 110 kV node. ERA5 100 m wind speed sets how output is spread between wind farms each hour. The total is scaled to recorded availability, so ERA5 does not change the energy available. Farms connected after July 2022 enter service between the two dates in `farm_connections.csv`: wind farms so that regional capacity matches EirGrid's year-end figures, solar farms between the freeze dates of successive ECP generation lists. The dates are inferred, not published. Croaghonagh (138 MW) and Drehid (60 MW) are connected in the GSS-1 list but absent from EirGrid's regional capacity at the end of 2025, so they are out of service in all years here. Corderry, Garvagh and Sliabh Bawn count as West, because EirGrid's regional capacities fit only that way.
4. **Dispatch** (`dispatch.py`). Recorded curtailment is removed first. Interconnector flows, the flow across the border, hydro, demand and Northern Ireland generation are as recorded. A linear programme then moves thermal plant and, where that is not enough, cuts wind and solar by the smallest amount that clears the overloads. A farm is used only if at least 5% of its cut reaches the overloaded circuit. Post-contingency flows may reach 110% of rating.

Assumptions that are ours, not EirGrid's: the thermal merit order, 700 MW of headroom on committed units, minimum output of 45% of capacity for a combined cycle, the wind farm power curve, and solar output spread by capacity.

## Limits

- The network is the end-2024 case in every year. For 2021 to 2023 it contains circuits and stations that were not yet built.
- The outage programmes online for 2021 to 2023 are plans from February to April of each year, not outcomes. The 2024 file covers only part of the year. The 2025 file (3 November 2025) covers the full year. Forced outages are in none of them.
- Real power only. Voltage limits, which EirGrid lists for Cauteen, Ballylickey and Thurles, are not modelled.
- Station reconfiguration (sectionalising) is not modelled. EirGrid's group overview describes splitting Flagford or Arva at 110 kV and opening the Kinnegad circuit at Mullingar to reduce constraint, so the model can overstate constraint in places.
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
- EirGrid, ECP-2.2, ECP-2.3 and ECP-2.4 generation lists, and EirGrid and SONI, *Annual Renewable Energy Constraint and Curtailment Report*, 2022 to 2025: connection dates and regional capacity.
- SEMO, public reports BM-001, BM-037, BM-038, BM-086 and BM-101: dispatch instructions, availability and metering by unit.
- Station coordinates: EirGrid Transmission Development Plan 2024 map, as extracted in O. Doherty's `ecp-dashboard` repository on GitHub. It shows no licence, so the file is downloaded and not copied here.
- ERA5: Hersbach, H. *et al.* (2020). The ERA5 global reanalysis. *Quarterly Journal of the Royal Meteorological Society*, 146(730), 1999-2049. https://doi.org/10.1002/qj.3803. Contains modified Copernicus Climate Change Service information, read from the NSF NCAR archive. Neither the European Commission nor ECMWF is responsible for any use made of it.
