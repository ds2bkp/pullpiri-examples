# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0
import unittest

import traffic_gen
from traffic_gen import DelayStats


class DelayStatsTest(unittest.TestCase):
    def test_empty_has_no_snapshot(self):
        self.assertIsNone(DelayStats().snapshot())

    def test_constant_delay_has_no_jitter(self):
        d = DelayStats()
        for _ in range(100):
            d.add(0.010)
        s = d.snapshot()
        self.assertEqual(s['count'], 100)
        self.assertEqual(s['jitter_ms'], 0)
        self.assertEqual(s['ipdv_mean_ms'], 0)
        self.assertEqual(s['p50_ms'], 10.5)

    def test_alternating_delay_gives_the_expected_variation(self):
        d = DelayStats()
        for i in range(2000):
            d.add(0.010 if i % 2 else 0.030)
        s = d.snapshot()
        self.assertAlmostEqual(s['ipdv_mean_ms'], 20, delta=0.1)
        self.assertAlmostEqual(s['ipdv_max_ms'], 20, delta=0.01)
        self.assertAlmostEqual(s['jitter_ms'], 20, delta=0.5)  # RFC 3550 estimate converges to the mean change
        self.assertEqual(s['p50_ms'], 10.5)
        self.assertEqual(s['p95_ms'], 30.5)

    def test_tail_percentiles_and_overflow_bucket(self):
        d = DelayStats()
        for _ in range(98):
            d.add(0.005)
        d.add(0.050)
        d.add(5.0)  # far above the histogram: counted in the last bucket
        s = d.snapshot()
        self.assertEqual(s['p50_ms'], 5.5)
        self.assertEqual(s['p99_ms'], 50.5)
        self.assertEqual(d.percentile(100), DelayStats.BUCKETS - 0.5)

    def test_negative_transit_is_clamped(self):
        d = DelayStats()
        d.add(-0.5)
        self.assertEqual(d.snapshot()['p50_ms'], 0.5)

    def test_header_carries_the_send_time(self):
        packed = traffic_gen.UDP_HEADER.pack(b'r' * 16, 1000, 7, 123.456)
        run, goal, sequence, sent = traffic_gen.UDP_HEADER.unpack(packed)
        self.assertEqual((run, goal, sequence, sent), (b'r' * 16, 1000, 7, 123.456))


if __name__ == '__main__':
    unittest.main()
