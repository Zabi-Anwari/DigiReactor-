"""Matched-date, expanding-window LSTM experiment for next-day R1 gas."""

import hashlib

import numpy as np
import pandas as pd
import torch
from torch import nn

from train_regression import EXTRA, GAS, ROOT, TARGET, TEST_MONTHS, fit_regression, load_complete_dates


GROUPS = {**EXTRA, "all_parameters": [col for cols in EXTRA.values() for col in cols]}
SEEDS = (11, 29, 47)
EPOCHS = (5, 15, 30, 60)
SEQUENCE = [f"gas_day_minus_{lag}" for lag in range(7, 0, -1)]


def load_data():
    data = load_complete_dates(ROOT / "next_day_features.csv")
    daily = pd.read_csv(ROOT / "daily_clean.csv", parse_dates=["date"]).set_index("date")
    gas = daily.biogas_l_per_24h
    for lag, column in zip(range(7, 0, -1), SEQUENCE):
        data[column] = gas.loc[data.index - pd.Timedelta(days=lag)].to_numpy()
    np.testing.assert_allclose(data[SEQUENCE[-1]], data.gas_l_lag1)
    np.testing.assert_allclose(data[SEQUENCE].mean(axis=1), data.gas_mean_l_7d)
    np.testing.assert_allclose(data[TARGET], gas.loc[data.index])
    return data


def inputs(data, extra):
    return torch.tensor(data[SEQUENCE + extra].to_numpy(), dtype=torch.float32)


class GasLSTM(nn.Module):
    """Forecast a correction to the most recent gas reading."""

    def __init__(self, extra_count):
        super().__init__()
        self.recurrent = nn.LSTM(1, 8, batch_first=True)
        self.head = nn.Sequential(nn.Linear(8 + extra_count, 8), nn.Tanh(), nn.Linear(8, 1))
        nn.init.zeros_(self.head[-1].weight)
        nn.init.zeros_(self.head[-1].bias)
        self.register_buffer("center", torch.zeros(7 + extra_count))
        self.register_buffer("scale", torch.ones(7 + extra_count))
        self.register_buffer("delta_scale", torch.ones(()))

    def set_scales(self, x, y):
        # Use one scale for gas across the sequence; static channels have their own.
        self.center[:7] = x[:, :7].mean()
        self.scale[:7] = x[:, :7].std(unbiased=False).clamp_min(1e-6)
        if x.shape[1] > 7:
            self.center[7:] = x[:, 7:].mean(dim=0)
            self.scale[7:] = x[:, 7:].std(dim=0, unbiased=False).clamp_min(1e-6)
        self.delta_scale.copy_((y - x[:, 6]).square().mean().sqrt().clamp_min(1e-6))

    def forward(self, x):
        scaled = (x - self.center) / self.scale
        _, (hidden, _) = self.recurrent(scaled[:, :7].unsqueeze(-1))
        correction = self.head(torch.cat((hidden[-1], scaled[:, 7:]), dim=1)).squeeze(1)
        return x[:, 6] + correction * self.delta_scale


def train_member(x, y, seed, epochs, validate=None):
    torch.manual_seed(seed)
    model = GasLSTM(x.shape[1] - 7)
    model.set_scales(x, y)
    optimizer = torch.optim.Adam(model.parameters(), lr=0.01)
    loss_fn = nn.SmoothL1Loss()
    validation_predictions = {}
    for epoch in range(1, epochs + 1):
        optimizer.zero_grad()
        loss = loss_fn((model(x) - y) / model.delta_scale, torch.zeros_like(y))
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        optimizer.step()
        if validate is not None and epoch in EPOCHS:
            with torch.no_grad():
                validation_predictions[epoch] = model(validate).clamp_min(0).numpy()
    return model.eval(), validation_predictions


def fit_ensemble(train, extra):
    x = inputs(train, extra)
    y = torch.tensor(train[TARGET].to_numpy(), dtype=torch.float32)
    # Only earlier dates determine the epoch count. Repeat the fit with all the
    # training dates and newly computed scales before forecasting the next block.
    validation = [train_member(x[:-20], y[:-20], seed, max(EPOCHS), x[-20:])[1]
                  for seed in SEEDS]
    losses = {}
    for epoch in EPOCHS:
        preds = np.mean([member[epoch] for member in validation], axis=0)
        losses[epoch] = np.abs(preds - y[-20:].numpy()).mean()
    best = min(losses, key=losses.get)
    return [train_member(x, y, seed, best)[0] for seed in SEEDS], best


@torch.no_grad()
def predict_members(models, x):
    return np.column_stack([m(x).clamp_min(0).numpy() for m in models])


