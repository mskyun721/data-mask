# data-mask

AI 에 넘기는 파일과 프롬프트에서 개인정보·네트워크 정보를 표식으로 바꾸고, 작업 결과를 실제 값으로 되돌리는 명령줄 도구와 Claude Code hook.

- 치환은 AI 가 아닌 코드(정규식, 컬럼 머리글 규칙, 등록 낱말)가 수행
- 원본↔표식 대응은 로컬 SQLite 에만 보관, 작업이 끝나면 삭제
- 같은 값은 표기가 달라도(`010-1234-5678`, `01012345678`) 어느 파일에서나 같은 표식. 여러 파일을 합칠 때 기준으로 사용 가능

```
원본:   login ok user=홍길동 email=hong@example.com from 10.20.3.14
마스킹: login ok user=MASK_NAME_1 email=MASK_EMAIL_1 from MASK_IP_1
```

## 설치

```bash
uv tool install git+https://github.com/mskyun721/data-mask
data-mask install                              # Claude Code 사용자 설정에 hook 과 스킬 등록(변경 내용 확인 후 적용)
data-mask config work-dir add ~/work/data      # hook 이 동작할 작업 폴더 등록
data-mask doctor                               # 설치 상태 점검
```

- Python 3.11 이상 필요
- hook 은 등록한 작업 폴더 안에서 시작한 세션에서만 동작. 그 밖의 세션에는 관여하지 않음
- `data-mask install` 은 기존 hook 을 유지하고 `settings.json.data-mask.bak` 백업 생성. 제거는 `data-mask uninstall`

## 사용 흐름 (Claude Code)

작업 폴더에서 세션을 열고 평소처럼 요청.

```
a.xlsx 와 b.xlsx 를 이메일 기준으로 합쳐줘
```

| 단계 | 동작 |
|---|---|
| 양식 확인 | 처음 보는 머리글 구성이면 제출을 한 번 막고 컬럼 판정(`이름 → NAME`, `상태 → 유지`)을 표시. 같은 요청을 다시 제출하면 진행, 같은 양식은 다음부터 묻지 않음 |
| 자동 마스킹 | 프롬프트에 든 파일의 사본을 만들고 모델에는 사본 경로만 전달. 모델이 원본 경로를 쓰면 사본 경로로 교체 |
| 작업 | 모델은 표식이 든 사본으로 합치기·정리 수행 |
| 자동 복원 | 응답이 끝나면 결과 파일의 표식을 실제 값으로 되돌려 원본 폴더에 저장. 기존 파일은 덮어쓰지 않음 |
| 삭제 | 세션이 끝나면 대응표와 사본 삭제 |

- 붙여넣은 본문에 가릴 값이 있으면 전송을 막고 가린 본문을 클립보드에 넣음. 다시 붙여넣어 제출
- 그대로 보내려면 프롬프트 첫 줄에 `#nomask`
- 모델의 글 답변에 든 표식은 `data-mask unmask --clipboard` 로 복원

## 가리는 대상

| 종류 | 표식 | 찾는 방법 |
|---|---|---|
| 이름, 주소 | `MASK_NAME_n`, `MASK_ADDR_n` | 컬럼 머리글, `key=value`·JSON 키. 한 번 가린 값은 비고·메모 속에서도 가림 |
| 전화번호, 이메일, 주민등록번호 | `MASK_PHONE_n`, `MASK_EMAIL_n`, `MASK_RRN_n` | 정규식, 컬럼 머리글 |
| IP, MAC, 도메인·호스트 | `MASK_IP_n`, `MASK_MAC_n`, `MASK_HOST_n` | 정규식, 컬럼 머리글. URL 은 호스트 부분만 |
| 등록 낱말 | `MASK_TERM_n` | `data-mask dict add` 로 등록한 낱말 |
| 사용자 규칙 | `MASK_<이름>_n` | `data-mask rule add` 로 추가한 정규식·머리글 |

가릴 대상 추가.

```bash
data-mask rule add EMPNO --header 사번,직원번호 --pattern 'E\d{6}'   # 컬럼 머리글과 정규식
data-mask dict add service-a 가나상사                                 # 항상 가릴 낱말(터미널에서 직접 실행)
data-mask config exclude-domain add github.com                        # 가리지 않을 공개 도메인
```

- 내부 도메인은 접미사 `internal`, `local`, `corp`, `lan` 과 일반 최상위 도메인으로 판정
- 특정 컬럼을 가리지 않으려면 `data-mask mask <파일> --keep-col <머리글>`. 뺀 컬럼은 그대로 AI 에 전달됨
- `--mask-col`, `--keep-col`, `--header-row` 로 준 규칙은 그 양식(머리글 구성)에 저장되어 이후 자동 흐름에서도 적용

