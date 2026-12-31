from datetime import timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

import numpy as np

from backend import beijing as bj
from worker.beijing import HistoricalProvider, check_output, clock, SOURCE
from worker.evidence import grid_frame

SETTINGS = SimpleNamespace(area_fraction=.01, duration=2, threshold_dbz=40)


class BeijingReplay(TestCase):
    def test_clock_and_window(self):
        self.assertEqual(clock(10).astimezone(timezone.utc).isoformat(), "2025-07-04T19:33:00+00:00")
        reader = HistoricalProvider()
        reader.frame = Mock(side_effect=lambda i, dual: i)
        for dual, n in [(True,10),(False,5)]:
            for cutoff in (10,11,21):
                self.assertEqual(reader.window(cutoff,dual).tolist(), list(range(cutoff-n+1,cutoff+1)))
        with self.assertRaises(ValueError):
            reader.window(22,True)
        reader.frame.side_effect = FileNotFoundError()
        with self.assertRaises(FileNotFoundError):
            reader.window(11,True)

    def test_output_location(self):
        check_output("/data/qiansen/nowcast-agent/jobs")
        for path in (SOURCE, "/data/qiansen/../other/jobs", "/data/qiansen2/jobs"):
            with self.assertRaises(ValueError):
                check_output(path)

    def test_route(self):
        def plan(text, **context):
            return bj.plan(text,context,SETTINGS,None)
        initial = plan("北京未来一小时会下雨吗")["plan"]
        self.assertEqual((initial["case_id"],initial["model"],initial["cutoff"]),("BJX-0705",bj.DUAL,10))
        context = dict(cutoff=10,model=bj.DUAL,duty={"place":"海淀区"})
        change = plan("切换到 MS_DIMNet 同时刻起报",**context)["plan"]
        self.assertEqual((change["model"],change["cutoff"],change["task"]["place"]),(bj.SINGLE,10,"海淀区"))
        update = plan("推进一帧",**context)["plan"]
        self.assertEqual(update["cutoff"],11)
        self.assertFalse(update["restart"])
        self.assertEqual(plan("跳转到 04:03，研判G6高速")["plan"]["cutoff"],15)
        self.assertIn("reply",plan("推进一帧",cutoff=21))
        for query in ("跳转到 04:04","京沪高速","南京未来一小时","120.1,39.9","CIKM-001"):
            self.assertIn("reply",plan(query))

    def test_map_orientation_rates_and_gaps(self):
        self.assertEqual(bj.locate("G6"),"G6 京藏高速")
        for size in (101,256):
            field = np.zeros((size,size))
            field[:50,:40] = 50
            valid = np.ones_like(field,bool)
            sample = grid_frame(field,valid,40,True)
            np.testing.assert_array_equal(bj.maps(sample)[1],field>=40)
            high = grid_frame(field+50,valid,40,True)
            gap = grid_frame(field,~valid,40,True)
            rows = bj.geography({"grid":[sample,high,high,gap]},3,"116.40,39.90",SETTINGS)
            self.assertEqual(len(rows),23)
            for row in rows:
                self.assertEqual(row["rates"][1:], [1.,1.,None],row["name"])
                self.assertEqual(row["runs"],[[1,2]])
