"""Fit the steering head using labeled trace frames. NumPy only, CPU."""

from dataclasses import asdict

import cv2
import numpy as np

from visual_processing.games.genshin_tree import TreeAxis, check_image, strip_features


def augmented_strips(frame, rng, copies):
    """Vary exposure, vertical scale, victory ribbons and foreground glow.

    Never move labels horizontally and never synthesize a positive from a
    negative. Augment both classes, so a banner cannot imply a tree.
    """
    check_image(frame)
    im = cv2.resize(frame[:744], (160, 62), interpolation=cv2.INTER_AREA)[:, :, :3]
    yield im
    for i in range(copies):
        factor = rng.uniform(0.84, 1.19)
        matrix = np.float32([[1, 0, 0], [0, factor, rng.uniform(-5, 6)]])
        aug = cv2.warpAffine(im, matrix, (160, 62), borderMode=cv2.BORDER_REPLICATE)
        aug = aug * rng.uniform(0.86, 1.12) + rng.uniform(-9, 10, size=3)
        if i % 2 == 0:
            y = int(rng.integers(13, 29))
            height = int(rng.integers(3, 7))
            mix = rng.uniform(0.48, 0.95)
            band = aug[y : y + height]
            band[:] = (1 - mix) * band + mix * np.array([75, 181, 248])
        if i % 3:
            y, x = np.ogrid[:62, :160]
            spot = (x - rng.uniform(60, 100)) ** 2 + (y - rng.uniform(25, 61)) ** 2
            glow = np.exp(-spot / rng.uniform(40, 340))
            aug += glow[:, :, None] * rng.uniform([15, 40, 65], [145, 191, 220])
        yield np.clip(aug, 0, 255).astype(np.uint8)


def fit(samples, validation, target, seed=126, epochs=22, *, copies=0):
    """Train on mirrored column descriptors. Choose threshold on different runs."""
    rng = np.random.default_rng(seed)
    features, labels = [], []
    pixels = np.arange(160) * 2 + 1
    for frame, x in samples:
        response = np.exp(-0.5 * ((pixels - x) / 9) ** 2) if x > 0 else np.zeros(160)
        for strip in augmented_strips(frame, rng, copies):
            features.extend((strip_features(strip), strip_features(strip[:, ::-1])))
            labels.extend((response, response[::-1]))
    X = np.concatenate(features)
    y = np.concatenate(labels).astype(np.float32)[:, None]
    mean, scale = X.mean(0), np.maximum(0.03, X.std(0))
    X = (X - mean) / scale
    units = 24
    params = [
        rng.normal(0, 0.04, (X.shape[1], units)).astype(np.float32),
        np.zeros(units, np.float32),
        rng.normal(0, 0.15, (units, 1)).astype(np.float32),
        np.array([-2.0], np.float32),
    ]
    w, b, v, c = params
    first = [np.zeros_like(p) for p in params]
    second = [np.zeros_like(p) for p in params]
    step = 0
    for _ in range(epochs):
        order = rng.permutation(len(X))
        for start in range(0, len(order), 512):
            ids = order[start : start + 512]
            batch, label = X[ids], y[ids]
            h = np.tanh(batch @ w + b)
            score = 1 / (1 + np.exp(-np.clip(h @ v + c, -40, 40)))
            delta = (score - label) * (1 + 8 * label) / len(ids)
            grad = (delta @ v.T) * (1 - h * h)
            step += 1
            changes = [batch.T @ grad, grad.sum(0), h.T @ delta, delta.sum(0)]
            for p, m, s, g in zip(params, first, second, changes):
                m *= 0.9
                m += 0.1 * g
                s *= 0.999
                s += 0.001 * g * g
                p -= 0.002 * (m / (1 - 0.9**step)) / (np.sqrt(s / (1 - 0.999**step)) + 1e-7)

    model = TreeAxis(mean, scale, *params, 0.5)
    peaks = [(x, *model.peak(frame)) for frame, x in validation]
    if not peaks or {x > 0 for x, _, _ in peaks} != {False, True}:
        raise ValueError("validation needs tree and empty views")

    def quality(t):
        hit = sum(x > 0 and score >= t and abs(dx - 3 * x) <= 60 for x, dx, score in peaks)
        false = sum(x == 0 and score >= t for x, _, score in peaks)
        # A false direction is more costly than another scan.
        return hit - 3 * false, -false, t

    model.threshold = max((i / 100 for i in range(15, 96, 5)), key=quality)
    np.savez_compressed(target, **asdict(model))
    return quality(model.threshold)
