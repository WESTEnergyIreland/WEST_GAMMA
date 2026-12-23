# Nodal transmission model

An optional layer beside Gamma's seven zones. It works out, hour by hour, how much wind and solar in Ireland (IE) has to be held back to keep every 110 kV, 220 kV and 400 kV circuit within its rating, including after the loss of any one circuit. Nothing in `Gamma.py` calls it and no existing Gamma result changes.

## Result

Percentages are IE wind constraint as a share of IE available wind energy. No parameter was adjusted to match the record.

| Year | Recorded (%) | Model (%) | Correlation of daily energy |
|---|---|---|---|
| 2021 | 4.5 | 1.4 | 0.86 |
| 2022 | 4.8 | 2.6 | 0.79 |
| 2023 | 4.2 | 2.4 | 0.75 |
| 2024 | 5.1 | 2.7 | 0.68 |
| 2025 | 6.7 | 4.8 | 0.83 |

The model is below the record in every year, so it is not used in place of Gamma's zone limits.

Build-up for 2025, each row adding to the one above:

| Step | Model (%) |
|---|---|
| Trial set-up: intact network, one capacity factor for the island, no trade | 1.4 |
| Recorded trade, hydro, curtailment and minimum units | 0.7 |
| ERA5 wind at each farm | 2.3 |
| 2025 outage programme | 4.3 |
| Grid transformers | 4.5 |
| Uncontrollable farms stay on | 4.5 |
| Cross-border 110 kV ties at zero flow | 4.9 |
| Only committed units redispatch | 5.2 |
| Farms only from their connection (full model) | 4.8 |

Zones for 2025, controllable farms, % of their available energy:

| Zone | Recorded | Model |
|---|---|---|
| NW | 13.0 | 7.7 |
| W | 10.2 | 9.2 |
| MID | 12.0 | 5.9 |
| NE | 0.4 | 6.5 |
| SE | 1.6 | 2.9 |
| SW | 1.9 | 1.4 |

Sensitivities for 2025: 2.4% without outages, 4.9% when farms are cut in EirGrid-style groups instead of by the least amount (with either the model's own group membership or EirGrid's published one), and 6.7% when post-contingency flow is held to 100% of rating instead of 110%. The last equals the recorded total, but the zones do not match (MID 8.5% against 12.0%, NE 8.4% against 0.4%). It is a sensitivity and not a calibration.

### Station-by-station test, 24 October to 30 November 2026

`window.py` replaces the weather with the availability SEMO published for 127 wind units, uses the metered output of the power stations and the circuits SEMO listed as open each day, and compares the cuts with SEMO's dispatch instructions at 72 stations. Nothing about each farm's output is estimated except for farms without a SEMO unit, which hold 13% of the available energy. The window ends when EirGrid's system data end.

Unit matching: 57 units by registered name, 70 by size and output pattern against EirGrid's list of controllable farms (`controllable_2026.csv`, `semo_farms.csv`). Constraint computed from SEMO for November 2026 is within 0.6 points of EirGrid's published figure in all six regions (MID 14.5 against 13.9, W 9.5 against 9.1, NW 8.9 against 8.6, SW 3.7 against 3.5, SE 0.7 against 0.6, NE 0.0 against 0.0).

Percentages are of the available wind energy of each group, after curtailment.

| Group | Recorded | Model, SEMO's daily outages | Model, EirGrid's annual outage programme |
|---|---|---|---|
| All IE wind | 7.0 | 4.8 | 3.3 |
| Bog farms: Bogtown, Mount Lucas, Kilcumber, Philipstown, Knockdrin | 24.3 | 15.2 | 13.3 |
| Mayo and Sligo: Glenree, Cunghill, Bellacorick, Srahnakilly, Tawnaghmore | 23.8 | 18.1 | 18.0 |
| Other W, NW and MID | 7.0 | 3.4 | 1.1 |
| SW | 4.3 | 2.1 | 1.0 |
| SE | 0.5 | 0.0 | 0.0 |
| NE | 0.0 | 11.5 | 6.7 |

What the test shows:

