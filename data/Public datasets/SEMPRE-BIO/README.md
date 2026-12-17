# SEMPRE-BIO next-day biogas experiment

**Decision.** Keep recorded manure mass as a candidate input for a later regression experiment. On this pilot run, weighting recent gas production by similarity in feed amount reduced mean absolute error (MAE) by 0.08 L/day, or 0.46%, against the same gas history alone. It increased error in the final month. Yesterday’s gas had the lowest MAE across the full comparison. These results give little evidence for using feed amounts to schedule production.

## Source and cleaning

The workbook is from Katti et al.’s pilot-scale study of agricultural residues. The original download is saved as [source.xlsx](source.xlsx). Its 210,472 bytes match the published MD5 checksum `a3790b4c4b150cbc043859444400c35c`. The study used two 72 L reactors in series. This experiment follows the primary mesophilic reactor (R1) through its manure-only run. The downstream reactor and the separate manure–yeast experiment have different inputs and outputs. [Zenodo dataset](https://zenodo.org/records/15691684) · [Study and reactor description](https://biblio.ugent.be/publication/01KEH2P7PJ6TBBYM685WAJRVAN)

| Check | Finding |
|---|---|
| Source series | The sheet named “Manure AD” contains 168 dated rows from 13 February through 30 July 2023. Columns A and B are the calendar date and trial day, D is manure mass, E is organic loading, I is biogas volume and K is methane volume. |
| Start-up | The first day records 111 g of manure, a blank biogas value and a methane entry of zero. Its feed supplies the preceding dose for the first gas observation. Gas scoring and the clean daily table start on 14 February. |
| Continuity | 167 consecutive complete dates, 14 February through 30 July. Each date occurs once. No gaps, imputation, smoothing or outlier removal. |
| Feed | 0–2,658 g/day, including one explicitly recorded zero on 18 February. Organic loading spans 0–3.81 g VS/L. |
| Gas | Daily biogas spans 6.07–201.18 L and methane spans 3.99–131.39 L. All 167 methane volumes are between zero and the corresponding biogas volume. Methane percentage in the clean CSV is calculated from the two volumes and spans 48.89–72.17%. |
| Timing and composition | The sheet records calendar days. It does not specify a feeding time or a separate composition profile for each daily dose. The forecast assumes the day’s recorded feed and gas total are available at day close. |

## Comparison design

The target is the next calendar day's R1 biogas volume in L/24 h. All rules use the same 160 target dates, 21 February through 30 July. The first seven gas readings supply the initial history. Each forecast is issued after the preceding day closes. The actual feed or gas on the target day never enters its forecast.

1. **Yesterday’s biogas.** Repeat the last daily gas volume.
2. **Gas history alone.** Average the seven most recent daily gas volumes.
3. **Gas history with past feed.** Use the same seven gas volumes. Pair each historical volume with the manure mass recorded the day before it. Compare those masses with the most recently delivered mass. Weight the closest historical match 7 and the farthest 1, averaging ranks for ties, then take the weighted mean of gas volumes. This tests one specific hypothesis about a one-day feed response.

The seven-day window and weights were fixed before scoring. There was no algorithm training, parameter search, or calibration. MAE is the primary comparison because it expresses a typical forecast miss in production units. RMSE weights large misses more heavily.

## Results

| Fixed forecast | All 160 days MAE | All 160 days RMSE | All 160 days R² | First 130 days MAE | Final 30 days MAE | Final 30 days R² |
|---|---:|---:|---:|---:|---:|---:|
| Yesterday’s biogas | 15.94 | 26.37 | 0.407 | 12.46 | 31.04 | −0.831 |
| Gas history alone | 18.26 | 25.58 | 0.442 | 16.49 | 25.95 | −0.146 |
| Gas history with past feed | 18.18 | 25.98 | 0.425 | 15.93 | 27.94 | −0.237 |

MAE and RMSE are L/day. The feed-weighted forecast had lower absolute error than gas history alone on 96 days and higher error on 64. The average gain was 0.084 L/day. An exploratory 95% moving-block bootstrap interval for that gain was −0.64 to +0.83 L/day (5,000 resamples of paired errors in seven-day blocks, seed 42). The interval is descriptive because operating conditions changed over the run.

Feed weighting reduced MAE in February, March and April and increased it in May, June and July. From 1 May to 30 July, manure deliveries stayed between 2,484 and 2,658 g/day while gas spanned 9.70–201.18 L/day. That period offers little variation in dose from which to learn how much to feed. It also shows that similar feed masses can accompany very different production. The results cover one pilot reactor and one feedstock. Farm-scale performance, responses to changes in feed composition, and the effect of choosing a new dose still need separate evidence.

## Training inputs

The regression comparison uses gas history as its starting point. It adds methane concentration, methane volume, delivered manure mass, organic loading or R1 hydrogen sulfide one group at a time. Methane volume and derived methane percentage are evaluated separately because either can be calculated from the other given gas volume. The model inputs include only readings through the issue day. Research results from this single pilot require confirmation on another run.

The [candidate inputs](next_day_features.csv) have one row per issue day paired with the following day's gas total. Lag 1 means the day that just closed. Rolling windows end on that same day. The final column is the outcome for scoring or training. There are 166 pairs, including 160 with seven complete days of gas history. R1 hydrogen sulfide readings were joined by trial day from the worksheet named “Mnure_H2S” and cross-checked against the recorded feed mass. Of the 166 issue days, 153 have a reading and 148 have both a reading and seven complete gas days. Missing observations and incomplete windows remain blank. A zero in the source remains zero. Operational use assumes each chosen sensor or automatically logged input has reached the service by issue time.

The “Manure_VFAs” sheet also contains intermittent volatile fatty acid and FOS/TAC measurements. Their sample dates do not establish when results were released. Keep these for a separate comparison once result availability and a matching farm measurement are established. The selected daily series does not contain intraday feeding times. Trial-day numbers and experimental phase labels are excluded because their relationship to production could be specific to this experiment.

## Trained regression results

Repeating yesterday’s production gave the lowest overall MAE, **20.40 L/day**. The gas-only regression had an MAE of 22.87 L/day. Adding organic loading was the only addition to reduce that error overall, to 22.64 L/day. Its advantage over gas history alone was 0.23 L/day, with an approximate paired 95% interval of −0.17 to +0.71 L/day. The evidence does not support requiring an extra sensor for this forecast.

| Method | May MAE | June MAE | July MAE | Pooled MAE | Pooled RMSE | Pooled R² |
|---|---:|---:|---:|---:|---:|---:|
| Yesterday’s production | 12.43 | 21.07 | 27.33 | **20.40** | 31.56 | 0.344 |
| Seven-day gas mean | 17.20 | 28.08 | **26.89** | 24.28 | 32.44 | 0.307 |
| Gas history regression | 12.57 | 21.92 | 33.83 | 22.87 | 31.81 | 0.334 |
| Gas history + methane concentration | 12.55 | 21.96 | 34.48 | 23.08 | 31.97 | 0.327 |
| Gas history + methane volume | **12.37** | 22.32 | 34.18 | 23.06 | 32.17 | 0.318 |
| Gas history + feed mass | 13.79 | 24.15 | 33.75 | 24.02 | 32.90 | 0.287 |
| Gas history + organic loading | 12.82 | 21.79 | 33.04 | 22.64 | **31.53** | **0.345** |
| Gas history + hydrogen sulfide | 16.28 | 23.83 | 34.19 | 24.83 | 33.20 | 0.274 |

MAE and RMSE are in L/day. Organic loading narrowly improved RMSE over persistence but raised MAE by 2.24 L/day. The study goal of R² ≥ 0.80 remains unmet. By pooled May–June MAE, gas history alone ranked first among the regressions (17.58 L/day), behind yesterday’s production (17.06 L/day). Its July MAE rose to 33.83 L/day against 27.33 L/day for persistence.

### How the regressions were tested

- All six regressions and both baselines use the same 148 complete target dates out of 166 prepared pairs. Six dates lack a full gas history and another 12 lack H₂S. Complete-case selection keeps both training and evaluation comparable. Results apply to dates with these readings available.
- Train first on 65 complete dates through April. Refit on 91 and 121 earlier dates for June and July respectively. Score one next-day forecast per eligible target date in May (26), June (30) and July (27). Each month's coefficients stay fixed through the month. Daily inputs update at each issue time.
- Each fit uses standardized linear ridge regression. Select its penalty from 0.1, 1, 10 and 100 by MAE on the last three successive 10-date blocks within its training period. Fit the scaler and coefficients only on preceding dates each time, then refit both on the full training period. Forecasts have a lower bound of zero.
- Use pooled May–June MAE to select the research model before evaluating the July regressions. July was examined earlier in the fixed-rule study, so it provides a chronological check within this project. The separately saved research model is refit on all 148 dates after scoring. Its coefficients did not produce the reported evaluation forecasts.
- The [scores](regression_scores.csv) include descriptive paired intervals for MAE gains using 5,000 resamples of seven consecutive scored dates (seed 42). They reflect this run only. The [forecasts](regression_forecasts.csv) record each target, issue date, training cutoff, and each method’s forecast. An independent calculation using the ridge normal equations reproduced all six models’ evaluation forecasts and the exported coefficients’ predictions.

## Files and reproduction

- [daily_clean.csv](daily_clean.csv) contains the 167 complete measurements in source units.
- [next_day_comparison.csv](next_day_comparison.csv) contains issue and target dates, available feed, actual production, and the three fixed forecasts in L/day.
- [scores.csv](scores.csv) contains MAE, RMSE, R² and signed bias by method for the full period, first 130 days, final 30 days and each calendar month. February covers eight scored dates.
- [evaluate.py](evaluate.py) recreates the CSVs and prints the uncertainty estimate using only Python 3.10+ and its standard library. Run the following command from the project root.
- [prepare_features.py](prepare_features.py) creates the candidate input table without fitting any model. Run it from the project root with the second command.
- [train_regression.py](train_regression.py) generates the matched-date forecasts, scores and [fitted research model](regression_model.json). The experiment used Python 3.14.2, NumPy 2.4.3, pandas 3.0.1 and scikit-learn 1.8.0.

```powershell
python -B "Public datasets/SEMPRE-BIO/evaluate.py"
python -B "Public datasets/SEMPRE-BIO/prepare_features.py"
python -B "Public datasets/SEMPRE-BIO/train_regression.py"
```
