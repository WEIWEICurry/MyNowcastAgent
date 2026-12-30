import base64
import zlib

import numpy as np


def summarize_frame(field, mask, threshold):
    valid = mask & np.isfinite(field)
    strong = valid & (field > 0) & (field >= threshold) if threshold is not None else None
    values = field[valid]
    region = None
    if strong is not None and strong.any():
        h, w = field.shape
        regions = (
            ("网格左上", strong[: h // 2, : w // 2]),
            ("网格右上", strong[: h // 2, w // 2 :]),
            ("网格左下", strong[h // 2 :, : w // 2]),
            ("网格右下", strong[h // 2 :, w // 2 :]),
        )
        region = max(regions, key=lambda item: np.count_nonzero(item[1]))[0]
    return {
        "valid_pixels": int(values.size),
        "peak": float(values.max()) if values.size else None,
        "coverage": float(strong.sum() / values.size) if values.size and strong is not None else None,
        "region": region,
    }


def packed(bits):
    return base64.b64encode(zlib.compress(np.packbits(bits).tobytes())).decode("ascii")


def grid_frame(field, mask, threshold):
    valid = mask & np.isfinite(field)
    hits = valid & (field > 0) & (field >= threshold) if threshold is not None else np.zeros_like(valid)
    zones = {}
    # Pool each zone independently so the preview boundaries align with the statistics.
    preview = np.zeros((36, 36), dtype=np.uint8)
    for i, rows in enumerate(np.array_split(np.arange(field.shape[0]), 3)):
        for j, cols in enumerate(np.array_split(np.arange(field.shape[1]), 3)):
            index = np.ix_(rows, cols)
            ok, high = valid[index], hits[index]
            zones["ABC"[i] + str(j + 1)] = {
                "size": int(ok.size), "valid": packed(ok), "hits": packed(high),
            }
            values = np.where(ok, field[index], -np.inf)
            for axis in (0, 1):
                offsets = np.floor(np.arange(12) * values.shape[axis] / 12).astype(int)
                values = np.maximum.reduceat(values, offsets, axis=axis)
            scale = 80 if field.shape == (256, 256) else 1
            tile = np.where(np.isfinite(values), 1 + np.clip(values / scale, 0, 1) * 254, 0)
            preview[i*12:i*12+12, j*12:j*12+12] = tile
    return {"zones": zones, "preview": base64.b64encode(preview.tobytes()).decode("ascii")}


def build_evidence(prediction, observed, mask, cutoff, threshold):
    observation = summarize_frame(observed, mask, threshold)
    frames = [
        {
            "lead": lead,
            "target_frame": cutoff + lead,
            **summarize_frame(field, mask, threshold),
        }
        for lead, field in enumerate(prediction, start=1)
    ]
    return {
        "observation": observation, "frames": frames, "threshold": threshold,
        "grid": [grid_frame(field, mask, threshold) for field in (observed, *prediction)],
    }
