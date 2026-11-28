"""Compare a completed first-window forecast with the archived inference path."""

import argparse
import json
from pathlib import Path
import sys
from types import SimpleNamespace

from config import model_paths


def knmi_reference(torch):
    paths = model_paths("forecast_knmi_dbz")
    sys.path.insert(0, str(paths["code"]))
    from knmi_test_common import KNMI, build_model, center_crop_101, get_seq_tensor

    dataset = KNMI(str(paths["data"].parent), split="test", img_size=128, seq_len=18)
    if Path(dataset.sample_dirs[0]).name != "sample_1":
        raise ValueError("unexpected first KNMI sample")
    device = torch.device("cuda")
    args = SimpleNamespace(img_channel=1, img_size=128, frames_in=6, frames_out=12,
                           use_diff=True, checkpoint=str(paths["weights"]))
    torch.manual_seed(0)
    predictor = build_model(args, device)
    inputs = get_seq_tensor({"frames": dataset[0][None]}, device, 1)[:, :6]
    with torch.no_grad():
        result, _ = predictor.predict(frames_in=inputs, compute_loss=False, T_out=12)
    return center_crop_101(result.clamp(0, 1))[0, :, 0].cpu().numpy()


def work2_reference(torch):
    paths = model_paths("forecast_njucpol_dualpol")
    sys.path.insert(0, str(paths["code"]))
    from evaluation.evaluate_simvp import configure_fp32
    from training.dataset import NJUCPOLTaskDataset
    from training.train_simvp import model_from_config

    configure_fp32()
    checkpoint = torch.load(paths["weights"], map_location="cpu", weights_only=False)
    config = checkpoint["config"]
    dataset = NJUCPOLTaskDataset(paths["data"], "test", **config["task"])
    try:
        items = [dataset[i] for i in range(4)]
        if items[0]["event_name"] != "data_dir_216" or items[0]["start_index"] != 0:
            raise ValueError("unexpected first Work2 case")
        predictor = model_from_config(config).cuda().float().eval()
        predictor.load_state_dict(checkpoint["model"], strict=True)
        inputs = torch.stack([item["inputs"] for item in items]).cuda()
        with torch.inference_mode(), torch.autocast("cuda", enabled=False):
            return dataset.inverse_transform_targets(predictor(inputs))[0, :, 0].cpu().numpy()
    finally:
        dataset.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model", choices=("knmi", "work2"))
    parser.add_argument("artifact", type=Path)
    args = parser.parse_args()
    import numpy as np
    import torch

    expected = knmi_reference(torch) if args.model == "knmi" else work2_reference(torch)
    with np.load(args.artifact, allow_pickle=False) as archive:
        actual = archive["prediction"]
    atol = 1e-6 if args.model == "knmi" else 1e-4
    print(json.dumps({"model": args.model, "shape": actual.shape, "max_abs_error": float(np.max(np.abs(expected - actual)))}))
    np.testing.assert_allclose(actual, expected, rtol=1e-5, atol=atol)


if __name__ == "__main__":
    main()
