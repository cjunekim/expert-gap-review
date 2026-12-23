# AI 대화 기록 전체 내보내기(`.zip`) 안내

이 스킬은 **Gemini, ChatGPT, Claude**에서 내려받은 `.zip` 파일을 **압축 해제 없이 그대로** 읽습니다. 여러 플랫폼의 `.zip`을 함께 넣어도 플랫폼별로 독립 집계·표집하며, 내부의 이미지·오디오 등 바이너리 파일은 아예 열지 않고 건너뜁니다.

---

## 1. Gemini (Google Takeout)

1. [Google Takeout](https://takeout.google.com/) 접속 후 **모두 선택 해제** 클릭
2. **내 활동(My Activity)** 항목만 체크
3. 바로 아래 **모든 활동 데이터 포함됨** 클릭 → **모두 선택 해제** → **Gemini 앱(Gemini Apps)**만 체크 후 확인
4. **여러 형식(Multiple formats)** 클릭 → 활동 기록 형식을 **JSON**으로 변경 권장 *(기본값 HTML도 엔진이 자동 파싱하지만 JSON이 가장 정확합니다)*
5. 다음 단계 → 내보내기 생성 → 이메일 링크에서 `.zip` 다운로드
   - 용량이 커서 `takeout-...-001.zip`, `002.zip`처럼 분할되어도 모두 한꺼번에 입력하면 엔진이 자동으로 이벤트를 합치고 중복을 제거합니다.
   - **참고:** Google Takeout은 대화 스레드 ID 없이 개별 프롬프트 단위로 저장되므로, 엔진이 같은 날 30분 이내 연속 대화를 `estimated_session`으로 자동 묶고 보고서 부록에 이 한계를 명시합니다.

## 2. ChatGPT

1. ChatGPT 웹/앱 좌측 하단 프로필 → **설정(Settings)**
2. **데이터 제어(Data controls)** → **데이터 내보내기(Export data)** → **내보내기 확인**
3. 등록된 이메일로 온 링크에서 `.zip` 파일 다운로드 *(보통 수 분~수 시간 소요)*
4. 엔진은 `conversations.json`의 `mapping` 트리에서 `current_node`를 역추적해 버려진 재생성 분기를 제외하고, 대안 분기 존재 여부를 메타데이터에 기록합니다.

## 3. Claude

1. Claude 웹 좌측 하단 프로필 → **설정(Settings)**
2. **개인정보 보호(Privacy)** → **데이터 내보내기(Export data)**
3. 이메일 링크에서 `.zip` 파일 다운로드
4. 엔진은 `conversations.json`과 `projects.json`을 자동 조인해 일반 대화(`ordinary`)와 프로젝트 대화(`project`)를 분리 집계합니다.

---

## 4. `.zip` 파일이 너무 커서 웹 채팅창에 안 올라갈 때 (탈출구)

과거에 올린 이미지나 파일 때문에 `.zip` 용량이 수백 MB를 넘으면 두 가지 중 편한 방법을 쓰세요.

### 방법 1: 텍스트 파일 1개만 꺼내 올리기 (비개발자 권장)
`.zip`을 열어 대화 텍스트 파일만 빼면 보통 수 MB 수준으로 줄어듭니다.
- ChatGPT: `conversations.json`
- Claude: `conversations.json` (프로젝트 구분까지 원하면 `projects.json` 함께)
- Gemini: `My Activity/Gemini Apps/MyActivity.json` (또는 `.html`)

### 방법 2: 로컬 1줄 전처리 (`prepare`)
Python 3.9+가 설치된 PC에서 아래 한 줄을 실행하면 전체 통계 + 고정 시드 표본 텍스트만 담은 수백 KB짜리 `ices_bundle.json`이 만들어집니다. 이 파일 하나만 Gemini·ChatGPT·Claude 어느 웹 채팅창에 올려도 됩니다.

```bash
python scripts/ices_engine.py prepare my_export.zip --out ices_bundle.json --cutoff 2026-12-31 --tz Asia/Seoul --max-sample 20
```
