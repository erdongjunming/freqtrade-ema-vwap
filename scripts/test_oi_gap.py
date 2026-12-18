import json
import unittest
from unittest.mock import Mock
import panorama as p

class BucketTests(unittest.TestCase):
    def compare(self, prior, current):
        history=Mock()
        history.read_text.return_value=json.dumps(dict(ts='2026-12-16T10:16:50+08:00',oi=671196010,oi_ts=prior))
        audit={}
        value=p.oi_chg_vs_history(697898994,current,history,audit=audit)
        return value,audit.get('oi_gap_seconds')

    def test_day_gap(self):
        self.assertEqual(self.compare(1797300300,1797387300),('gap',87000))

    def test_delayed_collection(self):
        # API bucket starts remain adjacent regardless of the local fetch time.
        value,gap=self.compare(1797387000,1797387300)
        self.assertEqual(gap,300)
        self.assertAlmostEqual(value,(697898994/671196010-1)*100)

    def test_repeat_and_missing(self):
        self.assertEqual(self.compare(1797387300,1797387300),('stale',0))
        for prior in (None,1797386700,1797387600):
            self.assertEqual(self.compare(prior,1797387300)[0],'gap')
