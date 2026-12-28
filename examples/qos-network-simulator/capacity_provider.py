# SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
# SPDX-License-Identifier: Apache-2.0
"""Reference capacity provider: reports capacity to the Pullpiri QoS Manager (capacity.json).

Pullpiri only consumes a capacity number. How it is obtained is the provider's job (modem vendor / OEM).
This module is a reference for that job. It must never read the capacity the radio emulator configured:
it sees only what a real device could see.

  * RAT (4G/5G) : known from the modem without any traffic. A change moves the budget at once to the last congestion
                  point of that RAT (or a default); it never waits for the speed to follow.
  * Throughput  : delivered rate of the radio link.
  * Queue delay : standing delay of the radio queue, the congestion signal.

Within a RAT the capacity is found from delivery, not from allocated PRBs (the shaper limits the traffic, the base
station then grants only that much, and the estimate would never rise again):
  * Probe up   : while the delivered rate fills the budget and no queue builds, raise the budget. The step starts small
                 and doubles every step, so a large gain is reached in a few steps. Nothing has to be verified:
                 a wrong guess shows up as queue delay and is undone by the fast decrease below.
  * Congestion : queue delay above the limit for `delayConfirmSteps` steps (one spike is ignored). Drop to the delivered
                 rate, restart with the small step, and remember the point for this RAT as a start value only.
The capacity may change every few seconds, so no waiting time is longer than a second or two.
"""
import json

STABLE, PROBE, FAST_PROBE, DECREASE, HOLD = 'STABLE', 'PROBE', 'FAST_PROBE', 'DECREASE', 'HOLD'

DEFAULTS = {
    'minCapacityMbps': 1,
    'maxCapacityMbps': 100,
    'ratDefaultMbps': {'4G': 10, '5G': 30},  # start of a RAT never seen before
    'probeIncreaseRatio': 0.05,              # first step after a congestion or a RAT change; doubles every step
    'fastIncreaseRatio': 0.25,               # largest step (0.5 overshot: more queue delay, no gain)
    'delayThresholdMs': 12,                  # standing queue delay that means congestion
    'delayConfirmSteps': 2,                  # consecutive steps above the threshold (a single spike is ignored)
    'decreaseToThroughput': 0.97,            # on congestion the budget falls to this share of the delivered rate
    'utilizationThreshold': 0.85,            # delivered / budget at which more capacity is wanted
    'stepIntervalMs': 500,
    'stabilizationMs': 500,                  # hold after a congestion
}


class AdaptiveEstimator:
    """Demand driven budget search. Pure logic: time and observations are passed in."""

    def __init__(self, config=None, initial_mbps=None):
        self.cfg = {**DEFAULTS, **(config or {})}
        self.budget = float(initial_mbps or self.cfg['minCapacityMbps'])
        self.state = STABLE
        self.rat = None
        self.memory = {}          # RAT -> budget at its last congestion (a start value, never a limit)
        self.bad = 0
        self.last_step = None
        self.hold_until = 0.0
        self.ratio = self.cfg['probeIncreaseRatio']

    def _clamp(self, value):
        return max(self.cfg['minCapacityMbps'], min(self.cfg['maxCapacityMbps'], value))

    def _enter_rat(self, rat):
        first = self.rat is None
        self.rat = rat
        if rat in self.memory:
            self.budget = self._clamp(self.memory[rat])
        elif not first:
            self.budget = self._clamp(self.cfg['ratDefaultMbps'].get(rat, self.budget))
        self.bad, self.last_step, self.hold_until = 0, None, 0.0
        self.ratio = self.cfg['probeIncreaseRatio']
        self.state = FAST_PROBE

    def update(self, now, rat, throughput_mbps, queue_delay_ms, connected=True):
        """Return the capacity (Mbps) to report. `now` is seconds on any monotonic clock."""
        c = self.cfg
        if not connected:
            self.budget = float(c['minCapacityMbps'])
            self.bad = 0
            self.ratio = c['probeIncreaseRatio']
            self.hold_until = now + c['stabilizationMs'] / 1000
            self.state = DECREASE
            return self.budget
        if rat != self.rat:
            self._enter_rat(rat)
        if self.last_step is not None and now - self.last_step < c['stepIntervalMs'] / 1000:
            return self.budget
        self.last_step = now
        self.bad = self.bad + 1 if queue_delay_ms > c['delayThresholdMs'] else 0
        if self.bad >= c['delayConfirmSteps']:
            target = throughput_mbps * c['decreaseToThroughput'] if throughput_mbps > 0.5 else self.budget * 0.7
            self.budget = self._clamp(min(target, self.budget))
            self.memory[self.rat] = self.budget
            self.bad = 0
            self.ratio = c['probeIncreaseRatio']
            self.hold_until = now + c['stabilizationMs'] / 1000
            self.state = DECREASE
        elif now < self.hold_until:
            self.state = HOLD
        elif throughput_mbps >= self.budget * c['utilizationThreshold']:
            # The link carries what the budget allows and no queue builds up: there is probably more capacity.
            self.budget = self._clamp(self.budget * (1 + self.ratio))
            self.state = FAST_PROBE if self.ratio >= 0.2 else PROBE
            self.ratio = min(c['fastIncreaseRatio'], self.ratio * 2)
        else:
            # No extra demand: keep the budget. Probing without demand would only add load.
            self.state = STABLE
        return self.budget


class QueueSensor:
    """Throughput and queue delay of one shaped radio device from `tc -s -j qdisc show` (tbf entry).

    This is the simulator's stand-in for a modem/OS measurement (counters, RTT or one-way delay probes).
    """

    def __init__(self):
        self.bytes = None
        self.at = None

    @staticmethod
    def parse(text):
        for entry in json.loads(text or '[]'):
            if entry.get('kind') == 'tbf':
                return int(entry.get('bytes', 0)), int(entry.get('backlog', 0))
        return None

    def sample(self, text, now):
        """Return (throughput_mbps, queue_delay_ms), or None until two samples exist."""
        parsed = self.parse(text)
        if parsed is None:
            return None
        total, backlog = parsed
        previous, previous_at, self.bytes, self.at = self.bytes, self.at, total, now
        if previous is None or now <= previous_at:
            return None
        mbps = max(0, total - previous) * 8 / (now - previous_at) / 1e6
        delay = backlog * 8 / (mbps * 1e6) * 1000 if mbps > 0.01 else 0.0
        return mbps, delay
