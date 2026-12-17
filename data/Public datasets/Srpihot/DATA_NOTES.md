# Hebei industrial biogas plant | Data notes

Use [Hebei_daily_395.csv](Hebei_daily_395.csv) for daily forecasts. The [original workbook](Original%20data%20of%20biogas%20plant.xlsx), source README and MIT license are preserved alongside it.

- [Research repository](https://github.com/Srpihot/prediction-for-characteristics-of-digestion-products)
- [Chemical Engineering Journal study, volume 498, 155582](https://www.sciencedirect.com/science/article/pii/S1385894724070736)

The study describes a full-scale wet digestion plant run by Hebei Polycarbon Biotechnology Co., Ltd. The workbook does not specify daily feed composition or reactor IDs. Treat it as one plant series.

## Coverage and validation

| Segment | First date | Last date | Daily rows |
|---|---|---|---:|
| 1 | 2022-06-01 | 2022-09-30 | 122 |
| 2 | 2023-01-01 | 2023-09-30 | 273 |

The two source sheets contain 365 training days and 30 validation days. The CSV preserves those labels in source_split. Dates are unique. No rows were inserted or imputed. Reset lag windows at each segment_id. Never link September 2022 to January 2023 as successive days. The 92 missing dates cover October through December 2022.

## Variables

- temperature_c is fermentation temperature. material_m3 is daily raw material volume. It does not specify volatile solids or organic loading.
- water_kt, electricity_kwh and diesel_kg retain the published units of water consumption, electricity consumption and transport fuel. Water consumption is not necessarily dilution water. The only missing entries are 42 diesel values.
- tac_mg_l and vfa_mg_l each have a single repeated value within each observed month. The validation header labels TAC as total salinity. Confirm its definition and measurement dates before interpreting it as alkalinity or using it for prediction. Avoid both fields in a first forecast if result availability is unknown.
- biogas_m3 and methane_pct are the daily targets. methane_m3_estimated equals biogas_m3 times methane_pct divided by 100, assuming representative daily methane percentage on a compatible volume basis. It is not independently metered.
- residue_kg and slurry_m3 are digestate outputs. Use only prior values for next-day forecasting.
- Preserve September 2023 for final testing. Compare forecasts against persistence for both days and gas composition. Use only information known at forecast time. The observed methane ranges shift from 50–62% to 61–69% between segments.

## Other folders

[Hainan](https://github.com/Polmol0703/Biogas_TS_Prediction) includes alternative versions of the same plant history and a separate Shenzhen workbook. Use HainanClean.csv for feed composition analysis. Do not stack the overlapping files or treat BioCNG as raw methane. No separate license was apparent in this repository.

[Muscatine](https://github.com/hunter-schroer/municipal-biogas-forecasting) contains LABS-raw.csv for municipal co-digestion. [Original deposit](https://doi.org/10.25820/data.006715). It has no methane percentage.

[MuneebX00](https://github.com/MuneebX00/Biogas-Time-Series-ML-Engine) is a 60-day example. Its provenance as hourly plant measurements is unverified. Exclude from experimental evaluation.
