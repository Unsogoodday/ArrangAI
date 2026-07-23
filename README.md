# ArrangAI

피아노 MusicXML의 연속 성부를 추적하고 클래식 기타 트리오·쿼르텟용
Arrangement IR과 MusicXML을 만드는 설명 가능한 편곡 도구입니다.

현재 범위는 **성부 추적, 파트 배정, 범위 기반 수정, 원본 보존 검증**입니다.
운지, TAB, 기타 관용적 텍스처, 고급 화성 분석은 아직 생성하지 않습니다.

## Phase 1 기능

- `.musicxml`, `.xml`, `.mxl` 입력과 MuseScore CLI 기반 `.mscz/.mscx` 변환
- `part + staff + voice`, 음정 거리, 리듬 간격, tie, 수직 위치를 이용한
  연속 `voice_stream`
- 보표가 바뀌어도 이어지는 성부 추적과 stream 단위 역할 안정화
- 각 stream의 `melody/bass/inner/harmony` 후보 확률
- 안정적 source note ID와 유리수 onset/duration
- JSON 직렬화 가능한 Arrangement IR
- stream 연속성을 보존하는 트리오·쿼르텟 기본 배정
- 마디 범위와 stream을 선택하는 `assign/move/double/transpose`
- 중복 명령 방지, 음표별 transformation history, 명령별 diff
- 원본 누락·중복·시간축·tie, 음역·동시음·voice crossing·파트 이동 검증
- MusicXML과 설명 가능한 `*.analysis.json` sidecar 출력

같은 입력과 설정에는 같은 stream ID, IR, MusicXML이 생성됩니다. LLM은
시간축을 만들지 않고 이후 자연어를 구조화 명령으로 변환하는 계층에만
연결할 수 있습니다.

## 빠른 실행

Python 3.11 이상이 필요합니다. Windows에서는 실행 정책 변경 없이
`arrangai.cmd`가 일반 Python, `py` 런처, Codex 번들 Python 순으로 찾습니다.

```powershell
.\arrangai.cmd inspect examples/voice_streams.musicxml --voices
.\arrangai.cmd analyze examples/voice_streams.musicxml output/analysis.json
.\arrangai.cmd arrange examples/voice_streams.musicxml output/trio.musicxml --guitars 3
```

## 수정 명령

구조화 명령이 정본입니다.

```text
assign role=melody to=1 measures=1-16
move role=inner from=2 to=3 measures=17-24
move voice_stream=voice_03 from=1 to=2 measures=9-20
double role=bass from=4 to=3 interval=chromatic:12:up measures=1-32
transpose guitar=4 interval=chromatic:12:down measures=all
```

한 명령은 `--command`로, 여러 명령은 UTF-8 파일로 적용합니다.

```powershell
.\arrangai.cmd arrange input.musicxml output/trio.musicxml `
  --guitars 3 `
  --command-file commands.txt
```

빈 줄과 `#`, `//` 주석은 무시합니다. 동일한 구조화 명령을 다시 실행하면
생성 음을 중복하지 않고 `duplicate_command_skipped` 이력을 남깁니다.

규칙 기반 자연어 계층은 명확한 형태만 처리합니다.

```text
17마디부터 24마디까지 melody를 Guitar 1에서 Guitar 2로 넘겨
voice_03을 9–20마디에서 Guitar 2로 이동
전체 곡에서 Guitar 4의 bass를 한 옥타브 내려
First guitar의 melody를 second guitar에서 3도 doubling
```

`후반부`처럼 경계가 모호하거나 아직 구현하지 않은 근음·교대 명령은
추측하지 않고 오류를 반환합니다.

## 분석·검증·설명

```powershell
.\arrangai.cmd inspect input.musicxml --voices
.\arrangai.cmd analyze input.musicxml output/analysis.json
.\arrangai.cmd validate output/trio.musicxml --against input.musicxml
.\arrangai.cmd explain output/trio.analysis.json --measure 12
```

MusicXML 자체에는 source ID와 명령 diff가 완전히 남지 않으므로
`*.analysis.json`이 provenance의 정본입니다. `validate`는 sidecar를 함께
찾으며, sidecar가 없으면 onset/duration grid 수준까지만 검증합니다.

## IR과 자동 판단 기록

`arrangement_ir.measures[].events[]`에는 다음이 들어갑니다.

- source note ID와 `voice_stream_id`
- 마디 내 onset, 절대 onset, duration
- 원본/최종 pitch
- 역할과 후보 확률
- 배정 기타, 이유, 점수
- 생성 여부와 transformation history

`command_history[]`에는 원문, 파싱 결과, 영향받은 event 수, event별 전후
diff, 경고가 순서대로 기록됩니다.

## MuseScore와 PDF

`.mscz`를 직접 넘기려면 MuseScore 실행 파일이 PATH에 있거나
`--musescore "C:\...\MuseScore4.exe"`를 지정해야 합니다. 가장 안정적인
경로는 MuseScore에서 MusicXML 또는 `.mxl`로 내보내는 것입니다.

PDF는 MuseScore 또는 Audiveris 같은 OMR 도구로 MusicXML로 바꾼 뒤
입력해야 합니다. OMR 오류와 편곡 판단은 서로 다른 단계로 유지합니다.

## 아직 구현하지 않은 Phase 2+

- 기타별 도약·교차·밀도를 함께 최적화하는 전체 비용 함수
- root reinforcement와 chord symbol 화성 분석
- phrase boundary 및 프레이즈별 melody 교대
- 반복 구간 ID와 반복 회차별 scope
- 트리오·쿼르텟 설정 프로필
- 현·프렛·포지션·운지와 TAB
- 아르페지오·트레몰로 등 기타 고유 텍스처
- 외부 LLM 자연어 계층

구조와 알려진 한계는 [`docs/architecture.md`](docs/architecture.md)에
정리되어 있습니다.

## 테스트

```powershell
python -m unittest discover -v
```

fixture는 명확한 좌우 성부, 한 보표의 두 voice, 보표를 이동하는 melody,
voice crossing, 지속 bass와 움직이는 inner, 화음, 기타 음역 상·하한,
마디 범위 명령, 중복 명령을 포함합니다.