def forecast_month(data, reference, month):
    train = data.loc[data.index < pd.Timestamp(month)]
    test = data.loc[month]
    ridge = reference.loc[month]
    pd.testing.assert_index_equal(test.index, ridge.index)
    if (not ridge.training_through.eq(train.index.max()).all()
            or not ridge.training_rows.eq(len(train)).all()
            or not ridge.issue_date.equals(test.issue_date)
            or train.index.max() > test.issue_date.min()):
        raise ValueError("Mismatch with the regression training or forecast dates.")
    np.testing.assert_allclose(ridge[TARGET], test[TARGET])
    np.testing.assert_allclose(ridge.yesterday, test.gas_l_lag1)
    forecasts = []
    for group, extra in GROUPS.items():
        models, epochs = fit_ensemble(train, extra)
        members = predict_members(models, inputs(test, extra))
        rows = ridge[["issue_date", "training_through", "training_rows", TARGET, "yesterday"]].copy()
        rows["group"] = group
        rows["epochs"] = epochs
        rows["lstm"] = members.astype(float).mean(axis=1)
        for i, seed in enumerate(SEEDS):
            rows[f"lstm_seed_{seed}"] = members[:, i]
        if group in EXTRA:
            rows["regression"] = ridge[group]
        else:
            columns = GAS + extra
            pooled = fit_regression(train, columns)
            rows["regression"] = pooled.predict(test[columns]).clip(min=0)
        forecasts.append(rows.reset_index())
    return pd.concat(forecasts, ignore_index=True)


def summarize(forecasts):
    dates = forecasts.target_date
    periods = {"all_evaluation": forecasts, "selection_may_june": forecasts[dates < "2023-07-01"]}
    periods.update({m: forecasts[dates.dt.strftime("%Y-%m") == m] for m in TEST_MONTHS})
    scores = []
    for period, pred in periods.items():
        base = pred.loc[pred.group == "gas_only"].set_index("target_date").lstm
        for group, rows in pred.groupby("group", sort=False):
            actual = rows[TARGET].to_numpy()
            errors = rows.lstm.to_numpy() - actual
            mae = np.abs(errors).mean()
            record = {"period": period, "group": group, "n": len(rows), "lstm_mae": mae,
                      "lstm_rmse": np.sqrt(np.mean(errors**2)),
                      "lstm_r2": 1 - np.mean(errors**2) / np.var(actual)}
            # Paired 7-scored-date blocks follow the earlier regression report.
            n = len(rows)
            starts = np.random.default_rng(42).integers(0, n - 6, (5000, (n + 6) // 7))
            blocks = (starts[:, :, None] + np.arange(7)).reshape(5000, -1)[:, :n]
            for name, values in (("yesterday", rows.yesterday), ("regression", rows.regression),
                                 ("gas_only_lstm", base.loc[rows.target_date])):
                delta = np.abs(values.to_numpy() - actual) - np.abs(errors)
                lo, hi = np.quantile(delta[blocks].mean(axis=1), [0.025, 0.975])
                record.update({f"{name}_mae": np.abs(values.to_numpy() - actual).mean(),
                               f"gain_vs_{name}": delta.mean(),
                               f"gain_vs_{name}_p025": lo, f"gain_vs_{name}_p975": hi})
            for seed in SEEDS:
                record[f"seed_{seed}_mae"] = (rows[f"lstm_seed_{seed}"] - actual).abs().mean()
            scores.append(record)
    return pd.DataFrame(scores)


def main():
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    data = load_data()
    reference = pd.read_csv(ROOT / "regression_forecasts.csv", index_col="target_date",
                            parse_dates=["issue_date", "target_date", "training_through"])
    early = pd.concat([forecast_month(data, reference, month) for month in TEST_MONTHS[:-1]])
    choice = early.assign(error=(early.lstm - early[TARGET]).abs()).groupby("group").error.mean().idxmin()
    forecasts = pd.concat([early, forecast_month(data, reference, TEST_MONTHS[-1])], ignore_index=True)
    forecasts.to_csv(ROOT / "lstm_forecasts.csv", index=False, date_format="%Y-%m-%d")
    scores = summarize(forecasts)
    scores.to_csv(ROOT / "lstm_scores.csv", index=False)

    models, epochs = fit_ensemble(data, GROUPS[choice])
    bundle = {"method": choice, "columns": SEQUENCE + GROUPS[choice], "epochs": epochs,
              "seeds": list(SEEDS), "torch_version": str(torch.__version__),
              "source_sha256": hashlib.sha256((ROOT / "next_day_features.csv").read_bytes()).hexdigest(),
              "training_rows": len(data), "training_through": str(data.index.max().date()),
              "members": [m.state_dict() for m in models]}
    path = ROOT / "lstm_model.pt"
    torch.save(bundle, path)
    restored = torch.load(path, map_location="cpu", weights_only=True)
    clones = [GasLSTM(len(GROUPS[choice])) for _ in SEEDS]
    for clone, state in zip(clones, restored["members"], strict=True):
        clone.load_state_dict(state)
    x = inputs(data, GROUPS[choice])
    np.testing.assert_array_equal(predict_members(clones, x), predict_members(models, x))
    print("Selected on May and June:", choice, "| final refit epochs:", epochs)
    print(scores.pivot(index="group", columns="period", values="lstm_mae").round(3).to_string())
    print(scores[scores.period == "all_evaluation"].round(4).to_string(index=False))


if __name__ == "__main__":
    main()
