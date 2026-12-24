# 입사지원서 자동 입력 도구

`입사지원_마스터.md`의 내용을 채용 사이트 입력칸에 연결합니다.
규칙으로 먼저 연결하고, 처음 보는 칸만 AI로 검증합니다.

빈칸만 채우며, 저장과 제출은 하지 않습니다. 화면을 확인한 뒤 직접 눌러야 합니다.

## 설치

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install playwright pytest
```

설치된 Chrome을 사용하므로 브라우저를 따로 받을 필요는 없습니다.

## 사용법

```powershell
# 마스터 파일의 오류와 빠진 항목 확인
.\.venv\Scripts\python.exe -m autowrite check

# Claude / ChatGPT 구독 로그인 확인
.\.venv\Scripts\python.exe -m autowrite ai

# 브라우저를 열고, 로그인 후 지원서 화면에서 Enter를 눌러 스캔
.\.venv\Scripts\python.exe -m autowrite scan "지원서 URL"

# 스캔한 뒤, 목록을 확인하고 y를 누르면 빈칸에 입력
.\.venv\Scripts\python.exe -m autowrite fill "지원서 URL"

# 저장된 스캔을 다시 판정 (--no-ai: 규칙만 사용)
.\.venv\Scripts\python.exe -m autowrite review data\scans\파일.json

# "확인 필요" 항목을 직접 확정
.\.venv\Scripts\python.exe -m autowrite decide data\scans\파일.json
```

여러 단계로 된 지원서는 단계마다 화면을 넘긴 뒤 Enter를 다시 누릅니다.

## 입력 원칙

성·이름이 두 칸으로 나뉜 지원서에서는 마스터의 `## 인적사항` 표에 성을 따로 적어 주세요.
예를 들어 이름이 남궁가상이면 기존 `한글 이름`은 그대로 두고 아래 행을 추가합니다.

```markdown
| 한글 성 | 남궁 | 직접 확인 |
```

두 빈칸의 안내 문구가 각각 `성`, `이름`이고 한글 성이 전체 이름의 앞부분과 일치해야 분리 입력합니다.
성이 없거나 형식이 불확실하면 직접 확인하도록 남겨 둡니다. 한 칸짜리 이름은 기존 방식대로 입력합니다.

- 이미 값이 있는 칸은 바꾸지 않습니다.
- 수상, 자격증 같은 목록에 이미 입력한 내용이 있으면 이어서 채우지 않습니다. 순서가 달라 내용이 섞일 수 있기 때문입니다.
- 넣은 값을 다시 읽어 비교하고, 사이트가 받아들이지 않으면 비워 둡니다.
- 학교·주소 검색, 첨부파일, 동의 항목, 칸 추가는 직접 해야 합니다.

## AI 검증

- VSCode 확장에 포함된 Claude Code와 Codex를 구독 로그인 상태로 실행합니다. API 키는 쓰지 않습니다.
- `config.toml`의 `mode`로 방식을 고릅니다.
  - `fallback`: Claude를 쓰고, 실패하거나 한도에 걸리면 ChatGPT로 전환
  - `both`: 둘 다 호출하고 답이 다르면 "확인 필요"로 분류
- 라벨, 섹션 제목, 선택지만 보냅니다. 마스터 파일의 값은 보내지 않습니다.
- 검증한 칸은 저장해 두고 다시 묻지 않습니다.

## 판정 기준

| 상태 | 뜻 |
|---|---|
| 입력 가능 | 규칙과 AI가 일치, AI가 찾음, 직접 확정, 또는 AI 없이 규칙이 확신 |
| 확인 필요 | 의견이 다르거나, 맞는 항목을 못 찾거나, 원문이 글자 수 제한을 넘음 |
| 데이터 없음 | 마스터 파일에 값이 없음 |
| 이미 입력됨 | 사이트에 값이 있어 건드리지 않음 |
| 대상 아님 | 자기소개서, 동의 항목, 첨부파일, 마스터에 없는 종류(봉사활동, 경력 등) |

## 개인정보

`data/`에는 로그인 정보가 든 브라우저 프로필, 스캔, 값이 포함된 리포트가 저장됩니다.
이 폴더와 마스터 파일은 `.gitignore`에 들어 있습니다. 다른 사람에게 폴더째 보내지 마세요.

## 테스트

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```
