"""Research-only LSTM and FinRL/PPO comparisons on the same chronological holdout."""
import argparse
from collections import Counter
import contextlib
import copy
from dataclasses import asdict, replace
from datetime import UTC, datetime
import inspect
import json
from pathlib import Path
import sys

from model_data import DEFAULT_EUR_RULES, public_dataset
from model_features import BUY, causal_examples
from model_portfolio import Portfolio, Risk, replay
from strategy_lab import (
    DEFAULT_HYSTERESIS,
    apply_hysteresis,
    atomic_write,
    fixed_trend,
    folds,
    iso,
    select_hysteresis,
)


def lstm_fit(bars, rows, train, test, directory, tag, *, rules=None, risk=None):
    import numpy as np
    import torch
    from sklearn.preprocessing import StandardScaler
    from torch import nn

    torch.set_num_threads(2)
    torch.manual_seed(41)
    width = 12
    risk = risk or Risk()
    rules = rules or dict(DEFAULT_EUR_RULES)
    bounded = np.nan_to_num(np.asarray([row[1] for row in rows], dtype=np.float32))
    training_end = len(train)

    class LSTM(nn.Module):
        def __init__(self, input_dim):
            super().__init__()
            self.sequence = nn.LSTM(input_dim, 16, batch_first=True)
            self.drop = nn.Dropout(0.2)
            self.head = nn.Linear(16, 3)

        def forward(self, data):
            outputs, _ = self.sequence(data)
            return self.head(self.drop(outputs[:, -1, :]))

    def _class_weights(labels_seq):
        counts = Counter(int(label) for label in labels_seq)
        total = len(labels_seq)
        n_present = max(len(counts), 1)
        return torch.tensor(
            [total / (n_present * counts[c]) if counts.get(c, 0) > 0 else 0.0 for c in range(3)],
            dtype=torch.float32,
        )

    def _make_sequences(values_arr, indices):
        return torch.tensor(
            np.asarray([values_arr[index - width + 1:index + 1] for index in indices]),
            dtype=torch.float32,
        )

    def _train_model(values_arr, train_indices, *, max_epochs=12, val_indices=None):
        torch.manual_seed(41)
        net = LSTM(values_arr.shape[1])
        optimizer = torch.optim.AdamW(net.parameters(), lr=0.003, weight_decay=1e-3)
        x_train = _make_sequences(values_arr, train_indices)
        y_train = torch.tensor([rows[index][2] for index in train_indices], dtype=torch.long)
        weights = _class_weights(y_train.tolist())
        criterion = nn.CrossEntropyLoss(weight=weights)
        if val_indices is None:
            net.train()
            for _ in range(max_epochs):
                for batch in torch.randperm(len(x_train)).split(32):
                    step = criterion(net(x_train[batch]), y_train[batch])
                    optimizer.zero_grad()
                    step.backward()
                    torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
                    optimizer.step()
            return net, max_epochs, None
        x_val = _make_sequences(values_arr, val_indices)
        y_val = torch.tensor([rows[index][2] for index in val_indices], dtype=torch.long)
        val_criterion = nn.CrossEntropyLoss()
        best_loss = float("inf")
        best_epoch = 1
        best_state = copy.deepcopy(net.state_dict())
        stale = 0
        for epoch in range(1, max_epochs + 1):
            net.train()
            for batch in torch.randperm(len(x_train)).split(32):
                step = criterion(net(x_train[batch]), y_train[batch])
                optimizer.zero_grad()
                step.backward()
                torch.nn.utils.clip_grad_norm_(net.parameters(), 1.0)
                optimizer.step()
            net.eval()
            with torch.inference_mode():
                val_loss = float(val_criterion(net(x_val), y_val).item())
            if epoch >= 3 and val_loss < best_loss - 1e-4:
                best_loss = val_loss
                best_epoch = epoch
                best_state = copy.deepcopy(net.state_dict())
                stale = 0
            elif epoch >= 3:
                if best_epoch < 3:
                    best_loss = val_loss
                    best_epoch = epoch
                    best_state = copy.deepcopy(net.state_dict())
                else:
                    stale += 1
                    if stale >= 3:
                        break
        net.load_state_dict(best_state)
        return net, best_epoch, x_val

    epochs = 12
    hysteresis = DEFAULT_HYSTERESIS
    pos = {row[0]: idx for idx, row in enumerate(rows)}
    train_positions = [pos[row[0]] for row in train]
    if training_end >= 48:
        inner_cut = training_end * 3 // 4
        inner_val = train[inner_cut:]
        inner_val_first = inner_val[0][0]
        inner_train = [row for row in train[:inner_cut] if row[3] < inner_val_first]
        inner_train_pos = [pos[row[0]] for row in inner_train]
        inner_train_indices = [idx for idx in inner_train_pos if idx >= width - 1]
        inner_val_indices = [pos[row[0]] for row in inner_val if pos[row[0]] >= width - 1]
        if (len(inner_train_indices) >= 16 and len(inner_val_indices) >= 15
                and len({rows[idx][2] for idx in inner_train_indices}) >= 2):
            inner_scaler = StandardScaler().fit(bounded[inner_train_pos])
            inner_values = np.clip(inner_scaler.transform(bounded), -8, 8)
            inner_model, best_epoch, x_val = _train_model(
                inner_values, inner_train_indices, max_epochs=12, val_indices=inner_val_indices,
            )
            inner_model.eval()
            with torch.inference_mode():
                val_probs = inner_model(x_val).softmax(dim=1).tolist()
            epochs = best_epoch
            hysteresis = select_hysteresis(bars, rules, risk, inner_val, val_probs)

    scaler = StandardScaler().fit(bounded[train_positions])
    values = np.clip(scaler.transform(bounded), -8, 8)
    train_range = [idx for idx in train_positions if idx >= width - 1]
    model, _, _ = _train_model(values, train_range, max_epochs=epochs)
    model.eval()
    test_indices = [pos[row[0]] for row in test]
    with torch.inference_mode():
        probs = model(_make_sequences(values, test_indices)).softmax(dim=1).tolist()
    decisions, _ = apply_hysteresis(test, probs, hysteresis)
    artifact = f"{tag}.lstm.pt"
    torch.save({"weights": model.state_dict(), "mean": scaler.mean_.tolist(),
                "scale": scaler.scale_.tolist(), "window": width, "hidden": 16}, directory / artifact)
    return {
        "engine": "PyTorch LSTM + scikit-learn",
        "epochs": epochs,
        "hysteresis": {
            "buy_thresh": hysteresis[0],
            "sell_thresh": hysteresis[1],
            "min_hold_bars": hysteresis[2],
            "trend_gate": hysteresis[3],
        },
        "artifact": artifact,
    }, decisions


