# ArrangAI

피아노 중심의 MusicXML 악보를 분석하여 음표를 `melody`, `bass`,
`inner`, `harmony`로 구분하고 클래식 기타 트리오·쿼르텟 파트에
배정하는 설명 가능한 MVP입니다.

이 버전의 목표는 운지와 TAB을 완성하는 것이 아니라, 편곡 작업에서 시간이
가장 많이 드는 **성부 식별과 파트 분리**를 자동화하는 것입니다.

## 현재 되는 것

- `.musicxml`, `.xml`, 압축 MusicXML인 `.mxl` 읽기
- 설치된 MuseScore CLI를 통한 `.mscz`, `.mscx` 자동 변환
- 보표·voice의 연속성과 같은 시점의 최고음/최저음을 함께 사용한 성부 추정
- 2–8개 기타 파트 배정(기본값 4)
- 실제 음역 E2–B5 밖의 음을 옥타브 이동하거나 오류로 처리
- 한국어/영어 더블링 명령
- MuseScore에서 열 수 있는 MusicXML과 판단 근거 JSON 동시 출력
- 출력 MusicXML을 다시 읽어 음표 수를 자동 검증

성부 분류와 시간축은 같은 입력에 항상 같은 결과를 내는 결정론적 코드입니다.
LLM은 이후 명령 해석과 문맥 기반 수정 제안 계층으로 연결할 수 있으며, 원본
음표의 시간축을 직접 생성하지 않도록 경계를 두었습니다.

## 빠른 실행

Python 3.11 이상만 필요하며 런타임 외부 의존성은 없습니다.

```powershell
.\arrangai.cmd inspect examples/simple_piano.musicxml
.\arrangai.cmd arrange examples/simple_piano.musicxml output/quartet.musicxml
```

`arrangai.cmd`는 일반 Python, Windows `py` 런처, Codex 번들 Python 순으로
실행 환경을 찾습니다. Python이 PATH에 있다면 `python -m arrangai ...`도
동일하게 사용할 수 있습니다.

트리오:

```powershell
.\arrangai.cmd arrange input.musicxml output/trio.musicxml --guitars 3
```

명령을 함께 적용:

```powershell
.\arrangai.cmd arrange input.musicxml output/quartet.musicxml `
  --command "First guitar의 melody를 second guitar에서 3도 doubling"
```

명시적 장·단 간격도 지원합니다.

```powershell
.\arrangai.cmd arrange input.musicxml output/quartet.musicxml `
  --command "기타 1의 멜로디를 기타 2에 장3도 위로 더블링"
```

재현성이 가장 중요한 자동화에서는 구조화 명령을 사용할 수 있습니다.

```text
double role=melody from=1 to=2 interval=diatonic:3:up
double role=bass from=4 to=3 interval=chromatic:12:up
```

출력 옆의 `*.analysis.json`에는 각 음표의 원본 트랙, 추정 역할, 신뢰도,
배정된 기타, 옥타브 이동 및 더블링 이력이 기록됩니다.

## MuseScore 파일

`.mscz`를 직접 넘기려면 MuseScore 실행 파일이 PATH에 있어야 합니다.
그렇지 않으면 MuseScore에서 `MusicXML` 또는 `압축 MusicXML (.mxl)`로
내보내는 방법이 가장 안정적입니다.

```powershell
.\arrangai.cmd arrange score.mscz --musescore "C:\...\MuseScore4.exe"
```

PDF는 먼저 MuseScore, Audiveris 같은 OMR 도구로 MusicXML로 변환해야
합니다. PDF 인식 오차와 편곡 오차를 한 단계에서 섞지 않는 것이 중요합니다.

## 알고리즘 경계

현재 배정 규칙은 다음과 같습니다.

1. 멜로디는 Guitar 1
2. 베이스는 마지막 Guitar
3. 내성·화음은 중간 Guitar에 높은 음부터 순환 배정
4. 음역 밖의 음은 기본적으로 옥타브 이동
5. 한 파트가 동시에 4음을 넘으면 JSON/터미널에 경고

아직 자동으로 해결하지 않는 항목:

- 현·프렛·왼손 포지션과 실제 운지 가능성
- 아르페지오/트레몰로 등 기타 고유 텍스처 생성
- 조성 밖 음까지 고려한 화성학적 3도 더블링
- 프레이즈, 주선율 교대, 다성부 보이스 크로싱의 고급 판별
- OMR 자체와 MuseScore 네이티브 포맷의 독자 파싱

이 항목들은 원본 음표와 자동 판단의 이력이 안정적으로 남는 현재 파이프라인
위에 순서대로 추가하는 것이 안전합니다. 구체적인 구조와 다음 단계는
[`docs/architecture.md`](docs/architecture.md)에 정리되어 있습니다.

## 테스트

```powershell
python -m unittest discover -v
```