## 명령

| 명령 | 동작 |
|---|---|
| `data-mask mask <파일>... [--mask-col 머리글=종류] [--keep-col 머리글] [--header-row N] [--job 이름]` | 마스킹 사본 생성. 사본 경로, 종류별 건수, 컬럼 판정 출력 |
| `data-mask unmask <결과 파일> [--report]` | 표식을 실제 값으로 복원한 파일 생성. `--report` 는 하나로 묶인 표기 목록을 출력 옆에 저장 |
| `data-mask paste` | 클립보드 본문 마스킹 |
| `data-mask unmask --clipboard` | 클립보드의 표식 복원 |
| `data-mask status` | 작업 목록과 복원 대기 파일 |
| `data-mask finish [--job 이름] [--all]` | 작업 데이터(대응표, 사본) 삭제 |
| `data-mask rule add\|remove\|list` | 사용자 규칙 관리 |
| `data-mask dict add\|remove\|list\|clear` | 등록 낱말 관리. `list` 는 터미널에서만 값 출력 |
| `data-mask config show\|work-dir\|exclude-domain` | 설정 |
| `data-mask install\|uninstall\|doctor` | hook·스킬 설치, 제거, 점검 |

- hook 이 없는 환경(다른 CLI)에서는 `mask` → 작업 → `unmask` 순서로 수동 사용
- 마스킹 지원 형식: `.xlsx`, `.xlsm`, `.csv`, `.tsv`, `.log`, `.txt`, `.json`. 복원은 표식이 든 `.md`, `.html`, `.xml`, `.yaml` 결과도 처리
- `.xls`, `.docx`, `.pdf`, `.hwp` 같은 문서 형식은 hook 이 동작하는 세션에서 열 수 없음
- 종료 코드: 0 정상, 1 실패, 2 경고(복원 후 남은 표식 있음)

## 데이터 위치와 삭제

- `~/.data-mask/`(권한 0700): 설정, 등록 낱말, 승인한 양식, 작업별 대응표·사본·작업 공간
- 작업 데이터는 세션 종료 시 삭제. 복원에 실패한 결과가 있으면 남겨 두고 다음 세션 시작 때 안내. 24시간 동안 쓰지 않은 작업은 삭제
- 삭제된 작업의 표식은 복원할 수 없음
- 설정과 등록 낱말은 남음. 등록 낱말 삭제는 `data-mask dict clear`
- 대응표는 암호화하지 않음. 삭제는 일반 파일 삭제

## 엑셀 처리

- 사본에는 셀 값, 메모, 하이퍼링크, 서식, 시트 구조만 남김
- 수식은 계산된 값으로 대체. 계산값이 저장돼 있지 않은 수식은 빈 칸
- 제거하는 것: 문서 속성, 데이터 유효성, 조건부 서식, 머리글·바닥글, 필터 조건, 피벗, 외부 연결, 그림, 차트, 매크로
- 머리글 행은 앞 10행에서 자동 판정. 틀리면 `--header-row N`
- `.xls`, 암호 걸린 파일은 지원하지 않음

## 한계

- 값 내용에 기대는 작업(특정 지역만 추출, 이름순 정렬, 오타가 있는 값 맞추기)은 불가
- 규칙에 걸리지 않는 값(자유 서술 속의 처음 나오는 이름, 규칙에 없는 머리글의 컬럼)은 그대로 전달됨. 양식 확인 단계에서 `유지` 로 나온 컬럼 확인 필요
- 모델이 Bash 나 MCP 도구로 DB·사내 주소를 직접 조회한 결과는 가리지 않음. 조회 결과는 파일로 저장해 경로로 전달
- hook 은 협조적인 모델을 전제로 한 보호 장치. 스크립트가 경로를 동적으로 만들어 원본을 여는 경우는 막지 못함
- 코드 속 폴더 목록 함수(`glob`, `listdir` 등)는 사본 폴더 경로를 직접 적은 경우만 허용
- 머리글이 없는 파일은 첫 행이 머리글로 취급되어 가려지지 않음. `--header-row` 로 조정 불가한 경우 머리글 행을 추가해 사용
- 막힌 붙여넣기 원문은 로컬 대화 기록·입력 이력에 남을 수 있음(외부 전송은 아님)
- 채팅창에 직접 붙여넣은 이미지는 검사하지 않음
- 자동 처리는 Claude Code 기준. 클립보드는 macOS, Windows, Linux(wl-clipboard, xclip) 지원

## 개발

```bash
uv run pytest            # 단위 테스트
uv run pytest -m slow    # 5만 행 엑셀 시간 측정
```
