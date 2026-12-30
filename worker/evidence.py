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


def grid_frame(field, mask, threshold, dbz=False):
    valid = mask & np.isfinite(field)
    hits = valid & (field > 0) & (field >= threshold) if threshold is not None else np.zeros_like(valid)
    zones = {}
    # Keep native resolution. Zero marks missing data, 1..255 encode clipped intensity.
    scale = 80 if dbz or field.shape == (256, 256) else 1
    preview = np.where(valid, 1 + np.clip(field / scale, 0, 1) * 254, 0).astype(np.uint8)
    for i, rows in enumerate(np.array_split(np.arange(field.shape[0]), 3)):
        for j, cols in enumerate(np.array_split(np.arange(field.shape[1]), 3)):
            index = np.ix_(rows, cols)
            ok, high = valid[index], hits[index]
            zones["ABC"[i] + str(j + 1)] = {
                "peak": float(field[index][ok].max()) if ok.any() else None,
                "size": int(ok.size), "valid": packed(ok), "hits": packed(high),
            }
    image = base64.b64encode(zlib.compress(preview.tobytes())).decode("ascii")
    return {"zones": zones, "preview": f"z:{field.shape[0]}:{image}"}


def build_evidence(prediction, observed, mask, cutoff, threshold, dbz=False):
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
        "grid": [grid_frame(field, mask, threshold, dbz) for field in (observed, *prediction)],
    }
