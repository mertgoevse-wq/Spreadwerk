"""Research-only LSTM and FinRL/PPO comparisons on the same chronological holdout."""
import argparse
import contextlib
from dataclasses import asdict
from datetime import UTC, datetime
import json
from pathlib import Path
import sys

from model_data import public_dataset
from model_features import BUY, causal_examples, prediction
from model_portfolio import Portfolio, Risk, replay
from strategy_lab import atomic_write, fixed_trend, folds, iso


def lstm_fit(bars, rows, train, test, directory, tag):
    import numpy as np
    import torch
    from sklearn.preprocessing import StandardScaler
    from torch import nn

    torch.set_num_threads(2)
    torch.manual_seed(41)
    width = 12
    bounded = np.nan_to_num(np.asarray([row[1] for row in rows], dtype=np.float32))
    training_end = len(train)
    scaler = StandardScaler().fit(bounded[:training_end])
    values = np.clip(scaler.transform(bounded), -8, 8)

    def tensor(indices):
        return torch.tensor(np.asarray([values[index - width + 1:index + 1] for index in indices]),
                            dtype=torch.float32)

    class LSTM(nn.Module):
        def __init__(self):
            super().__init__()
            self.sequence = nn.LSTM(values.shape[1], 16, batch_first=True)
            self.head = nn.Linear(16, 3)

        def forward(self, data):
            outputs, _ = self.sequence(data)
            return self.head(outputs[:, -1, :])

    model = LSTM()
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.004)
    loss = nn.CrossEntropyLoss()
    train_range = list(range(width - 1, training_end))
    x = tensor(train_range)
    y = torch.tensor([rows[index][2] for index in train_range])
    model.train()
    for _ in range(5):
        for indices in torch.randperm(len(x)).split(32):
            step = loss(model(x[indices]), y[indices])
            optimizer.zero_grad()
            step.backward()
            optimizer.step()
    model.eval()
    first = next(i for i, row in enumerate(rows) if row[0] == test[0][0])
    with torch.inference_mode():
        probs = model(tensor(range(first, first + len(test)))).softmax(dim=1).tolist()
    decisions = {row[0] + 1: prediction(output)[0] for row, output in zip(test, probs)}
    artifact = f"{tag}.lstm.pt"
    torch.save({"weights": model.state_dict(), "mean": scaler.mean_.tolist(),
                "scale": scaler.scale_.tolist(), "window": width, "hidden": 16}, directory / artifact)
    return {"engine": "PyTorch LSTM + scikit-learn", "epochs": 5, "artifact": artifact}, decisions


def ppo_fit(bars, rules, train_rows, test_rows, directory, tag, *, strict_finrl=False):
    import gymnasium as gym
    import numpy as np
    import torch
    from sklearn.preprocessing import StandardScaler

    torch.set_num_threads(2)
    risk = Risk()

    def features(rows):
        return np.nan_to_num(np.asarray([row[1] for row in rows], dtype=np.float32))

    scale = StandardScaler().fit(features(train_rows))

    class MarketEnv(gym.Env):
        def __init__(self, rows):
            self.rows = rows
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
            self.portfolio.execute(int(action), bars[i + 1].open)
            self.portfolio.observe(bars[i + 1].close)
            after = float(self.portfolio.equity(bars[i + 1].close))
            self.index += 1
            return self.observation(), (after - before) / 25, self.index == len(self.rows), False, {}

    train = MarketEnv(train_rows)
    task = {"n_steps": 128, "batch_size": 32, "n_epochs": 4, "gamma": 0.99, "device": "cpu"}
    try:
        from finrl.agents.stablebaselines3.models import DRLAgent
    except ImportError:
        if strict_finrl:
            raise
        from stable_baselines3 import PPO

        model = PPO("MlpPolicy", train, seed=41, verbose=0, policy_kwargs={"net_arch": [32, 32]}, **task)
        model.learn(total_timesteps=4096)
        engine = "Stable-Baselines3 PPO"
    else:
        with contextlib.redirect_stdout(sys.stderr):
            agent = DRLAgent(train)
            model = agent.get_model("ppo", seed=41, verbose=0, policy_kwargs={"net_arch": [32, 32]},
                                    model_kwargs=task)
            model = agent.train_model(model, tb_log_name="spreadwerk_paper", total_timesteps=4096)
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
    return {"engine": engine, "training_steps": 4096, "artifact": artifact,
            "scaler_mean": scale.mean_.tolist(), "scaler_scale": scale.scale_.tolist()}, decisions


def run_experiments(bars, rules, directory, *, market="BTCEUR", algorithm="both",
                    strict_finrl=False, tag=None, staging=None, progress=None):
    """Fit LSTM and/or PPO models on the last chronological fold and save experimental report."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    rows = list(causal_examples(bars, 4, 40))
    left, right = list(folds(len(rows)))[-1]
    test = rows[left:right]
    train = [row for row in rows[:left] if row[3] < test[0][0]]
    if len(train) < 12:
        raise ValueError("Mindestens 12 Trainingsbeispiele für LSTM erforderlich.")
    first, last = test[0][0] + 1, test[-1][0] + 1
    tag = tag or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    risk = Risk()
    stress = Risk(fee_bps=20, slippage_bps=20)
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

    def _run():
        if algorithm in ("lstm", "both"):
            if progress is not None:
                progress("lstm")
            meta, actions = lstm_fit(bars, rows, train, test, directory, tag)
            report["lstm"] = {
                **meta,
                "base": replay(bars, actions, first, last, rules, risk),
                "stress": replay(bars, actions, first, last, rules, stress),
            }
        if algorithm in ("ppo", "both"):
            if progress is not None:
                progress("ppo")
            meta, actions = ppo_fit(bars, rules, train, test, directory, tag, strict_finrl=strict_finrl)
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
