# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0
import json
import unittest

from capacity_provider import AdaptiveEstimator, QueueSensor, DECREASE


def run(estimator, schedule, demand=1000.0, step=0.5, start=0.0):
    """Closed loop. schedule: [(seconds, rat, actual_mbps)]. The estimator only sees observations."""
    now, history = start, []
    for seconds, rat, actual in schedule:
        for _ in range(int(seconds / step)):
            budget = estimator.budget
            throughput = min(demand, budget, actual)
            # A budget above the real link builds a standing queue; at or below it the queue stays empty.
            delay = 5.0 if budget <= actual else 5.0 + 100.0 * (budget - actual) / actual
            history.append((now, rat, actual, estimator.update(now, rat, throughput, delay)))
            now += step
    return history


def mean_ratio(history, rat, after=0.0):
    x = [b / a for t, r, a, b in history if r == rat and t >= after]
    return sum(x) / len(x)


class AdaptiveEstimatorTest(unittest.TestCase):
    def test_converges_without_being_told_the_capacity(self):
        for actual in (15, 80):
            history = run(AdaptiveEstimator(initial_mbps=10), [(60, '5G', actual)])
            # The search is a sawtooth around the capacity (probe up, fall back on queue delay), so judge the mean.
            self.assertTrue(0.85 <= mean_ratio(history, '5G', 30) <= 1.25, (actual, mean_ratio(history, '5G', 30)))

    def test_rat_change_moves_the_budget_at_once_to_the_remembered_value(self):
        e = AdaptiveEstimator(initial_mbps=10)
        run(e, [(40, '4G', 15), (40, '5G', 80)])
        self.assertGreater(e.memory['4G'], 10)
        self.assertGreater(e.memory['5G'], 50)
        now = 100.0
        e.update(now, '4G', 14, 5)
        self.assertLessEqual(e.budget, 17)            # back to the 4G value without waiting for the speed
        self.assertGreater(e.budget, 12)
        e.update(now + 1, '5G', 14, 5)
        self.assertGreater(e.budget, 50)               # and to the 5G value at once

    def test_unknown_rat_starts_from_its_default_and_then_finds_the_capacity(self):
        e = AdaptiveEstimator({'ratDefaultMbps': {'4G': 10, '5G': 30}}, 10)
        run(e, [(20, '4G', 15)])
        history = run(e, [(40, '5G', 80)], start=20.0)
        self.assertEqual(round(history[0][3]), 30)
        self.assertGreater(history[-1][3], 64)

    def test_does_not_overestimate_a_busy_link(self):
        # Same RAT label as a faster cell, but the real share is 15 Mbps: the budget must stay near 15.
        history = run(AdaptiveEstimator(initial_mbps=10), [(60, '5G', 15)])
        self.assertLess(mean_ratio(history, '5G', 20), 1.25)

    def test_follows_a_capacity_that_changes_every_three_seconds(self):
        # 4G 8..25 / 5G 50..100 Mbps changing every 3 s; the estimate must stay close on average.
        import random
        rnd = random.Random(7)
        schedule = []
        for i in range(80):
            rat = '4G' if (i // 25) % 2 == 0 else '5G'
            schedule.append((3, rat, rnd.randint(8, 25) if rat == '4G' else rnd.randint(50, 100)))
        history = run(AdaptiveEstimator(initial_mbps=10), schedule)
        ratio = [b / a for t, r, a, b in history if t > 15]
        self.assertGreater(sum(ratio) / len(ratio), 0.85)
        self.assertLess(sum(ratio) / len(ratio), 1.15)
        self.assertLess(sum(v < 0.8 for v in ratio) / len(ratio), 0.25)

    def test_budget_rises_without_waiting_after_a_congestion(self):
        e = AdaptiveEstimator(initial_mbps=40)
        run(e, [(10, '5G', 40)])
        history = run(e, [(6, '5G', 90)], start=10.0)
        self.assertGreater(history[-1][3], 0.8 * 90)   # a few seconds, not a probe pause

    def test_no_probing_without_demand(self):
        e = AdaptiveEstimator(initial_mbps=15)
        run(e, [(20, '5G', 80)], demand=3.0)
        self.assertEqual(e.budget, 15)

    def test_single_delay_spike_is_ignored(self):
        e = AdaptiveEstimator(initial_mbps=40)
        run(e, [(20, '5G', 40)])
        before = e.budget
        e.update(1000.0, '5G', 38, 90)
        e.update(1000.5, '5G', 38, 5)
        self.assertGreaterEqual(e.budget, before)

    def test_capacity_drop_within_a_rat_is_followed(self):
        e = AdaptiveEstimator(initial_mbps=80)
        history = run(e, [(10, '5G', 80), (20, '5G', 30)])
        last = [b for t, r, a, b in history[-20:]]
        self.assertLess(sum(last) / len(last), 30 * 1.3)   # mean of the last 10 s, not one point of the sawtooth

    def test_disconnect_falls_to_minimum_and_recovers(self):
        e = AdaptiveEstimator(initial_mbps=50)
        e.update(0, '5G', 40, 5)
        self.assertEqual(e.update(1, '5G', 0, 0, connected=False), 1)
        self.assertEqual(e.state, DECREASE)
        history = run(e, [(40, '5G', 50)], start=2.0)
        self.assertGreater(history[-1][3], 35)

    def test_estimate_never_exceeds_configured_limits(self):
        e = AdaptiveEstimator({'maxCapacityMbps': 40}, 10)
        run(e, [(30, '5G', 100)])
        self.assertLessEqual(e.budget, 40)


class QueueSensorTest(unittest.TestCase):
    @staticmethod
    def qdisc(sent, backlog=0):
        return json.dumps([{'kind': 'tbf', 'bytes': sent, 'backlog': backlog}, {'kind': 'netem', 'bytes': 1}])

    def test_throughput_and_delay(self):
        s = QueueSensor()
        self.assertIsNone(s.sample(self.qdisc(0), 0))
        mbps, delay = s.sample(self.qdisc(1_250_000, 62_500), 1)
        self.assertAlmostEqual(mbps, 10)
        self.assertAlmostEqual(delay, 50)

    def test_missing_tbf_is_ignored(self):
        self.assertIsNone(QueueSensor().sample('[{"kind": "noqueue"}]', 0))


class ProviderConfigTest(unittest.TestCase):
    def test_provider_config_reaches_worker_config(self):
        import simulator_config
        config = simulator_config.defaults()
        self.assertNotIn('capacityProvider', simulator_config.wireless(config, 75, 1))
        config['capacityProvider'] = {'mode': 'adaptive'}
        self.assertEqual(simulator_config.wireless(config, 75, 1)['capacityProvider'], {'mode': 'adaptive'})

    def test_validate_accepts_optional_provider_and_rejects_bad_mode(self):
        import simulator_config
        config = simulator_config.defaults()
        simulator_config.validate(config)
        config['capacityProvider'] = {'mode': 'adaptive'}
        self.assertEqual(simulator_config.validate(config)['capacityProvider'], {'mode': 'adaptive'})
        config['capacityProvider'] = {'mode': 'magic'}
        with self.assertRaises(ValueError):
            simulator_config.validate(config)
        config['capacityProvider'] = {'mode': 'ideal'}
        config['unknown'] = 1
        with self.assertRaises(ValueError):
            simulator_config.validate(config)


if __name__ == '__main__':
    unittest.main()
