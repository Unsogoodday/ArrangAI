# ArrangAI 0.2 구조

## 파이프라인

```mermaid
flowchart LR
    A["MusicXML"] --> B["Stable source events"]
    B --> C["Voice-stream tracing"]
    C --> D["Role candidates"]
    D --> E["Arrangement IR"]
    E --> F["Stream-level assignment"]
    F --> G["Scoped commands"]
    G --> H["Validation"]
    H --> I["MusicXML + provenance JSON"]
```

- `musicxml.py`: MusicXML 시간축과 안정적 source ID
- `analyze.py`: 음표 연결 비용과 stream 단위 역할 후보
- `ir.py`: 출력 전 검사 가능한 Arrangement IR
- `arrange.py`: stream 연속성을 보존하는 기본 기타 배정
- `commands.py`: 범위가 명시된 pure-function형 수정
- `validation.py`: 원본 보존과 기타 파트 통계
- `report.py`: IR, 자동 판단, 명령 diff, validation 직렬화
- `cli.py`: inspect/analyze/arrange/validate/explain 워크플로

## Voice stream

각 onset에서 아직 끝나지 않은 stream은 제외하고, 다음 비용을 낮은 순서로
연결합니다.

- 이전 음과의 음정 거리
- 이전 음 끝과 현재 onset 사이의 간격
- 동일 part/staff/voice 여부
- 초기 역할 후보의 호환성
- tie로 연결되는 동일 pitch
- 긴 쉼표 이후 재진입

한 onset에서 한 stream에는 하나의 음만 들어갑니다. MusicXML 한 voice에
화음이 있으면 각 수평 음형이 별도 stream 후보가 됩니다. 모든 선택은 정렬된
입력과 고정 가중치를 사용하므로 결정적입니다.

초기 음표별 역할은 수직 최고·최저음과 source track 특징으로 후보 확률을
만들 때만 사용합니다. 최종 역할은 stream 전체의 duration-weighted 후보를
집계하여 정하며, 같은 stream 안에서 음표마다 역할이 바뀌지 않습니다.

## 불변 조건

- 원본 event의 onset과 duration은 수정 명령으로 바꾸지 않습니다.
- 원본 event는 안정적 `source_note_id`로 한 번만 나타나야 합니다.
- 새 event는 `generated`, `generation_type`, source reference,
  transformation을 가져야 합니다.
- 모든 pitch/part 변경은 command diff와 event history에 동시에 남습니다.
- MusicXML 직렬화 전에 내부 validation을 통과할 수 있어야 합니다.

명시적 rest의 그래픽 표기는 출력 시 재구성됩니다. 원본 event의 timing으로
침묵 구간은 보존하지만 rest 병합·분할 모양 자체는 현재 정본으로 간주하지
않으며 validation에 이를 기록합니다.

## 현재 배정과 Phase 2 경계

0.2의 배정은 비용 최적화가 아닙니다. melody stream은 Guitar 1, bass
stream은 마지막 Guitar, 나머지 stream은 평균 음역 순으로 중간 Guitar에
배정합니다. onset 단위 순환 대신 stream 단위로 배정하므로 불필요한 파트
이동은 막지만, 도약·음역 교차·밀도까지 전역 최적화하지는 않습니다.

Phase 2에서는 동일 IR 위에 다음을 추가합니다.

1. 기타별 도약, 평균 음역, crossing, polyphony, density 비용
2. 기존 onset grid만 사용하는 root reinforcement
3. 긴 쉼표·긴 음가·slur·반복을 이용한 phrase boundary 후보
4. phrase 단위 melody alternation
5. 반복 구간 ID와 반복 회차별 scope
6. 데이터 파일 기반 trio/quartet profile

## 실제 피아노곡에서 예상되는 한계

- 빠른 반복 아르페지오는 수평 성부가 아니라 화음 분산인데도 여러 stream으로
  추적될 수 있습니다.
- 페달로 지속되는 음은 MusicXML tie/voice 표기에 따라 실제 청각적 지속과
  모델의 duration이 달라질 수 있습니다.
- 교차하는 양손 음형은 pitch continuity가 비슷하면 stream identity가
  바뀔 수 있습니다.
- 반복구가 다른 보표·voice 번호로 다시 기보되면 새 stream으로 과분할될 수
  있습니다.
- 한 피아노 손의 넓은 화음을 여러 기타에 배치할 때 현재 fallback은 실제
  왼손 운지나 현 중복을 평가하지 않습니다.
- 빠른 내성은 한 기타에 4음 이하라도 연주 불가능한 도약을 만들 수 있습니다.

따라서 실제 악보 검증에서는 먼저 `inspect --voices`로 stream 과분할/오결합을
찾고, `voice_stream_id` 범위 이동으로 정정한 뒤 MusicXML을 검토하는 순서가
안전합니다.
