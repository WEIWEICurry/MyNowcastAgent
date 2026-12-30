"""BJXCN acquisition. Source files are opened read-only, never indexed in place."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

SOURCE = Path("/data/Datasets/BJX_radar_data")
START = datetime(2025, 7, 5, 3, 33, tzinfo=timezone(timedelta(hours=8)))
CASE = "BJX-0705"
FIRST, LAST = 10, 21
SINGLE = "forecast_cikm_dbz"
DUAL = "forecast_njucpol_dualpol"
FIELDS = ["base_ref_cor_log", "base_kdp_lsf_x_lin", "base_zdr_cor_log"]


def check_output(path):
    if Path("/data/qiansen").absolute() not in Path(path).resolve().parents:
        raise ValueError("BJXCN output must be under /data/qiansen")


def clock(frame):
    return START + timedelta(minutes=6*(frame-FIRST))


class HistoricalProvider:
    def __init__(self, root=SOURCE):
        self.root = root

    def frame(self, frame, dual):
        import h5py
        import numpy as np
        stamp = clock(frame).astimezone(timezone.utc)
        path = self.root / f"Z_RADR_I_BJXCN_{stamp:%Y%m%d%H%M%S}_O_DOR_MOC_CAP_FMT.nc"
        side = 256 if dual else 101
        axis = "default" if dual else "custom1"
        with h5py.File(path, "r") as f:
            if int(np.asarray(f.attrs["information.time.start"]).item()) != int(stamp.timestamp()):
                raise ValueError("BJXCN time mismatch")
            if dual and f["coordinate.default.3.1"][3] != 2000:
                raise ValueError("missing 2 km layer")
            for k, length, low, high in [(2,944,39.4,41.1),(3,932,115.4,117.6)]:
                centers = low + (np.arange(length)+.5)*(high-low)/length
                if not np.allclose(f[f"coordinate.{axis}.3.{k}"][:], centers, rtol=0, atol=.00002):
                    raise ValueError("unexpected geographic grid")
            # Sample cell centres on a north-up equiangular grid.
            y = 943 - ((np.arange(side)+.5)*944/side).astype(int)
            x = ((np.arange(side)+.5)*932/side).astype(int)
            channels = []
            for key in FIELDS if dual else ["prdt_crf_raw_log"]:
                field = f["observation."+key]
                if field.shape[1:] != (944,932):
                    raise ValueError("unexpected field dimensions")
                data = field[3 if dual else 0][np.ix_(y,x)]
                fill = np.asarray(field.attrs["_FillValue"]).item()
                valid = np.isfinite(data) & (data != fill)
                if not valid.any():
                    raise ValueError("missing "+key)
                channels.append(np.where(valid, data, np.nan))
        return np.stack(channels)

    def window(self, cutoff, dual):
        import numpy as np
        if not FIRST <= cutoff <= LAST:
            raise ValueError("outside replay")
        return np.stack([self.frame(i, dual) for i in range(cutoff-(9 if dual else 4), cutoff+1)])


def forecast(key, model, cutoff, torch, np, paths, drivers):
    dual = key == DUAL
    raw = HistoricalProvider().window(cutoff, dual)
    mask = np.isfinite(raw)
    if dual:
        # Frozen training constants, ordered dBZ, KDP, ZDR. No training data file opened.
        mean = np.array([4.038647, .00789771, .05604182], np.float32)[None,:,None,None]
        std = np.array([9.907978, .29518294, .47685426], np.float32)[None,:,None,None]
        batch = np.where(mask, (raw-mean)/std, 0).astype(np.float32)
        output = drivers.run_sar(model, torch, paths, batch, mask)
        predicted = output[0,:,0].float().cpu().numpy()*std.flat[0]+mean.flat[0]
    else:
        predictor = drivers.load_msdimnet(model, torch, paths)
        inputs = np.clip(np.nan_to_num(raw)/80,0,1)
        padded = torch.nn.functional.pad(torch.from_numpy(inputs),(13,14,13,14))
        predicted = drivers.predict_msdimnet(predictor,padded[None],torch)*80
    if not np.isfinite(predicted).all():
        raise ValueError("nonfinite BJXCN forecast")
    return predicted, raw[-1,0], mask[-1,0]