- **The weather input is not the cause of the shortfall.** With each farm's own availability and the annual outage programme the model gives about half of the record.
- **The outage programme is part of the cause.** SEMO lists the breakers that are open on each day (report BM-088). Over the window this gives 1,113 circuit-days out of service against 840 in EirGrid's programme for 2026, with 649 in both. The Moneypoint to Dunstown 400 kV line was due back on 18 September 2026 and was still open through the whole window. Both Dunstown 400/220 kV transformers and the Woodland to Maynooth 220 kV line were also out.
- **The hours when the west and south-west are cut together have an explanation.** In 65 of the 911 hours most south-west farms are cut with those of W, NW and MID. These hours hold 35% of the recorded constraint (37.9 of 108.9 GWh). With the recorded cuts applied, flow on the Shannonbridge to Maynooth 220 kV line after the worst single loss averages 101% of rating in those hours, against 94% in other windy hours and 46% in the rest. With the annual programme it averaged 63%. The worst loss is the Oldstreet to Woodland 400 kV line in 59 of the 65 hours. This agrees with EirGrid's description of its Shannonbridge to Maynooth constraint group. EirGrid has not published the reason for these cuts, so this is an inference from the network. The model now gives 26.4 GWh in these hours, against 17.0 GWh with the annual programme.
- **The bog farms are held back by the two 110 kV routes towards Dublin.** With the recorded cuts applied, in hours when these farms are cut, Maynooth-Timahoe on loss of Cushaling-Newbridge averages 97% of rating and Cushaling-Newbridge on loss of Mount Lucas-Thornsberry averages 93%. EirGrid's published group for Mount Lucas and Kilcumber (February 2024) protects Thornsberry-Derryiron, which averages 76%. In 30 windy hours without a cut, Cushaling-Newbridge is at 107%, so a single protected circuit is not established. No later group list was found.
- **Edenderry was missing.** The biomass station at Cushaling (122.5 MW in the study case) uses the same lines as the bog farms. The assumed merit order left it off. SEMO metered it above 5 MW in every hour of the window, 65 MW on average. It is now must-run, like the other biomass and waste plant.
- **North-east farms are cut in the model and were not in the record, and the actual outages make this worse.** The overloads are on Drybridge-Gorman on loss of Gorman-Maynooth, and Drybridge-Louth on loss of Gorman-Louth. They also appear when the recorded cuts are applied, so EirGrid dealt with them by a means other than cutting these farms. That means is not published. The model is not adjusted for it.

Holding post-contingency flow to 100% of rating instead of 110% gives 6.9%, close to the record, but NE is then 15.7% against 0.0% and NW 5.3% against 10.1%. As for 2025, this is a sensitivity and not a calibration.

SEMO's data for the longer period to 22 December 2026 are in `semo_stations.csv`. Mount Lucas, Moanvane, Cloncreen and Yellow River are cut in the same hours 72% to 90% of the time.

Method: constraint is availability above the local limit in force (LOCL, until LCLO); curtailment is what a system limit (CURL, until CRLO) takes from the rest. Under a local limit, metered output is 97.5% of what this gives. Metering is published in MWh per half hour although the field is named MW.

EirGrid also states that a Wind Dispatch Tool limit does not follow later rises in a farm's availability, so real cuts can exceed the least needed. The model has no such effect.

### North-east in 2025

NE is far above the record. Outages take it from 0.4% to 3.2% in the build-up, and holding the cross-border 110 kV ties at zero flow takes it from 3.5% to 5.7%. Opening Drybridge-Louth and Meath Hill-Louth all year lowers it from 6.5% to 4.1%, so the 110 kV network at Louth explains part of the overshoot at most. There is no published statement that EirGrid opens these lines, so this is a test and not part of the model. The circuit that binds for most hours in the north-east is Garballagh-Gorman on loss of Corduff-Gallanstown (631 hours).

EirGrid does say that it opens the Kinnegad circuit at Mullingar to reduce constraint in the west. Opening it all year changes no zone by more than 0.2 points.

Tables are in `analysis/output/nodal/`.

## Method

