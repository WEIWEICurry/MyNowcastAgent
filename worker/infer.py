"""Run one registered model inside its original Python environment."""

import argparse
import json
import math
import os
from pathlib import Path
import sys
from time import monotonic
from types import SimpleNamespace

from config import model_paths
from registry import validate_window


def progress(step):
    print(f"{monotonic():.2f} {step}", flush=True)


def forecast_knmi(case, model, cutoff, torch, np, paths):
    sys.path.insert(0, str(paths["code"]))
    from knmi_test_common import build_model, center_crop_101
    from PIL import Image
    from torchvision.transforms import CenterCrop

    history = model["history"]
    transform = CenterCrop((128, 128))

    def read(frame_number):
        with Image.open(paths["data"] / case["source"] / f"img_{frame_number}.png") as image:
            return np.asarray(image.convert("L"), dtype=np.float32) / np.float32(255)

    raw = np.stack([read(i) for i in range(cutoff - history + 1, cutoff + 1)])
    if raw.shape != (history, 101, 101):
        raise ValueError("KNMI 输入网格与权重不兼容")
    initial = raw if cutoff == history else np.stack([read(i) for i in range(1, history + 1)])
    positive = initial[initial > 0]
    threshold = float(np.percentile(positive, 95)) if positive.size else None
    input_tensor = transform(torch.from_numpy(raw))[:, None][None].to("cuda")
    torch.manual_seed(0)
    args = SimpleNamespace(
        img_channel=1, img_size=128, frames_in=history, frames_out=model["horizon"],
        use_diff=True, checkpoint=str(paths["weights"]),
    )
    progress("loading DiffCast weights")
    predictor = build_model(args, torch.device("cuda"))
    progress("forecasting DiffCast")
    with torch.no_grad():
        predicted, _ = predictor.predict(frames_in=input_tensor, compute_loss=False, T_out=model["horizon"])
        predicted = center_crop_101(predicted.clamp(0, 1))[0, :, 0].cpu().numpy()
    return predicted, raw[-1], np.ones((101, 101), dtype=bool), threshold


def forecast_work2(case, model, cutoff, threshold_dbz, torch, np, paths):
    sys.path.insert(0, str(paths["code"]))
    from evaluation.evaluate_simvp import configure_fp32
    from training.dataset import NJUCPOLTaskDataset
    from training.train_simvp import model_from_config
    from training import train_simvp

    configure_fp32()
    dataset = NJUCPOLTaskDataset(paths["data"], "test", model["channels"], ["dBZ"])
    try:
        end = case["start"] + cutoff
        start = end - model["history"]
        event_id = dataset.event_names.index(case["source"])
        is_test_window = np.any((dataset.event_indices == event_id) & (dataset.start_indices == start))
        if not is_test_window or dataset.input_len != model["history"]:
            raise ValueError("Work2 滑窗与冻结测试集不匹配")
        group = dataset._ensure_open()["events"][case["source"]]
        raw = group["frames"][start:end, dataset.input_indices]
        mask = group["finite_mask"][start:end, dataset.input_indices].astype(bool)
        if raw.shape != (model["history"], 3, 256, 256) or not mask.any(axis=(2, 3)).all():
            raise ValueError("Work2 观测不完整，至少一帧缺少必需变量")
        inputs = (raw - dataset.input_mean) / dataset.input_std
        inputs = np.where(mask, inputs, 0).astype(np.float32)
        progress("loading Work2 weights")
        checkpoint = torch.load(paths["weights"], map_location="cpu", weights_only=False)
        config = checkpoint["config"]
        if (
            checkpoint["checkpoint_role"] != "best" or checkpoint["epoch"] + 1 != 25
            or config["task"] != {"input_channels": model["channels"], "target_channels": ["dBZ"]}
        ):
            raise ValueError("Work2 权重或通道与冻结清单不匹配")
        predictor = model_from_config(config).cuda().float().eval()
        predictor.load_state_dict(checkpoint["model"], strict=True)
        batch = torch.from_numpy(inputs[None]).cuda()
        forecast = getattr(train_simvp, "forecast", None)
        progress("forecasting Work2")
        with torch.inference_mode(), torch.autocast("cuda", enabled=False):
            output = predictor(batch) if forecast is None else forecast(predictor, batch, torch.from_numpy(mask[None]))
            predicted = dataset.inverse_transform_targets(output)[0, :, 0].cpu().numpy()
        return predicted, raw[-1, 0], mask[-1, 0], threshold_dbz
    finally:
        dataset.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model")
    parser.add_argument("case")
    parser.add_argument("cutoff", type=int)
    parser.add_argument("threshold", type=float)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    case, model = validate_window(args.model, args.case, args.cutoff)
    paths = model_paths(args.model)
    if not math.isfinite(args.threshold):
        raise ValueError("invalid threshold")
    started = monotonic()
    progress("importing PyTorch")
    import torch
    import numpy as np
    from evidence import build_evidence

    progress("checking CUDA")
    if not torch.cuda.is_available():
        raise RuntimeError("远程 CUDA 不可用")
    if args.model == "forecast_knmi_dbz":
        result = forecast_knmi(case, model, args.cutoff, torch, np, paths)
    else:
        result = forecast_work2(case, model, args.cutoff, args.threshold, torch, np, paths)
    predicted, observed, mask, threshold = result
    if predicted.shape != (model["horizon"], *observed.shape):
        raise ValueError("预测张量形状与模型契约不符")
    artifact = args.output / "forecast.npz"
    np.savez_compressed(artifact, prediction=predicted, latest_observation=observed, valid_mask=mask)
    payload = {
        "model": args.model,
        "case_id": args.case,
        "cutoff": args.cutoff,
        "horizon": model["horizon"],
        "version": model["version"],
        "unit": model["unit"],
        "elapsed_seconds": round(monotonic() - started, 3),
        "artifact": artifact.name,
        **build_evidence(predicted, observed, mask, args.cutoff, threshold),
    }
    temporary = args.output / "result.tmp"
    temporary.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    os.replace(temporary, args.output / "result.json")


if __name__ == "__main__":
    main()
