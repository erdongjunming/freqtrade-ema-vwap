"""Read-only integration checks on actual captured data, no API calls."""
import unittest
import json
import sqlite3
import gate_archive as g
import gate_review as review


@unittest.skipUnless(g.DB.exists(),'run gate_archive.py first')
class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(g.DB.as_uri()+'?mode=ro',uri=True)
        self.addCleanup(self.db.close)
        self.end=self.db.execute("select max(event_time) from facts where channel='15m'").fetchone()[0]
        self.data=review.load(self.db,self.end-900,self.end)

    def test_closed(self):
        row=review.research(self.data,self.end)
        self.assertIsNone(row['exhaustion']['funding'])
        self.assertEqual(row['events'][-1]['open_time'],self.end-900)
        self.assertEqual(row['oi_price_obs']['5m']['end'],self.end-300)
        self.assertEqual(row['vr15'],row['events'][-1]['ratio'])

    def test_gap(self):
        del self.data['oi'][self.end-300]
        self.assertIsNone(g.observation(self.data,self.end)['5m']['oi_pct'])
        del self.data['1h'][self.end//3600*3600-3600]
        with self.assertRaises(KeyError):
            review.research(self.data,self.end)

    def test_live(self):
        rows=self.db.execute('select payload from live order by slot desc limit 10').fetchall()
        self.assertTrue(rows)
        for raw, in rows:
            obj=json.loads(raw)
            self.assertEqual(obj['rule'],g.RULE)
            self.assertEqual(g.p.judge(obj['inputs']),(obj['reading'],obj['reasons']))
            self.assertEqual(g.audit(obj['inputs'])['exhaustion'],obj['exhaustion'])
        print('verified live snapshots',len(rows))

    def test_no_future(self):
        earlier=self.end-900
        before=review.research(self.data,earlier)
        truncated=review.load(self.db,earlier-900,earlier)
        self.assertEqual(before,review.research(truncated,earlier))

    def test_timing(self):
        self.assertEqual(self.db.execute('select count(*) from facts where event_time>available_at or available_at>ingested_at').fetchone()[0],0)
        self.assertEqual(self.db.execute('select count(*) from live where event_time<slot or ingested_at>=slot+300').fetchone()[0],0)


class FundingTests(unittest.TestCase):
    def test_missing_opposite(self):
        v=review.funding_stats({0:.0006,600:-.0006},0,900)['负向']
        self.assertEqual((v['unknown_start'],v['edges'],v['minutes']),(1,0,0))

    def test_boundaries(self):
        stats=review.funding_stats({0:.0005,300:.0006,600:.0006,900:-.0005,1200:-.0006},300,1500)
        self.assertEqual([stats[k]['edges'] for k in ('正向','负向')],[1,1])
        self.assertEqual(stats['正向']['minutes'],5)
        self.assertEqual(stats['负向']['hits'],1)


if __name__=='__main__':
    unittest.main()
