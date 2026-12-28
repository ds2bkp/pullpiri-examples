<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: Apache-2.0
-->

# Wireless capacity provider (reference)

Pullpiri's QoS Manager only reads `capacity.json`. Measuring link capacity is the provider's job (modem vendor / OEM).
`capacity_provider.py` is a reference for that job; `wireless_network_simulator.py` runs it.
It is a starting point, not a tuned or certified implementation.

## Modes (`capacityProvider.mode`)

| Mode | Reports | Validates |
|---|---|---|
| `ideal` (default) | the capacity configured for the emulated radio | QoS allocation logic (an upper bound, impossible on a real device) |
| `adaptive` | an estimate from observations only | what a real provider must solve |

The adaptive provider never reads the emulated capacity. It sees the RAT (4G/5G), the throughput and the queue delay
of the shaped radio queue. `capacity.json` carries the optional field `rat` next to the three existing keys.

## Algorithm (`AdaptiveEstimator`)

- **RAT change**: known from the modem without traffic. The budget moves at once to the budget at the last congestion of
  that RAT (`ratDefaultMbps` for a RAT never seen). That value is only a start point, never a limit.
- **Probe up**: while the delivered rate is at least `utilizationThreshold` x budget and no queue builds, the budget is
  raised every 0.5 s. The step starts at `probeIncreaseRatio` (5 %) and doubles every step up to `fastIncreaseRatio`
  (25 %). Nothing has to be verified: a wrong guess shows up as queue delay and is undone by the decrease.
- **Congestion**: queue delay above `delayThresholdMs` (12 ms) for `delayConfirmSteps` (2) consecutive steps; one spike is
  ignored. The budget falls to `decreaseToThroughput` (0.97) x the delivered rate, the step restarts small, and the
  budget holds for `stabilizationMs` (0.5 s).
- Without demand the budget stays; probing without demand would only add load.
- Allocated-PRB based estimation is avoided: the shaper limits traffic, the base station grants only that much, and the
  estimate never rises.
- Disconnected: the minimum is reported.

All waiting times are 0.5 to 1 s because the capacity can change every few seconds.

```yaml
capacityProvider:
  mode: adaptive
  initialCapacityMbps: 10
  estimation: {ratDefaultMbps: {4G: 10, 5G: 30}, delayThresholdMs: 12, fastIncreaseRatio: 0.25}
```

The values are starting points, not certified settings.

## Reference measurements (single host, 1x speed, 300 s, 3 runs per mode, QoS branch)

Difference of `adaptive` to `ideal` in average receive rate:

| Stream (level) | Random capacity (4G 8-25 / 5G 50-100 Mbps, every 3 s, PER 3 %) | Fixed capacity (4G 15 / 5G 80 Mbps, PER 0) |
|---|---:|---:|
| Emergency | -1.8 to -2.1 % | -0.3 % |
| Realtime | -1.0 to -2.8 % | -0.3 % |
| BestEffort | -4.8, -6.5, -22.2 % | -3.3 % |
| Deadline | -0.1 to -0.7 % (completed 3 of 3) | +0.2 % (completed 3 of 3) |

- The reported value was on average 1.04 to 1.08 of the real capacity (random capacity). It was below 80 % of the real
  capacity for 8 to 13 % of the samples and above 120 % for about 21 %.
- After a 4G to 5G change the report reached 80 % of the real capacity in 1.4 to 3.5 s (fixed capacity).
- Jitter of Emergency and Realtime (UDP, one-way delay per packet, random capacity) is the same in both modes: RFC 3550
  jitter about 0.3 ms and a change of 0.5 to 0.6 ms between consecutive packets. The p95 delay is 86 to 126 ms in both
  modes; it comes from the emulated radio queue. The Realtime p99 is higher with `adaptive` (709 against 304 ms).

## Replacing it on a real vehicle

Replace `QueueSensor` (tc counters) with modem/OS measurements (RAT, bandwidth, RI/layers, SINR, CQI, RTT or one-way
delay) and keep writing `downlinkCapacityMbps`, `uplinkCapacityMbps`, `observedUnixMs` and `rat`. The Pullpiri Manager does
not change. It reads `rat` when present: a change of `rat` restarts borrowing at once.

## Limits

- The reported value is above the real capacity for part of the time, so the shared radio queue holds more backlog than
  with `ideal` (above 20 ms in 27 % of the samples against 16 %).
- One run of BestEffort was 22 % below `ideal`; `ideal` itself varied by about 30 % between runs. Each row is 3 runs on
  one host, so differences of a few percent can be noise.
- The settings were chosen on the random-capacity condition reported here.
- Unit tests (`test_capacity_provider.py`) use a simple link model, not real TCP.
- One budget per direction: a probe cannot be limited to one QoS class.
- The sensor reads only the QoS branch (`radio_r`).
- Without `rat` the Manager infers a handover from a budget drop of 35 % or more; with `rat` it restarts borrowing on the
  change of technology.
