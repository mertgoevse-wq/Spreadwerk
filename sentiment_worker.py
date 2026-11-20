"""Run FinBERT on the CPU in a separate process. Outputs contain scores, never text."""
import argparse
from collections import Counter
from datetime import UTC, datetime
import json
from math import isfinite
from pathlib import Path
import sys
import time

from model_features import Sentiment
from news_labels import HORIZON_SECONDS, SETTLEMENT_GRACE_SECONDS


MODEL = "ProsusAI/finbert"
REVISION = "0bc2ac1"
MAX_TEXT = 2048
VALID_FINBERT_LABELS = frozenset({"positive", "neutral", "negative"})


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Zeitstempel als ISO-8601-String erforderlich.")
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("Zeitstempel ohne Zeitzone.")
    return instant.timestamp()


def read_scores(path):
    points = []
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            item = json.loads(line)
            score, confidence = float(item["score"]), float(item["confidence"])
            if not (-1 <= score <= 1 and 0 <= confidence <= 1):
                raise ValueError("Ungültiger Sentimentwert.")
            published = timestamp(item["published_at"])
            available = timestamp(item["available_at"])
            points.append(Sentiment(max(published, available), score, confidence))
    return points


def parse_text(item):
    text = item.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise ValueError("Nachricht fehlt oder überschreitet 2048 Zeichen.")
    return text.strip()


