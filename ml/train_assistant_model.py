"""Train the lightweight English + Manglish NLU intent classifier.

Pure Python stdlib — no scikit-learn, numpy, or PyTorch required.
Run from the repo root:

    python ml/train_assistant_model.py
"""

from __future__ import annotations

import gzip
import json
import math
import os
import random
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from ml.training_data import build_dataset
from services.nlu_model import extract_features

OUTPUT_PATH = os.path.join(ROOT, "assets", "assistant_model.json.gz")
MIN_DF = 2
MAX_FEATURES = 3500
EPOCHS = 55
LR = 0.09
L2_REG = 4e-4
PRUNE_THRESHOLD = 0.02
SEED = 42


def _stratified_split(
    dataset: list[tuple[str, str]],
    val_ratio: float = 0.15,
    seed: int = SEED,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    rng = random.Random(seed)
    by_label: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for item in dataset:
        by_label[item[1]].append(item)

    train: list[tuple[str, str]] = []
    val: list[tuple[str, str]] = []
    for label in sorted(by_label):
        group = list(by_label[label])
        rng.shuffle(group)
        n_val = max(1, int(round(len(group) * val_ratio)))
        if len(group) <= 2:
            train.extend(group)
        else:
            val.extend(group[:n_val])
            train.extend(group[n_val:])
    return train, val


def _build_idf(
    docs: list[dict[str, float]],
    min_df: int = MIN_DF,
    max_features: int = MAX_FEATURES,
) -> dict[str, float]:
    df: Counter[str] = Counter()
    for feats in docs:
        for key in feats:
            df[key] += 1

    # Prefer word unigrams/bigrams and frequent char n-grams when capping.
    items = [(k, c) for k, c in df.items() if c >= min_df]
    items.sort(key=lambda pair: (-(1 if pair[0].startswith(("w:", "b:")) else 0), -pair[1], pair[0]))
    if len(items) > max_features:
        items = items[:max_features]

    n_docs = len(docs)
    return {
        k: round(math.log((1.0 + n_docs) / (1.0 + c)) + 1.0, 4)
        for k, c in items
    }


def _vectorize(feats: dict[str, float], idf: dict[str, float]) -> dict[str, float]:
    vec: dict[str, float] = {}
    sq_sum = 0.0
    for k, tf in feats.items():
        idf_val = idf.get(k)
        if idf_val is None:
            continue
        val = (1.0 + math.log(tf)) * idf_val
        vec[k] = val
        sq_sum += val * val
    if sq_sum <= 0.0:
        return {}
    inv = 1.0 / math.sqrt(sq_sum)
    return {k: v * inv for k, v in vec.items()}


def _train_softmax(
    samples: list[tuple[dict[str, float], int]],
    num_classes: int,
    epochs: int = EPOCHS,
    lr: float = LR,
    l2: float = L2_REG,
    seed: int = SEED,
) -> tuple[dict[str, list[float]], list[float]]:
    rng = random.Random(seed)
    weights: dict[str, list[float]] = {}
    for vec, _ in samples:
        for k in vec:
            if k not in weights:
                weights[k] = [0.0] * num_classes
    bias = [0.0] * num_classes

    # Adam optimizer state for fast convergence on sparse text features.
    beta1, beta2, eps = 0.9, 0.999, 1e-8
    m_b = [0.0] * num_classes
    v_b = [0.0] * num_classes
    m_w: dict[str, list[float]] = {k: [0.0] * num_classes for k in weights}
    v_w: dict[str, list[float]] = {k: [0.0] * num_classes for k in weights}

    indices = list(range(len(samples)))
    step = 0

    for epoch in range(epochs):
        rng.shuffle(indices)
        # Gentle LR decay in second half of training.
        cur_lr = lr if epoch < epochs // 2 else lr * (1.0 - 0.65 * (epoch - epochs // 2) / max(1, epochs // 2))
        for idx in indices:
            vec, target = samples[idx]
            if not vec:
                continue
            step += 1

            scores = list(bias)
            for k, val in vec.items():
                w_row = weights[k]
                for c in range(num_classes):
                    scores[c] += w_row[c] * val

            max_s = max(scores)
            exps = [math.exp(s - max_s) for s in scores]
            total = sum(exps)
            probs = [e / total for e in exps]

            bc1 = 1.0 - beta1 ** step
            bc2 = 1.0 - beta2 ** step

            # Update bias
            for c in range(num_classes):
                g = probs[c] - (1.0 if c == target else 0.0)
                m_b[c] = beta1 * m_b[c] + (1.0 - beta1) * g
                v_b[c] = beta2 * v_b[c] + (1.0 - beta2) * (g * g)
                bias[c] -= cur_lr * (m_b[c] / bc1) / (math.sqrt(v_b[c] / bc2) + eps)

            # Update only active sparse weights
            for k, val in vec.items():
                w_row = weights[k]
                mw_row = m_w[k]
                vw_row = v_w[k]
                for c in range(num_classes):
                    g = (probs[c] - (1.0 if c == target else 0.0)) * val + l2 * w_row[c]
                    mw_row[c] = beta1 * mw_row[c] + (1.0 - beta1) * g
                    vw_row[c] = beta2 * vw_row[c] + (1.0 - beta2) * (g * g)
                    w_row[c] -= cur_lr * (mw_row[c] / bc1) / (math.sqrt(vw_row[c] / bc2) + eps)

    return weights, bias


def _evaluate(
    data: list[tuple[str, str]],
    labels: list[str],
    idf: dict[str, float],
    weights: dict[str, list[float]],
    bias: list[float],
) -> tuple[float, list[tuple[str, str, str, float]]]:
    correct = 0
    errors: list[tuple[str, str, str, float]] = []
    n_cls = len(labels)

    for text, true_label in data:
        vec = _vectorize(extract_features(text), idf)
        scores = list(bias)
        for k, val in vec.items():
            w_row = weights.get(k)
            if w_row is None:
                continue
            for c in range(n_cls):
                scores[c] += w_row[c] * val
        max_s = max(scores)
        exps = [math.exp(s - max_s) for s in scores]
        total = sum(exps)
        probs = [e / total for e in exps]
        pred_idx = max(range(n_cls), key=lambda c: probs[c])
        pred_label = labels[pred_idx]
        if pred_label == true_label:
            correct += 1
        else:
            errors.append((text, true_label, pred_label, probs[pred_idx]))

    return (correct / max(1, len(data))), errors


def _prune_and_round(
    idf: dict[str, float],
    weights: dict[str, list[float]],
    bias: list[float],
) -> tuple[dict[str, float], dict[str, list[float]], list[float]]:
    clean_idf: dict[str, float] = {}
    clean_weights: dict[str, list[float]] = {}
    for k, w_row in weights.items():
        if max(abs(w) for w in w_row) < PRUNE_THRESHOLD:
            continue
        clean_weights[k] = [round(w, 3) for w in w_row]
        clean_idf[k] = round(idf[k], 3)
    clean_bias = [round(b, 3) for b in bias]
    return clean_idf, clean_weights, clean_bias


def main() -> None:
    dataset = build_dataset()
    labels = sorted({label for _, label in dataset})
    label_to_idx = {label: i for i, label in enumerate(labels)}

    print(f"Dataset: {len(dataset)} examples across {len(labels)} intents")
    train_data, val_data = _stratified_split(dataset, val_ratio=0.15, seed=SEED)

    train_feats = [extract_features(text) for text, _ in train_data]
    val_idf = _build_idf(train_feats, min_df=MIN_DF, max_features=MAX_FEATURES)
    train_samples = [(_vectorize(f, val_idf), label_to_idx[lbl]) for f, (_, lbl) in zip(train_feats, train_data)]

    val_weights, val_bias = _train_softmax(train_samples, len(labels))
    train_acc, _ = _evaluate(train_data, labels, val_idf, val_weights, val_bias)
    val_acc, val_errors = _evaluate(val_data, labels, val_idf, val_weights, val_bias)

    print(f"Validation split — Train acc: {train_acc * 100:.1f}% | Val acc: {val_acc * 100:.1f}% ({len(val_data)} samples)")
    if val_errors:
        print(f"Misclassified ({len(val_errors)}):")
        for text, truth, pred, prob in val_errors[:15]:
            print(f"  - '{text}' | true={truth} pred={pred} ({prob:.2f})")

    # Retrain on 100% of dataset for final bundled model.
    all_feats = [extract_features(text) for text, _ in dataset]
    full_idf = _build_idf(all_feats, min_df=MIN_DF, max_features=MAX_FEATURES)
    full_samples = [(_vectorize(f, full_idf), label_to_idx[lbl]) for f, (_, lbl) in zip(all_feats, dataset)]
    full_weights, full_bias = _train_softmax(full_samples, len(labels))

    clean_idf, clean_weights, clean_bias = _prune_and_round(full_idf, full_weights, full_bias)
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    payload = {
        "version": 1,
        "labels": labels,
        "idf": clean_idf,
        "weights": clean_weights,
        "bias": clean_bias,
    }
    with gzip.open(OUTPUT_PATH, "wt", encoding="utf-8", compresslevel=9) as handle:
        json.dump(payload, handle, separators=(",", ":"))

    size_kb = os.path.getsize(OUTPUT_PATH) / 1024.0
    print(f"Saved model: {OUTPUT_PATH}")
    print(f"Features: {len(clean_weights)} | Size: {size_kb:.1f} KB")


if __name__ == "__main__":
    main()