def ppo_fit(bars, rules, train_rows, test_rows, directory, tag, *, strict_finrl=False, risk=None):
    import gymnasium as gym
    import numpy as np
    import torch
    from sklearn.preprocessing import StandardScaler

    torch.set_num_threads(2)
    risk = risk or Risk()

    def features(rows):
        return np.nan_to_num(np.asarray([row[1] for row in rows], dtype=np.float32))

    scale = StandardScaler().fit(features(train_rows))

    class MarketEnv(gym.Env):
        def __init__(self, rows, *, training=False):
            self.rows = rows
            self.training = training
            self.features = np.clip(scale.transform(features(rows)), -8, 8)
            self.action_space = gym.spaces.Discrete(3)
            self.observation_space = gym.spaces.Box(low=-100, high=100,
                                                     shape=(self.features.shape[1] + 3,), dtype=np.float32)

        def observation(self):
            index = min(self.index, len(self.rows) - 1)
            price = bars[self.rows[index][0]].close
            equity = float(self.portfolio.equity(price))
            wallet = [float(self.portfolio.cash) / 25, (equity - float(self.portfolio.cash)) / 25,
                      self.portfolio.drawdown]
            return np.clip(np.concatenate((self.features[index], wallet)), -100, 100).astype(np.float32)

        def reset(self, *, seed=None, options=None):
            super().reset(seed=seed)
            self.index = 0
            self.portfolio = Portfolio(rules, risk)
            return self.observation(), {}

        def step(self, action):
            i = self.rows[self.index][0]
            before = float(self.portfolio.equity(bars[i].close))
            prev_fills = self.portfolio.fills
            prev_dd = self.portfolio.drawdown
            prev_locked = self.portfolio.locked
            self.portfolio.execute(int(action), bars[i + 1].open)
            self.portfolio.observe(bars[i + 1].close)
            after = float(self.portfolio.equity(bars[i + 1].close))
            reward = (after - before) / 25
            if self.training:
                dd_delta = max(0.0, self.portfolio.drawdown - prev_dd)
                churn_penalty = 0.002 if self.portfolio.fills > prev_fills else 0.0
                dd_penalty = 0.40 * dd_delta + (0.15 if self.portfolio.locked and not prev_locked else 0.0)
                reward -= churn_penalty + dd_penalty
            self.index += 1
            done = (self.index == len(self.rows)) or (self.training and self.portfolio.locked)
            return self.observation(), reward, done, False, {}

    train = MarketEnv(train_rows, training=True)
    task = {"n_steps": 128, "batch_size": 32, "n_epochs": 4, "gamma": 0.99, "ent_coef": 0.01, "device": "cpu"}
    total_timesteps = 8192
    try:
        from finrl.agents.stablebaselines3.models import DRLAgent
    except ImportError:
        if strict_finrl:
            raise
        from stable_baselines3 import PPO

        model = PPO("MlpPolicy", train, seed=41, verbose=0, policy_kwargs={"net_arch": [32, 32]}, **task)
        model.learn(total_timesteps=total_timesteps)
        engine = "Stable-Baselines3 PPO"
    else:
        with contextlib.redirect_stdout(sys.stderr):
            agent = DRLAgent(train)
            model = agent.get_model("ppo", seed=41, verbose=0, policy_kwargs={"net_arch": [32, 32]},
                                    model_kwargs=task)
            model = agent.train_model(model, tb_log_name="spreadwerk_paper", total_timesteps=total_timesteps)
        engine = "FinRL DRLAgent · Stable-Baselines3 PPO"
    test = MarketEnv(test_rows)
    observation, _ = test.reset(seed=41)
    decisions = {}
    done = False
    while not done:
        i = test.rows[test.index][0] + 1
        action, _ = model.predict(observation, deterministic=True)
        decisions[i] = int(action.item())
        observation, _, done, _, _ = test.step(action)
    artifact = f"{tag}.ppo.zip"
    model.save(directory / artifact)
    return {"engine": engine, "training_steps": total_timesteps, "artifact": artifact,
            "scaler_mean": scale.mean_.tolist(), "scaler_scale": scale.scale_.tolist()}, decisions