def _corpus_windows(items):
    if isinstance(items, (str, bytes)) or not hasattr(items, "__iter__"):
        raise ValueError("Korpus muss eine Liste von JSON-Objekten sein.")
    parsed = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Jeder Korpus-Eintrag muss ein JSON-Objekt sein.")
        label = item.get("label")
        if not isinstance(label, str) or label.strip().lower() not in VALID_FINBERT_LABELS:
            raise ValueError("Label muss positive, neutral oder negative sein.")
        published = timestamp(item.get("published_at"))
        available = timestamp(item.get("available_at"))
        usable = max(published, available)
        normalized = {key: item[key] for key in ("published_at", "available_at")}
        normalized.update(text=parse_text(item), label=label.strip().lower())
        if "labeled_at" in item:
            mature = timestamp(item["labeled_at"])
        elif item.get("label_source") == "price_reaction":
            # Older reaction rows lack an observation timestamp. Apply the
            # full horizon and settlement allowance before using the label.
            mature = usable + HORIZON_SECONDS + SETTLEMENT_GRACE_SECONDS
        else:
            mature = usable
        if mature < usable:
            raise ValueError("Labelzeit liegt vor der verfügbaren Schlagzeile.")
        if mature != usable or "labeled_at" in item:
            normalized["labeled_at"] = datetime.fromtimestamp(mature, UTC).isoformat()
        parsed.append((available, usable, mature, normalized))
    seen = set()
    points = []
    for _, usable, mature, item in sorted(parsed, key=lambda row: row[0]):
        signature = " ".join(item["text"].casefold().split())
        if signature not in seen:
            seen.add(signature)
            points.append((usable, mature, item))
    points.sort(key=lambda row: row[0])
    if len(points) < 30:
        raise ValueError("Mindestens 30 eigene, unterschiedlich formulierte, zeitgestempelte Labels erforderlich.")
    start = points[len(points) * 4 // 5][0]
    train = [row for row in points if row[0] < start and row[1] < start]
    test = [row for row in points if row[0] >= start]
    if len(train) < 20 or len(test) < 6 or len({row[2]["label"] for row in train}) < 2:
        raise ValueError("Trainings- und Prüfgruppe brauchen getrennte Zeiten und mehrere Trainingsklassen.")
    return points, train, test


def validate_finbert_corpus(items):
    """Normalize a corpus with the same causal split used by the CPU worker."""
    points, train, test = _corpus_windows(items)
    return [row[2] for row in points], {"total": len(points), "train": len(train), "test": len(test)}


def load(path=None, *, frozen=True, local_only=False):
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    torch.set_num_threads(2)
    settings = {"trust_remote_code": False, "local_files_only": local_only}
    if path is None:
        settings |= {"revision": REVISION, "token": False}
    source = str(path or MODEL)
    tokenizer = AutoTokenizer.from_pretrained(source, **settings)
    model = AutoModelForSequenceClassification.from_pretrained(source, use_safetensors=True, **settings)
    if frozen:
        model.eval()
    return torch, tokenizer, model


def scores(engine, items):
    torch, tokenizer, model = engine
    texts = [parse_text(item) for item in items]
    encoded = tokenizer(texts, padding=True, truncation=True, max_length=128, return_tensors="pt")
    with torch.inference_mode():
        values = model(**encoded).logits.softmax(-1).tolist()
    now = datetime.now(UTC).isoformat()
    labels = {int(idx): name.lower() for idx, name in model.config.id2label.items()}
    result = []
    for item, row in zip(items, values):
        probability = {labels[idx]: value for idx, value in enumerate(row)}
        value = probability["positive"] - probability["negative"]
        confidence = max(row)
        if not isfinite(value) or not isfinite(confidence):
            raise ValueError("FinBERT-Ergebnis ist ungültig.")
        published = item.get("published_at", now)
        prior = item.get("available_at", now)
        available = max(timestamp(published), timestamp(prior))
        # Historical availability must come from the news capture, not today's batch date.
        result.append({
            "published_at": published, "available_at": datetime.fromtimestamp(available, UTC).isoformat(),
            "score": round(value, 6), "confidence": round(confidence, 6),
            "label": max(probability, key=probability.__getitem__),
        })
    return result


def read_jsonl(path):
    with path.open(encoding="utf-8-sig") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def batch_score(engine, items):
    for index in range(0, len(items), 8):
        yield from scores(engine, items[index:index + 8])


def fine_tune(source, output, incumbent=None):
    _, training, testing = _corpus_windows(read_jsonl(source))
    torch, tokenizer, model = load(frozen=False)
    label_ids = {name.lower(): int(idx) for idx, name in model.config.id2label.items()}
    train = [(available, item["text"], label_ids[item["label"]]) for available, _, item in training]
    test = [(available, item["text"], label_ids[item["label"]]) for available, _, item in testing]
    start = test[0][0]
    held_out = [{"text": row[1]} for row in test]
    model.eval()
    baseline = list(batch_score((torch, tokenizer, model), held_out))
    base_correct = sum(label_ids[item["label"]] == row[2] for item, row in zip(baseline, test))
    common_class = Counter(row[2] for row in train).most_common(1)[0][0]
    majority_correct = sum(row[2] == common_class for row in test)
    incumbent_correct = None
    prior_test_end = None
    if incumbent is not None:
        existing = json.loads((incumbent / "validation.json").read_text(encoding="utf-8"))
        if existing.get("test_labels_through"):
            prior_test_end = timestamp(existing["test_labels_through"])
        elif existing.get("test_through"):
            prior_test_end = timestamp(existing["test_through"]) + HORIZON_SECONDS + SETTLEMENT_GRACE_SECONDS
        engine = load(incumbent, local_only=True)
        incumbent_predictions = list(batch_score(engine, held_out))
        incumbent_correct = sum(label_ids[item["label"]] == row[2]
                                for item, row in zip(incumbent_predictions, test))
        del engine
    torch.manual_seed(41)
    for parameter in model.bert.parameters():
        parameter.requires_grad = False
    model.bert.encoder.layer[-1].requires_grad_(True)
    optimizer = torch.optim.AdamW((p for p in model.parameters() if p.requires_grad), lr=1e-5)
    model.train()
    for index in range(0, len(train), 4):
        batch = train[index:index + 4]
        inputs = tokenizer([row[1] for row in batch], padding=True, truncation=True, max_length=128,
                           return_tensors="pt")
        loss = model(**inputs, labels=torch.tensor([row[2] for row in batch])).loss
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
    model.eval()
    pred = list(batch_score((torch, tokenizer, model), held_out))
    correct = sum(label_ids[item["label"]] == row[2] for item, row in zip(pred, test))
    output.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(output)
    tokenizer.save_pretrained(output)
    manifest = {"train": len(train), "test": len(test), "test_from": datetime.fromtimestamp(start, UTC).isoformat(),
                "test_through": datetime.fromtimestamp(test[-1][0], UTC).isoformat(),
                "test_labels_through": datetime.fromtimestamp(max(row[1] for row in testing), UTC).isoformat(),
                "time_split_accuracy": correct / len(test), "base": MODEL, "revision": REVISION,
                "base_accuracy": base_correct / len(test), "majority_accuracy": majority_correct / len(test),
                "incumbent_accuracy": incumbent_correct / len(test) if incumbent_correct is not None else None,
                "beats_baselines": len(test) >= 12 and len({row[2] for row in test}) > 1
                and (prior_test_end is None or start > prior_test_end)
                and correct > max(base_correct, majority_correct, incumbent_correct or 0)}
    (output / "validation.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description="Spreadwerk FinBERT CPU-Forschung")
    parser.add_argument("--input", type=Path, help="Eigene Nachrichten-JSONL")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--model", type=Path, help="Lokal feinjustiertes Modell")
    parser.add_argument("--fine-tune", action="store_true")
    parser.add_argument("--live-batch", action="store_true", help="Lokaler FinBERT-Abruf einer begrenzten Nachrichtenliste")
    args = parser.parse_args()
    if args.live_batch:
        from news_feed import MAX_BATCH

        if args.input or args.output or args.fine_tune:
            parser.error("--live-batch erwartet ausschließlich JSON über stdin")
        line = sys.stdin.readline(65_537)
        if len(line) > 65_536:
            parser.error("Live-Nachrichten-Charge zu groß")
        items = json.loads(line)
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH or not all(isinstance(item, dict) for item in items):
            parser.error("Ungültige Live-Nachrichten-Charge")
        try:
            engine = load(args.model, local_only=True)
        except (ImportError, OSError):
            print(json.dumps({"status": "model_unavailable"}), flush=True)
            return
        print(json.dumps({"status": "complete", "model": str(args.model or MODEL),
                          "scores": list(batch_score(engine, items))}, allow_nan=False), flush=True)
        return
    if args.fine_tune:
        if not args.input or not args.output:
            parser.error("--fine-tune benötigt --input und --output")
        print(json.dumps(fine_tune(args.input, args.output, incumbent=args.model)))
        return
    began = time.perf_counter()
    engine = load(args.model)
    if args.input:
        if not args.output:
            parser.error("--input benötigt --output")
        items = read_jsonl(args.input)
        if any("published_at" not in item or "available_at" not in item for item in items):
            raise ValueError("Historische Nachrichten benötigen Veröffentlichungs- und Erfassungszeit.")
        with args.output.open("x", encoding="utf-8") as stream:
            for item in batch_score(engine, items):
                stream.write(json.dumps(item, allow_nan=False) + "\n")
        return
    item = json.loads(sys.stdin.readline())
    if not isinstance(item, dict):
        raise ValueError("Nachricht erwartet.")
    print(json.dumps({**scores(engine, [item])[0], "elapsed_ms": round((time.perf_counter() - began) * 1000)},
                     allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