1. **Network** (`network.py`). DC load flow on EirGrid's 2024 study cases (winter peak and summer valley), all-island, with shift factors and line outage factors. Lines and grid transformers are both monitored and tripped. Ratings follow EirGrid's seasons; spring and autumn use the mean of the summer and winter ratings. Circuits uprated during 2025 take their new rating from the date they returned to service, as does the Derryiron busbar.
2. **Outages** (`outages.py`). For 2021 to 2025, each circuit in EirGrid's Transmission Outage Programme is matched by name to the network and switched off on its published dates. Where a station has since been built into a circuit, one leg of the new route is opened. For the station test, the breakers SEMO lists as open at noon (UTC) each day are matched to circuits by station and circuit number (`semo.py`, `semo_station_codes.csv`). A standby transformer at Corduff, which the study case holds open, is switched in when another transformer there is out.
3. **Farms and weather** (`sites.py`). Connected IE wind and solar farms from the ECP-GSS-1 generation list are placed on their 110 kV node. ERA5 100 m wind speed sets how output is spread between wind farms each hour. The total is scaled to recorded availability, so ERA5 does not change the energy available. Farms connected after July 2022 enter service between the two dates in `farm_connections.csv`: wind farms so that regional capacity matches EirGrid's year-end figures, solar farms between the freeze dates of successive ECP generation lists. The dates are inferred, not published. Croaghonagh (138 MW) and Drehid (60 MW) are connected in the GSS-1 list but absent from EirGrid's regional capacity at the end of 2025, so they are out of service in all years here. Regions follow EirGrid's own farm list: Corderry, Garvagh, Sliabh Bawn and Moneypoint are W and Barrymore is SE, unlike in `area_zone_map.csv`.
4. **Dispatch** (`dispatch.py`). Recorded curtailment is removed first. Interconnector flows, the flow across the border, hydro, demand and Northern Ireland generation are as recorded. A linear programme then moves thermal plant and, where that is not enough, cuts wind and solar by the smallest amount that clears the overloads. A farm is used only if at least 5% of its cut reaches the overloaded circuit. Post-contingency flows may reach 110% of rating.

Assumptions that are ours, not EirGrid's: the thermal merit order, must-run output of 60% of capacity for biomass, waste and combined heat and power plant, 700 MW of headroom on committed units, minimum output of 45% of capacity for a combined cycle, the wind farm power curve, and solar output spread by capacity.

## Limits

- The network is the end-2024 case in every year. For 2021 to 2023 it contains circuits and stations that were not yet built.
- The outage programmes online for 2021 to 2023 are plans from February to April of each year, not outcomes. The 2024 file covers only part of the year. The 2025 file (3 November 2025) covers the full year. Forced outages and overruns are in none of them. In the 2026 station test, using actual outages raised constraint from 3.3% to 4.8% of available wind energy, so the programmes are likely to explain part of the shortfall in 2021 to 2025. SEMO does not keep its daily list online for those years.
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

The station test needs the SEMO reports of its window, which SEMO keeps online for about 60 days:

```
python analysis/nodal/fetch.py 2026
python analysis/nodal/semo.py FOLDER                         # downloads to FOLDER and builds the availability table
python analysis/nodal/window.py
```

## Data and acknowledgements

This model uses data published by EirGrid plc and SONI Limited, which is gratefully acknowledged. EirGrid and SONI have not reviewed or endorsed the model or its results, and make no warranty for the data. The files are downloaded from their publisher and are not redistributed here.

- EirGrid and SONI, *All-Island Ten-Year Transmission Forecast Statement 2024*, study files: network, ratings, demand by station, generators.
- EirGrid, *Transmission Outage Programme*, 2021 to 2026 editions, and *Transmission Outage Programme 2026 Overview* (2025 uprates).
- EirGrid and SONI, *System Data Quarter Hourly*, 2020 to 2026.
- EirGrid and SONI, *Wind Dispatch Tool Constraint Group Overview*, 1 February 2024: how constraint groups are formed, and their membership.
- EirGrid, ECP-GSS-1 generation list and dispatch down records (already in `Data_inputs/`).
- EirGrid, *Dispatch Down Summary Report*, version 25 (2026): regional record and the list of controllable farms by region and station.
- EirGrid, *SW T4202 Wind Dispatch Tool Constraint Group Update*, 2021, published by SEMO: how limits behave when availability rises.
- EirGrid, ECP-2.2, ECP-2.3 and ECP-2.4 generation lists, and EirGrid and SONI, *Annual Renewable Energy Constraint and Curtailment Report*, 2022 to 2025: connection dates and regional capacity.
- SEMO, public reports BM-001, BM-037, BM-038, BM-086, BM-088 and BM-101: dispatch instructions, availability, metering by unit and daily transmission outages.
- Station coordinates: EirGrid Transmission Development Plan 2024 map, as extracted in O. Doherty's `ecp-dashboard` repository on GitHub. It shows no licence, so the file is downloaded and not copied here.
- ERA5: Hersbach, H. *et al.* (2020). The ERA5 global reanalysis. *Quarterly Journal of the Royal Meteorological Society*, 146(730), 1999-2049. https://doi.org/10.1002/qj.3803. Contains modified Copernicus Climate Change Service information, read from the NSF NCAR archive. Neither the European Commission nor ECMWF is responsible for any use made of it.