def run_experiments(bars, rules, directory, *, market="BTCEUR", algorithm="both",
                    strict_finrl=False, tag=None, staging=None, progress=None, risk=None):
    """Fit LSTM and/or PPO models on the last chronological fold and save experimental report."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    risk = risk or Risk()
    hurdle = 2 * (risk.fee_bps + risk.slippage_bps)
    rows = list(causal_examples(bars, 4, hurdle))
    left, right = list(folds(len(rows)))[-1]
    test = rows[left:right]
    train = [row for row in rows[:left] if row[3] < test[0][0]]
    if len(train) < 12:
        raise ValueError("Mindestens 12 Trainingsbeispiele für LSTM erforderlich.")
    first, last = test[0][0] + 1, test[-1][0] + 1
    tag = tag or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    stress = replace(risk, fee_bps=max(20, 2 * risk.fee_bps), slippage_bps=max(20, 2 * risk.slippage_bps))
    report = {
        "mode": "RESEARCH",
        "market": market,
        "train": len(train),
        "test": len(test),
        "test_from": iso(bars[first].start),
        "test_until": iso(bars[last].end),
        "risk": asdict(risk),
        "baseline": {
            "cash_eur": 25,
            "passive": replay(bars, {first: BUY}, first, last, rules, risk, passive=True),
            "fixed_trend": replay(bars, fixed_trend(bars, first, last), first, last, rules, risk),
        },
    }

    def _accepts(fn, name):
        params = inspect.signature(fn).parameters.values()
        return any(p.kind == inspect.Parameter.VAR_KEYWORD or p.name == name for p in params)

    def _run():
        if algorithm in ("lstm", "both"):
            if progress is not None:
                progress("lstm")
            lstm_kwargs = {k: v for k, v in (("rules", rules), ("risk", risk)) if _accepts(lstm_fit, k)}
            meta, actions = lstm_fit(bars, rows, train, test, directory, tag, **lstm_kwargs)
            report["lstm"] = {
                **meta,
                "base": replay(bars, actions, first, last, rules, risk),
                "stress": replay(bars, actions, first, last, rules, stress),
            }
        if algorithm in ("ppo", "both"):
            if progress is not None:
                progress("ppo")
            ppo_kwargs = {"strict_finrl": strict_finrl}
            if _accepts(ppo_fit, "risk"):
                ppo_kwargs["risk"] = risk
            meta, actions = ppo_fit(bars, rules, train, test, directory, tag, **ppo_kwargs)
            report["ppo"] = {
                **meta,
                "base": replay(bars, actions, first, last, rules, risk),
                # Replaying the same action sequence is a sensitivity check, not
                # an interactive PPO validation under a different wallet state.
                "same_actions_stress": replay(bars, actions, first, last, rules, stress),
            }

    if staging is not None:
        with staging.archive() as temp_path:
            payload = json.dumps(
                [[row[0], [None if value != value else value for value in row[1]], row[2], row[3]]
                 for row in rows],
                allow_nan=False,
            )
            temp_path.write_text(payload, encoding="utf-8")
            _run()
    else:
        _run()

    atomic_write(directory / f"experimental-{algorithm}.json",
                 json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/models"))
    parser.add_argument("--algorithm", choices=("lstm", "ppo", "both"), default="both")
    parser.add_argument("--strict-finrl", action="store_true")
    parser.add_argument("--market", default="BTCEUR")
    args = parser.parse_args()
    market = args.market
    try:
        dataset = public_dataset()
        if market not in dataset:
            raise ValueError(f"{market} nicht im Standard-Binance-Datensatz.")
        bars, rules = dataset[market]
    except (OSError, ValueError):
        from model_data import multi_market_dataset
        dataset, _, _ = multi_market_dataset(scope="core")
        if market not in dataset:
            market = next(iter(dataset))
        bars, rules = dataset[market]
    report = run_experiments(
        bars, rules, args.output, market=market, algorithm=args.algorithm, strict_finrl=args.strict_finrl
    )
    print(json.dumps({
        "status": "complete",
        "market": report["market"],
        "train": report["train"],
        "test": report["test"],
        "models": {name: report[name]["engine"] for name in ("lstm", "ppo") if name in report},
    }), flush=True)


if __name__ == "__main__":
    main()
