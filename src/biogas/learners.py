"""Regression and LSTM learners. Each one predicts what the anchor forecast misses."""
from __future__ import annotations

import numpy as np
import torch
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import RidgeCV
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from torch import nn

from . import settings as cfg


class TableLearner:
    """Scikit-learn model on the feature table."""

    def __init__(self, model):
        self.model = model

    def fit(self, data, y):
        self.model.fit(data.x, y)
        return self

    def predict(self, data):
        return self.model.predict(data.x)


class RidgeLearner(TableLearner):
    """Ridge regression. Its penalty is chosen with time-ordered validation splits."""

    def __init__(self, gap: int):
        self.gap = gap

    def splits(self, count: int):
        for n in (5, 4, 3, 2):
            if count - self.gap - n * (count // (n + 1)) >= 20:
                return TimeSeriesSplit(n_splits=n, gap=self.gap)
        return None  # too few days: scikit-learn's leave-one-out

    def fit(self, data, y):
        ridge = RidgeCV(np.logspace(-1, 4, 21), cv=self.splits(len(y)))
        self.model = make_pipeline(StandardScaler(), ridge).fit(data.x, y)
        return self


class _Net(nn.Module):
    """LSTM over the recent days, joined with the feature table."""

    def __init__(self, channels, features, hidden=24):
        super().__init__()
        self.lstm = nn.LSTM(channels, hidden, batch_first=True)
        self.drop = nn.Dropout(0.2)
        self.out = nn.Linear(hidden + features, 1)

    def forward(self, sequence, x):
        last_day = self.lstm(sequence)[0][:, -1]
        return self.out(torch.cat([self.drop(last_day), x], dim=1))[:, 0]


class LSTMLearner:
    """Average of several small LSTMs with early stopping.

    The last 15 % of the training days decide when to stop. `gap` days are left out
    before them so that no target overlaps both parts.
    """

    def __init__(self, gap: int, seeds=cfg.SEEDS, max_epochs=120, patience=12):
        self.gap, self.seeds = gap, seeds
        self.max_epochs, self.patience = max_epochs, patience

    def _scaled(self, data):
        s = (data.sequence - self.s_mean) / self.s_std
        x = (data.x - self.x_mean) / self.x_std
        return torch.tensor(s, dtype=torch.float32), torch.tensor(x, dtype=torch.float32)

    def fit(self, data, y):
        split = int(len(y) * 0.85)
        train = slice(0, max(split - self.gap, 1))
        self.s_mean = data.sequence[train].mean((0, 1))
        self.s_std = data.sequence[train].std((0, 1)) + 1e-6
        self.x_mean, self.x_std = data.x[train].mean(0), data.x[train].std(0) + 1e-6
        self.y_mean, self.y_std = y[train].mean(), y[train].std() + 1e-6
        s, x = self._scaled(data)
        t = torch.tensor((y - self.y_mean) / self.y_std, dtype=torch.float32)
        count = train.stop
        self.nets = []
        for seed in self.seeds:
            torch.manual_seed(seed)
            net = _Net(s.shape[2], x.shape[1])
            step = torch.optim.Adam(net.parameters(), lr=3e-3, weight_decay=1e-3)
            best, waited, state = np.inf, 0, None
            for _ in range(self.max_epochs):
                net.train()
                for batch in torch.randperm(count).split(32):
                    step.zero_grad()
                    nn.functional.huber_loss(net(s[batch], x[batch]), t[batch]).backward()
                    step.step()
                net.eval()
                with torch.no_grad():
                    loss = float(nn.functional.huber_loss(net(s[split:], x[split:]), t[split:]))
                if loss < best - 1e-4:
                    best, waited = loss, 0
                    state = {k: v.clone() for k, v in net.state_dict().items()}
                else:
                    waited += 1
                    if waited >= self.patience:
                        break
            net.load_state_dict(state)
            self.nets.append(net.eval())
        return self

    def predict(self, data):
        s, x = self._scaled(data)
        with torch.no_grad():
            runs = [net(s, x).numpy() for net in self.nets]
        return np.mean(runs, axis=0) * self.y_std + self.y_mean


def make_learner(name: str, gap: int):
    if name == "ridge":
        return RidgeLearner(gap=gap)
    if name == "forest":
        return TableLearner(
            RandomForestRegressor(
                300, min_samples_leaf=8, max_features=0.5, random_state=0, n_jobs=1
            )
        )
    if name == "lstm":
        return LSTMLearner(gap=gap)
    raise ValueError(f"unknown learner: {name}")
