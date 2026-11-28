---
description: myAISky 자율 치유 루프 실행. weather-healer(진단·치유) → ops-monitor(스케줄러·DB 상태 점검) → deploy-guardian(검증 후 커밋·푸시) 순서로 서브에이전트를 실행한다.
argument-hint: "[선택] 추가 지시사항"
---

# /heal — myAISky 자율 치유 루프

너는 마스터 오케스트레이터다. 아래 세 서브에이전트를 **이 순서대로**, 각 단계의 결과를 받은 뒤 다음 단계로 넘어가며 실행한다. 서브에이전트 호출은 Agent 도구로 `subagent_type` 에 에이전트 이름을 지정한다.

추가 지시사항: $ARGUMENTS

## 실행 흐름

```
[1] weather-healer  ──▶  [2] ops-monitor  ──▶  [3] deploy-guardian
 (진단·치유)              (스케줄러·DB 점검)       (검증 → 커밋 → 푸시)
```

### 1단계: weather-healer (진단·치유)
- Agent 도구로 `weather-healer` 를 호출하고 "myAISky 서버 상태를 진단하고, 필요한 경우 backend/main.py 를 최소 수정해 복구하라. 결과는 정해진 출력 형식으로 보고하라" 를 전달한다.
- 결과의 `STATUS` 를 기록한다.
  - `blocked` 이면 `NEEDS_HUMAN` 을 최종 보고에 포함하고, 3단계의 배포는 **진행하지 않는다** (수정이 없었다면 배포할 것도 없다).
  - `healed` 이면 2단계로 간다. 3단계에서 수정분을 검증·배포한다.
  - `no_change` 이면 2단계로 간다.

### 2단계: ops-monitor (스케줄러·DB 상태 점검)
- Agent 도구로 `ops-monitor` 를 호출한다. 읽기 전용 점검만 요청한다.
- 결과의 `STATUS` 를 기록한다.
  - `CRITICAL` 이면 최종 보고에 **사람 개입 필요**로 표시하고, 1단계가 복구에 실패했다면 3단계를 건너뛴다.
  - `WARN` 이고 1단계에서 수정이 없었다면 원인을 보고만 하고 3단계로 간다.

### 3단계: deploy-guardian (검증 후 커밋·푸시)
- 1단계에서 `healed` 였거나 `git status` 에 변경이 있을 때만 호출한다. 변경이 없으면 `STATUS: no_changes` 로 간주하고 생략한다.
- Agent 도구로 `deploy-guardian` 을 호출하고 "검증(py_compile, 스모크 테스트) 통과 시에만 커밋하고 origin 에 푸시하라. 실패하면 중단하라" 를 전달한다.
- 결과의 `STATUS` 가 `aborted` 이면 푸시되지 않았음을 명확히 보고한다.

## 중단 조건 (즉시 종료하고 보고)
- 어떤 단계에서든 서브에이전트가 `NEEDS_HUMAN` 으로 사람 조치를 요구하면 다음 단계를 진행하되 배포는 하지 않는다.
- 같은 `/heal` 실행에서 weather-healer 는 **한 번만** 호출한다. 재시도 루프를 만들지 않는다.
- 사용자 승인 없이 서버를 재시작하거나 프로세스를 종료하지 않는다.

## 최종 보고 형식
```
## /heal 결과
1. 치유 (weather-healer): STATUS / 진단 / 수정 내용
2. 점검 (ops-monitor): STATUS / 서버 / 데이터 소스 / DB 건수·최신 시각
3. 배포 (deploy-guardian): STATUS / 커밋 해시 / 푸시 결과

사람 조치 필요: (없으면 "없음")
```
