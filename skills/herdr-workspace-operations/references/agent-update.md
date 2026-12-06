# 에이전트별 업데이트 절차와 실측 (2026-12-06)

macOS 로컬 Herdr 서버 77펜(Claude 43, Codex 25, AGY 4, 셸·기타 5)과 원격 Windows 머신 14펜을 대상으로 실제로 돌려 본 결과다. 실제 세션 ID·경로·대화 내용은 적지 않는다.

## 공통 순서

1. 설치본 최신화: Claude 네이티브 설치는 `claude update`, Codex는 설치 방식에 맞는 업데이트(npm 전역 설치면 `npm i -g @openai/codex@<버전>`) 한 번. 실행 중인 펜은 옛 버전을 계속 쓰므로 설치만으로 끝나지 않는다.
2. 전체 펜 조사(병렬 4): `pane list` → 펜마다 `process-info`와 화면. 77펜 조사가 약 0.3초.
3. 후보마다 순차 처리: 직전 재확인 → 명령 한 번 → 결과 확인 → 다음 펜. 펜마다 결과를 JSON 한 줄로 남긴다.

## Claude

### `/restart` (기본)

- `herdr pane run <펜> /restart`.
- 실측: 같은 PID가 그대로 새 버전으로 바뀌었다(프로세스 `name` 2.1.334 → 2.1.337). `agent_session`과 실행 옵션도 유지됐다. 화면에는 `Successfully updated from <옛> to version <새>`가 찍힌다.
- 펜당 2.5~3.9초. 33펜 성공, 실패 0.
- 로컬 펜은 저장소의 `pane_refresh.py`로 자동화할 수 있다. 미리보기 `python3 pane_refresh.py`가 버전을 비교하고, `--apply`는 `/restart`를 기본으로 보낸다. `/restart`를 모르는 옛 빌드는 `--method exit`로 다시 돌린다.
- 판정: 1초 간격으로 최대 30초 동안 `process-info`의 Claude `name`이 설치 버전이 됐는지 본다. 그다음 세션 ID 동일과 빈 입력창 `❯`를 확인한다.

### 재시작 뒤 설정 경고 창

- 새 버전이 프로젝트 설정의 권한 규칙 하나를 형식 오류(`Malformed Tool(content) rule`)로 건너뛰었다. 이때 `1. Continue / 2. Fix with Claude / 3. Exit and fix manually` 창이 떴다(2펜).
- 처리: 판정을 `확인 필요`로 두고 화면을 읽는다. 기본값 `Continue`(Enter)로 넘긴 뒤 같은 세션인지 확인한다.
- 무시된 규칙은 새 버전에서 적용되지 않는다. 이 사실을 보고에 남기고, 설정 파일은 고치지 않는다.

### `/exit` + 재개 (옛 버전·Windows)

- Windows 원격의 Claude는 아직 옛 버전이었다. `/restart`를 보내자 `Unknown command: /restart`가 나왔다.
- `/exit` 뒤 Claude가 찍는 `Resume this session with:` 다음 줄(`claude --permission-mode auto --resume <ID>` 등)을 그대로 실행하면 원래 실행 옵션까지 복원된다. 세션 ID가 Herdr 값과 일치하는지 확인하고 실행한다.
- 판정: 새 PID, 같은 `agent_session`, 빈 입력창, 하단 `Auto-update failed` 사라짐.
- 원격은 herdr 호출마다 SSH 지연이 있어 펜당 약 22초가 걸렸다. 4펜 성공.

### Windows 파일 잠금

- 자동 업데이트 실패 문구는 `Auto-update failed: claude.exe in use (close other Claude …)`였다.
- npm 전역 설치에서는 실행 중인 exe가 잠겨 교체되지 않는다. 그런데 이번에는 이미 다른 경로로 설치본이 새 버전이 돼 있었다. 그래서 재개만으로 새 버전이 떴다.
- 설치본 교체가 필요하면 그 머신의 해당 에이전트 프로세스가 모두 끝난 때에만 한다.

## Codex

- 자체 재시작 명령이 없다. `/quit`(또는 `/exit`)을 보내면 셸로 돌아온다. 이때 `To continue this session, run: codex resume <ID>`가 찍힌다.
- 원래 실행 옵션은 `process-info`의 argv에서 읽는다(예: `--no-daemon`, `-s workspace-write -a never`). `--no-daemon`은 셸 함수가 붙이는 경우가 있으니 셸 설정을 확인한다. 허용 목록(`-s`, `-a`, `-m`과 긴 이름) 밖의 옵션이 있으면 건너뛴다.
- 실행: `cd <작업 폴더> && codex resume <ID> <원래 옵션>`.
- 판정: 새 codex 프로세스 argv에 같은 ID, 하단 입력창 `›`.
- 빈 입력창 판정: 하단에 기본 안내문(`› Ask Codex to do anything` 등)이 보여야 한다. 다른 에이전트가 넣어 둔 미전송 메시지(`› [wX:pY → …] …`)가 있으면 건너뛴다.
- 하단 `N background`(백그라운드 터미널)가 있으면 건너뛴다.
- 펜당 약 2.1초. 18펜 성공, 실패 0.
- Windows 원격의 Codex는 실행 중인 codex.exe 잠금 때문에 npm 교체가 실패할 수 있다. 그래서 설치본을 건드리지 않고 전부 건너뛰었다.

## AGY (Antigravity CLI)

- 하단에 `┃ … esc to dismiss` 알림이 떠 있을 때가 있다. `Esc` 한 번으로 닫고, 입력창이 빈 안내문(`> Auto mode: …` 또는 `>`)인지 확인한다.
- `/exit`를 보내면 `Resume with -c (or command below):` 다음 줄에 `agy --conversation=<ID>`가 찍힌다. 그 줄을 그대로 실행한다. 셸 별칭이 권한 옵션을 붙이는 환경이면 원래 argv와 같아진다.
- 판정: 새 agy 프로세스 argv에 같은 ID.
- 펜당 약 12초(시작이 느림). 3펜 성공, 포커스 펜 1개 건너뜀.

## 이번 결과 요약

| 머신·종류 | 펜 | 성공 | 이미 최신 | 건너뜀 |
| --- | ---: | ---: | ---: | ---: |
| macOS Claude | 43 | 33 | 5 | 5 |
| macOS Codex | 25 | 18 | – | 7 |
| macOS AGY | 4 | 3 | – | 1 |
| Windows Claude | 6 | 4 | – | 2 |
| Windows Codex | 5 | 0 | – | 5 |

건너뛴 이유는 다음과 같았다.

- 자기 펜
- 작업 중
- 포커스
- 입력창에 초안·자동완성 제안·미전송 메시지가 있음
- 백그라운드 작업
- 화면이 2~4줄이라 입력창 확인 불가
- Windows Codex 파일 잠금

## 병목과 교훈

- 처리 자체는 빨랐다. 시간 대부분은 에이전트별 종료·재개 방법과 실행 옵션 복원 방법을 그 자리에서 알아내는 데 들었다. 이 문서가 그 비용을 없애는 것이 목적이다.
- 경고 문구 기준으로 고르면 놓친다. 옛 버전인데 경고가 화면에서 밀려 안 보이는 펜이 있었다.
- 작은 펜은 매번 안전 확인이 안 된다. 사용자에게 따로 알린다.
- 과거 실패(일부 Claude만 처리, 스페이스마다 첫 펜만 처리)는 대상 목록을 `pane list` 전체에서 만들고 펜마다 결과 행을 남기면 드러난다.
