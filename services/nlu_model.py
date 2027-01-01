"""Lightweight pure-Python NLU intent classifier (English + Manglish).

Uses sparse TF-IDF features (word unigrams, bigrams, and character 3/4-grams)
with Multinomial Logistic Regression weights stored in a compact gzip-compressed
JSON file (~200-500 KB). Zero third-party ML dependencies and <5 ms inference
on low-end/Pentium CPUs.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import re
from collections import Counter

from app import config

_STOCK_RE = re.compile(r"\bstk[-\s]?\d+\b", re.IGNORECASE)
_CODE_SUFFIX_RE = re.compile(
    r"\b([A-Za-z]{2,}\d+)(?:inte|ude|inu|il|nu|kku|ekku)?\b",
    re.IGNORECASE,
)
_ORD_NUM_RE = re.compile(r"\b\d+(?:st|nd|rd|th)\b", re.IGNORECASE)
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9_\s]")

_MODEL_CACHE: NLUModel | None = None
_CACHE_LOADED: bool = False


def preprocess_for_nlu(text: str) -> str:
    """Normalize text for NLU feature extraction.

    Replaces entity-like literals (student codes, stock numbers, numbers)
    with stable placeholders so the model generalizes across unseen IDs/titles.
    """
    if not text:
        return ""
    s = str(text).lower().strip()
    s = _STOCK_RE.sub(" __stock__ ", s)

    def _code_sub(match: re.Match) -> str:
        base = match.group(1)
        full = match.group(0)
        suffix = full[len(base):]
        if suffix:
            return f" __code__ {suffix} "
        return " __code__ "

    s = _CODE_SUFFIX_RE.sub(_code_sub, s)
    s = _ORD_NUM_RE.sub(" __num__ ", s)
    s = _NUM_RE.sub(" __num__ ", s)
    s = _NON_ALNUM_RE.sub(" ", s)
    return " ".join(s.split())


def extract_features(text: str) -> dict[str, float]:
    """Extract word unigrams, bigrams, and boundary character 3/4-grams."""
    cleaned = preprocess_for_nlu(text)
    if not cleaned:
        return {}
    tokens = cleaned.split()
    counts: Counter[str] = Counter()

    for tok in tokens:
        counts[f"w:{tok}"] += 1
        if not tok.startswith("__"):
            padded = f"<{tok}>"
            n_len = len(padded)
            for size in (3, 4):
                prefix = f"c{size}:"
                if n_len >= size:
                    for i in range(n_len - size + 1):
                        counts[prefix + padded[i:i + size]] += 1

    for i in range(len(tokens) - 1):
        counts[f"b:{tokens[i]}_{tokens[i + 1]}"] += 1

    return {k: float(v) for k, v in counts.items()}


class NLUModel:
    """Sparse Multinomial Logistic Regression intent classifier."""

    def __init__(
        self,
        labels: list[str],
        idf: dict[str, float],
        weights: dict[str, list[float]],
        bias: list[float],
    ):
        self.labels = labels
        self.idf = idf
        self.weights = weights
        self.bias = bias
        self._num_classes = len(labels)

    @classmethod
    def load(cls, path: str) -> NLUModel:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
        return cls(
            labels=list(data["labels"]),
            idf=dict(data["idf"]),
            weights=dict(data["weights"]),
            bias=list(data["bias"]),
        )

    def predict(self, text: str) -> tuple[str, float, dict[str, float]]:
        """Predict intent and probability distribution for ``text``."""
        feats = extract_features(text)
        if not feats or self._num_classes == 0:
            return "unknown", 0.0, {}

        # Compute L2-normalized TF-IDF sparse vector on known features.
        tfidf: dict[str, float] = {}
        sq_sum = 0.0
        for key, tf in feats.items():
            idf_val = self.idf.get(key)
            if idf_val is None:
                continue
            val = (1.0 + math.log(tf)) * idf_val
            tfidf[key] = val
            sq_sum += val * val

        if sq_sum <= 0.0:
            return "unknown", 0.0, {}

        inv_norm = 1.0 / math.sqrt(sq_sum)
        scores = list(self.bias)
        n_cls = self._num_classes
        weights = self.weights
        for key, val in tfidf.items():
            w_vec = weights.get(key)
            if w_vec is None:
                continue
            scaled = val * inv_norm
            for i in range(n_cls):
                scores[i] += w_vec[i] * scaled

        max_s = max(scores)
        exps = [math.exp(s - max_s) for s in scores]
        total = sum(exps)
        probs = [e / total for e in exps]

        best_idx = 0
        best_p = probs[0]
        for i in range(1, n_cls):
            if probs[i] > best_p:
                best_p = probs[i]
                best_idx = i

        prob_map = {self.labels[i]: probs[i] for i in range(n_cls)}
        return self.labels[best_idx], best_p, prob_map


def get_model() -> NLUModel | None:
    """Lazily load and cache the bundled assistant NLU model."""
    global _MODEL_CACHE, _CACHE_LOADED
    if _CACHE_LOADED:
        return _MODEL_CACHE
    _CACHE_LOADED = True
    path = config.ASSISTANT_MODEL_PATH
    if not path or not os.path.exists(path):
        _MODEL_CACHE = None
        return None
    try:
        _MODEL_CACHE = NLUModel.load(path)
    except Exception:
        _MODEL_CACHE = None
    return _MODEL_CACHE


def reset_cache() -> None:
    """Reset the cached model (used by tests or after retraining)."""
    global _MODEL_CACHE, _CACHE_LOADED
    _MODEL_CACHE = None
    _CACHE_LOADED = False


def predict_intent(text: str) -> tuple[str, float, dict[str, float]]:
    """Predict ``(intent, confidence, prob_map)`` using the bundled NLU model."""
    model = get_model()
    if model is None:
        return "unknown", 0.0, {}
    return model.predict(text)
