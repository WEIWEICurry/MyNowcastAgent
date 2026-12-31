"""Read-only BJXCN archive operations. Run preview in the configured model environment."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
import re
import sys

from beijing import SOURCE, START, FIELDS

PATTERN = re.compile(r"Z_RADR_I_BJXCN_(\d{14})_O_DOR_MOC_CAP_FMT\.nc")
PRODUCTS = {"CRF": ("prdt_crf_raw_log", "custom1", 0), **{
    k:(v,"default",3) for k,v in zip(("dBZ","KDP","ZDR"),FIELDS)}}


def inventory():
    days = defaultdict(list)
    for path in SOURCE.iterdir():
        m = PATTERN.fullmatch(path.name)
        if not m or not path.is_file():
            continue
        try:
            stamp = datetime.strptime(m[1],"%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).astimezone(START.tzinfo)
        except ValueError:
            continue
        days[stamp.date().isoformat()].append(stamp.hour*60+stamp.minute)
    result = []
    for date, minutes in sorted(days.items()):
        slots = sorted(set(minutes))
        missing = sorted(set(range(slots[0],slots[-1]+1,3))-set(slots))
        result.append(dict(date=date,count=len(minutes),first=slots[0],last=slots[-1],
                           missing=len(missing),gaps=missing[:12],slots=slots))
    return result


def preview(date, minute, product):
    import numpy as np
    import h5py
    import base64
    import zlib
    stamp = datetime.strptime(date,"%Y-%m-%d").replace(tzinfo=START.tzinfo)+timedelta(minutes=minute)
    utc = stamp.astimezone(timezone.utc)
    path = SOURCE / f"Z_RADR_I_BJXCN_{utc:%Y%m%d%H%M%S}_O_DOR_MOC_CAP_FMT.nc"
    key,axis,level = PRODUCTS[product]
    with h5py.File(path,"r") as src:
        if int(np.asarray(src.attrs["information.time.start"]).item()) != int(utc.timestamp()):
            raise ValueError("time mismatch")
        for k,n,start,end in [(2,944,39.4,41.1),(3,932,115.4,117.6)]:
            if not np.allclose(src[f"coordinate.{axis}.3.{k}"][:], start+(np.arange(n)+.5)*(end-start)/n,
                               rtol=0,atol=.00002):
                raise ValueError("grid mismatch")
        if level and src["coordinate.default.3.1"][level] != 2000:
            raise ValueError("missing altitude")
        available = [p for p,(k,_,i) in PRODUCTS.items() if "observation."+k in src and src["observation."+k].shape[0]>i]
        if product not in available:
            return dict(available=available,error="missing")
        field = src["observation."+key]
        y = 943-((np.arange(256)+.5)*944/256).astype(int)
        x = ((np.arange(256)+.5)*932/256).astype(int)
        a = field[level][np.ix_(y,x)]
        valid = np.isfinite(a) & (a!=np.asarray(field.attrs["_FillValue"]).item())
        if not valid.any():
            return dict(available=available,error="empty")
        # A display raster and a float sample layer share the same grid.
        low,high = {"ZDR":(-4,8),"KDP":(-2,14)}.get(product,(0,80))
        pixels = np.where(valid,1+254*np.clip((a-low)/(high-low),0,1),0).astype(np.uint8)
        def pack(values):
            return base64.b64encode(zlib.compress(values.tobytes())).decode("ascii")
        return dict(date=date,minute=minute,product=product,available=available,valid=float(valid.mean()),
                    low=low,high=high,image="z:256:"+pack(pixels),
                    values=pack(np.where(valid,a,np.nan).astype("<f4")))


if __name__ == "__main__":
    print(json.dumps(preview(sys.argv[1],int(sys.argv[2]),sys.argv[3]),allow_nan=False))
