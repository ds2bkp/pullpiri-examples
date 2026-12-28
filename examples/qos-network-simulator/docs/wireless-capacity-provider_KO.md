<!--
SPDX-FileCopyrightText: Copyright 2026 LG Electronics Inc.
SPDX-License-Identifier: Apache-2.0
-->

# 무선 용량 제공자(참조 구현)

Pullpiri QoS Manager는 `capacity.json`만 읽습니다. 링크 용량 측정은 제공자(모뎀 벤더 / OEM)의 일입니다.
`capacity_provider.py`가 그 참조 구현이고 `wireless_network_simulator.py`가 실행합니다.
튜닝이나 인증을 마친 구현이 아니라 출발점입니다.

## 모드 (`capacityProvider.mode`)

| 모드 | 보고 값 | 검증 대상 |
|---|---|---|
| `ideal`(기본) | 에뮬레이션 무선에 설정한 용량 | QoS 할당 로직(상한 기준, 실제 장치에서는 불가능) |
| `adaptive` | 관측만으로 만든 추정값 | 실제 제공자가 풀어야 할 문제 |

adaptive 제공자는 에뮬레이션 용량을 읽지 않습니다. RAT(4G/5G), 쉐이핑된 무선 큐의 처리량과 큐 지연만 봅니다.
`capacity.json`에는 기존 세 키 옆에 선택 필드 `rat`가 추가됩니다.

## 알고리즘 (`AdaptiveEstimator`)

- **RAT 변경**: 모뎀에서 트래픽 없이 알 수 있습니다. 예산을 그 RAT의 마지막 혼잡 시점 예산으로 즉시 옮깁니다(처음 보는 RAT는
  `ratDefaultMbps`). 이 값은 시작점일 뿐 상한이 아닙니다.
- **상향 탐색**: 전달 속도가 예산 x `utilizationThreshold` 이상이고 큐가 쌓이지 않으면 0.5초마다 예산을 올립니다. 증가폭은
  `probeIncreaseRatio`(5 %)에서 시작해 매 단계 두 배로 커지며 `fastIncreaseRatio`(25 %)가 상한입니다. 성공 여부를 따로
  검증하지 않습니다. 잘못 올리면 큐 지연으로 드러나고 감소 동작이 되돌립니다.
- **혼잡**: 큐 지연이 `delayThresholdMs`(12 ms)를 `delayConfirmSteps`(2)번 연속 넘으면 혼잡입니다. 한 번의 튐은 무시합니다.
  예산을 전달 속도 x `decreaseToThroughput`(0.97)로 내리고, 증가폭을 작게 다시 시작하며, `stabilizationMs`(0.5초) 동안
  유지합니다.
- 수요가 없으면 예산을 유지합니다. 수요 없이 탐색하면 부하만 늘기 때문입니다.
- 할당 PRB 기반 추정은 피합니다. 쉐이퍼가 트래픽을 묶으면 기지국도 그만큼만 할당해 추정값이 오르지 못합니다.
- 단절이면 최소값을 보고합니다.

용량이 몇 초마다 바뀔 수 있어서 모든 대기 시간은 0.5~1초입니다.

```yaml
capacityProvider:
  mode: adaptive
  initialCapacityMbps: 10
  estimation: {ratDefaultMbps: {4G: 10, 5G: 30}, delayThresholdMs: 12, fastIncreaseRatio: 0.25}
```

값은 인증된 설정이 아니라 시작값입니다.

## 참조 측정 (단일 호스트, 1배속, 300초, 모드당 3회, QoS 브랜치)

평균 수신 속도에서 `adaptive`와 `ideal`의 차이:

| 스트림(등급) | 무작위 용량 (4G 8~25 / 5G 50~100 Mbps, 3초마다, PER 3 %) | 고정 용량 (4G 15 / 5G 80 Mbps, PER 0) |
|---|---:|---:|
| Emergency | -1.8 ~ -2.1 % | -0.3 % |
| Realtime | -1.0 ~ -2.8 % | -0.3 % |
| BestEffort | -4.8, -6.5, -22.2 % | -3.3 % |
| Deadline | -0.1 ~ -0.7 %(완료 3/3) | +0.2 %(완료 3/3) |

- 보고값은 평균적으로 실제 용량의 1.04~1.08배였습니다(무작위 용량). 실제의 80 % 미만인 표본이 8~13 %, 120 % 초과가
  약 21 %였습니다.
- 4G에서 5G로 바뀐 뒤 보고값이 실제 용량의 80 %에 도달하는 데 1.4~3.5초가 걸렸습니다(고정 용량).
- Emergency와 Realtime의 지터(UDP, 패킷별 단방향 지연, 무작위 용량)는 두 모드가 같습니다. RFC 3550 지터는 약 0.3 ms,
  연속 패킷 간 변화는 0.5~0.6 ms입니다. p95 지연은 두 모드 모두 86~126 ms이며 에뮬레이션 무선 큐에서 나옵니다.
  Realtime p99는 `adaptive`가 더 높습니다(709 대 304 ms).

## 실제 차량에서 교체

`QueueSensor`(tc 카운터)를 모뎀/OS 측정(RAT, 대역폭, RI/Layer, SINR, CQI, RTT 또는 단방향 지연)으로 바꾸고
`downlinkCapacityMbps`, `uplinkCapacityMbps`, `observedUnixMs`, `rat`를 계속 씁니다. Pullpiri Manager는 바꾸지 않습니다.
Manager는 `rat`가 있으면 읽고, `rat`가 바뀌면 대여를 즉시 다시 시작합니다.

## 한계

- 보고값이 시간의 일부 동안 실제 용량보다 높아서, 공유 무선 큐의 백로그가 `ideal`보다 큽니다(20 ms 초과 표본이 27 %,
  `ideal`은 16 %).
- BestEffort 한 번은 `ideal`보다 22 % 낮았고, `ideal`도 실행 사이에 약 30 % 흔들렸습니다. 각 행은 한 호스트에서 3회라서
  몇 % 차이는 잡음일 수 있습니다.
- 설정은 여기에 보고한 무작위 용량 조건에서 골랐습니다.
- 단위 테스트(`test_capacity_provider.py`)는 실제 TCP가 아닌 단순한 링크 모델을 씁니다.
- 방향마다 예산 하나뿐이라 특정 QoS 클래스에만 탐색을 허용할 수 없습니다.
- 센서는 QoS 쪽(`radio_r`)만 봅니다.
- `rat`가 없으면 Manager는 예산이 35 % 이상 떨어질 때 핸드오버로 추정하고, 있으면 기술이 바뀔 때 대여를 다시 시작합니다.
