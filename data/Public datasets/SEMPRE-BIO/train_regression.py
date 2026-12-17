"""Compare ridge regressions on matched dates for next-day R1 biogas production."""

import hashlib
import json

import numpy as np
import pandas as pd
import sklearn
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from evaluate import ROOT


TARGET = "target_biogas_l_per_24h"
GAS = ["gas_l_lag1", "gas_l_lag2", "gas_l_lag3", "gas_l_lag7", "gas_change_l_1d",
       "gas_mean_l_3d", "gas_mean_l_7d", "gas_sd_l_7d"]
EXTRA = {
    "gas_only": [],
    "methane_pct": ["methane_pct_lag1"],
    "methane_volume": ["methane_l_lag1"],
    "feed_mass": ["manure_g_lag1", "manure_g_lag2", "manure_g_lag3", "manure_g_lag7",
                  "manure_total_g_3d", "manure_total_g_7d"],
    "organic_loading": ["loading_g_vs_per_l_lag1", "loading_mean_g_vs_per_l_3d",
                        "loading_mean_g_vs_per_l_7d"],
    "hydrogen_sulfide": ["h2s_ppm_lag1"],
}
METHODS = ["yesterday", "seven_day_mean", *EXTRA]
TEST_MONTHS = ["2023-05", "2023-06", "2023-07"]
ALPHAS = (0.1, 1.0, 10.0, 100.0)


def load_complete_dates(path):
    data = pd.read_csv(path, parse_dates=["issue_date", "target_date"]).set_index("target_date")
    if (not data.index.is_unique or not data.index.is_monotonic_increasing
            or not (data.index - data.issue_date).eq(pd.Timedelta(days=1)).all()):
        raise ValueError("Expected ordered, unique target dates one day after each issue.")
    columns = GAS + [col for group in EXTRA.values() for col in group] + [TARGET]
    complete = data.dropna(subset=columns)
    if not np.isfinite(complete[columns].to_numpy()).all():
        raise ValueError("Non-finite measurements in the prepared data.")
    return complete


def fit_regression(train, columns):
    # Compare penalties on the last three consecutive blocks of 10 available
    # dates in this training period. Each inner fit uses only preceding dates.
    if len(train) < 50:
        raise ValueError("At least 20 initial training dates and 30 tuning dates are required.")
    x, y = train[columns], train[TARGET]
    losses = {}
    for alpha in ALPHAS:
        estimator = make_pipeline(StandardScaler(), Ridge(alpha=alpha, solver="svd"))
        errors = []
        for start in range(len(train) - 30, len(train), 10):
            estimator.fit(x.iloc[:start], y.iloc[:start])
            validation = slice(start, start + 10)
            pred = estimator.predict(x.iloc[validation]).clip(min=0)
            errors.append(mean_absolute_error(y.iloc[validation], pred))
        losses[alpha] = np.mean(errors)
    alpha = min(losses, key=losses.get)
    return make_pipeline(StandardScaler(), Ridge(alpha=alpha, solver="svd")).fit(x, y)


def forecast_month(data, month):
    test = data.loc[month]
    train = data.loc[data.index < pd.Timestamp(month)]
    if train.index.max() > test.issue_date.min():
        raise ValueError("Training label is unavailable at the first forecast issue date.")
    forecasts = test[["issue_date", TARGET]].copy()
    forecasts["training_through"] = train.index.max()
    forecasts["training_rows"] = len(train)
    forecasts["yesterday"] = test["gas_l_lag1"]
    forecasts["seven_day_mean"] = test["gas_mean_l_7d"]
    for name, extra in EXTRA.items():
        columns = GAS + extra
        model = fit_regression(train, columns)
        forecasts[name] = model.predict(test[columns]).clip(min=0)
    return forecasts


def mae_by_method(forecasts):
    return forecasts[METHODS].sub(forecasts[TARGET], axis=0).abs().mean()


def paired_intervals(forecasts):
    # Resample the same blocks for every method, preserving paired errors and
    # short runs of difficult dates. Seven scored dates may span gaps in H2S.
    n = len(forecasts)
    rng = np.random.default_rng(42)
    starts = rng.integers(0, n - 6, size=(5000, (n + 6) // 7))
    samples = (starts[:, :, None] + np.arange(7)).reshape(5000, -1)[:, :n]
    errors = forecasts[METHODS].sub(forecasts[TARGET], axis=0).abs()
    bounds = {}
    for reference in ("yesterday", "gas_only"):
        gains = errors.rsub(errors[reference], axis=0).to_numpy()
        lower, upper = np.quantile(gains[samples].mean(axis=1), [0.025, 0.975], axis=0)
        for j, name in enumerate(METHODS):
            bounds.setdefault(name, {}).update({f"gain_vs_{reference}_p025": lower[j],
                                                f"gain_vs_{reference}_p975": upper[j]})
    return bounds


def summarize(forecasts):
    periods = {"all_evaluation": forecasts, "selection_may_june": forecasts.loc[:"2023-06"]}
    periods.update({month: forecasts.loc[month] for month in TEST_MONTHS})
    rows = []
    for period, pred in periods.items():
        error = mae_by_method(pred)
        bounds = paired_intervals(pred)
        for name in METHODS:
            rows.append({"period": period, "method": name, "n": len(pred),
                         "mae": error[name], "rmse": root_mean_squared_error(pred[TARGET], pred[name]),
                         "r2": r2_score(pred[TARGET], pred[name]),
                         "mae_gain_vs_yesterday": error["yesterday"] - error[name],
                         "mae_gain_vs_gas_only": error["gas_only"] - error[name], **bounds[name]})
    return pd.DataFrame(rows)


def export_research_model(data, choice, source):
    columns = GAS + EXTRA[choice]
    model = fit_regression(data, columns)
    scaler, ridge = model.steps[0][1], model.steps[1][1]
    weights = ridge.coef_ / scaler.scale_
    intercept = float(ridge.intercept_ - weights @ scaler.mean_)
    restored = (data[columns].to_numpy() @ weights + intercept).clip(min=0)
    np.testing.assert_allclose(restored, model.predict(data[columns]).clip(min=0))
    record = {
        "target": "next calendar day R1 biogas (L/24 h)", "method": choice,
        "estimator": "standardized ridge regression", "sklearn_version": sklearn.__version__,
        "selection": "lowest pooled MAE of the regressions on May and June common evaluation dates",
        "alpha": ridge.alpha, "training_rows": len(data),
        "first_training_target": str(data.index.min().date()),
        "last_training_target": str(data.index.max().date()),
        "source_table_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "formula": "max(0, intercept + sum(raw_feature * coefficient))",
        "intercept": intercept, "coefficients": dict(zip(columns, weights.tolist())),
    }
    (ROOT / "regression_model.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def main():
    source = ROOT / "next_day_features.csv"
    data = load_complete_dates(source)
    early = pd.concat([forecast_month(data, month) for month in TEST_MONTHS[:-1]])
    choice = mae_by_method(early)[list(EXTRA)].idxmin()
    forecasts = pd.concat([early, forecast_month(data, TEST_MONTHS[-1])])
    scores = summarize(forecasts)
    forecasts.to_csv(ROOT / "regression_forecasts.csv", date_format="%Y-%m-%d")
    scores.to_csv(ROOT / "regression_scores.csv", index=False)
    export_research_model(data, choice, source)
    print(f"Selected before July: {choice}")
    print(scores.pivot(index="method", columns="period", values="mae").round(3).to_string())
    print(scores.query("period == 'all_evaluation'").round(3).to_string(index=False))


if __name__ == "__main__":
    main()
