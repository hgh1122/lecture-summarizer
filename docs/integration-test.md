# 1단계 통합 테스트 결과 (#10)

> 실제 YouTube 강의로 전체 파이프라인을 처음부터 끝까지 실행했습니다. **실행은 성공**했고, 그 과정에서 찾은 문제 6가지를 담당자별 개선 과제로 정리했습니다.

**Contents**
- [테스트 개요](#테스트-개요)
- [결과 요약](#결과-요약)
- [발견한 문제](#발견한-문제)
- [실제 오류 메시지](#실제-오류-메시지)
- [다른 PC에서 실행할 때 (임시 설정)](#다른-pc에서-실행할-때-임시-설정)
- [정리](#정리)

---

## 테스트 개요

| 항목 | 내용 |
|---|---|
| 날짜 | 2026-11-30 |
| 기준 코드 | `main` `d20e9f0` (PR #23 Merge 이후) |
| 환경 | Windows PC 2대 (NVIDIA GPU), Python 3.11, `.venv` |
| 테스트 영상 | [딥러닝 CNN, 개념만 이해하기](https://www.youtube.com/watch?v=9Cu2UfNO-gw) |
| 실행 방법 | `python pipeline.py "<URL>"` / 웹 `uvicorn app.main:app --reload` |

## 결과 요약

```text
[STT] Loading Whisper: small, device=cpu, compute_type=int8
딥러닝 CNN, 개념만 이해하기: slides=44 notes=44
```

| 단계 | 담당 | 결과 |
|---|---|---|
| 영상 다운로드 (#4) | A | ✅ |
| 슬라이드 추출 + OCR (#5) | A | ✅ 44장 |
| 음성 인식 (#6) | B | ✅ CPU 설정으로 통과 (문제 1) |
| 슬라이드–음성 정렬 (#7) | B | ✅ 노트 44개 |
| 요약 | B | ⏸ 2단계 예정 (현재 빈칸) |
| DB 저장 (#8) | C | ✅ PostgreSQL 설치 후 통과 (문제 2) |
| 웹 노트 화면 (#9) | C | ✅ `/lectures/9Cu2UfNO-gw` 정상 표시 |

모듈 계약(`common/schema.py`) 덕분에 서로 다른 사람이 만든 모듈들이 **형식 충돌 없이 한 번에 연결**됐습니다. 발견한 문제는 모두 코드 형식이 아니라 **실행 환경**(GPU, DB, 설치)과 **사용성**에서 나왔습니다.

## 발견한 문제

| # | 문제 | 원인 | 개선 방향 | 담당 | 이슈 |
|---|---|---|---|---|---|
| 1 | 음성 인식이 GPU 오류로 멈춤 | GPU가 있으면 무조건 `cuda + float16`으로 실행. CUDA 라이브러리 없음 / float16 미지원 GPU | 실패하면 `cuda+int8` → `cpu+int8` 순서로 자동 전환 | B | #25 |
| 2 | DB가 없으면 긴 처리 결과가 사라짐 | 저장이 마지막 단계이고 실패 시 대체 저장이 없음. PC에 Docker·`psycopg` 없음 | DB 저장 실패 시 `data/<영상id>/result.json`으로 먼저 저장, README에 Docker 없이 설치하는 법 추가 | C | #26 |
| 3 | 웹에서 Word를 내려받을 수 없음 | `export_docx()` 함수는 있지만 웹 주소·버튼이 없음 | `/lectures/{video_id}/docx` 주소와 강의 페이지 버튼 추가 | C | #27 |
| 4 | 터미널로 만든 노트가 "최근에 만든 노트"에 안 보임 | 목록을 DB가 아닌 브라우저 기록에만 저장 | `storage.py`에 `list_results()` 추가, DB 목록으로 표시 | C | #28 |
| 5 | 유튜브가 아닌 주소도 처리가 시작됨 | 입력칸에서 주소를 검사하지 않고 다운로드 단계에서야 실패 | `youtube.com` / `youtu.be`가 아니면 입력 단계에서 바로 안내 | C | #29 |
| 6 | 같은 슬라이드가 여러 장으로 나뉨 (약 7분 영상에 44장) | 애니메이션으로 내용이 추가될 때마다 화면 전환으로 감지 | 연속된 슬라이드의 OCR 제목이 같으면 한 장으로 합치기 (180초 테스트 기준 14장 → 6장) | A | #30 |

## 실제 오류 메시지

| # | 위치 | 메시지 |
|---|---|---|
| 1 | PC 2, `speech/stt.py` | `RuntimeError: Library cublas64_12.dll is not found or cannot be loaded` |
| 1 | PC 1, `speech/stt.py` | `ValueError: Requested float16 compute type, but the target device or backend do not support efficient float16 computation.` |
| 2 | PC 1, `app/storage.py` | `ModuleNotFoundError: No module named 'psycopg'` (음성 인식까지 끝난 뒤 발생) |
| 2 | PC 1 | `docker : 'docker' 용어가 cmdlet ... 인식되지 않습니다` |
| 5 | 웹, `video/download.py` | `yt_dlp.utils.DownloadError: ERROR: Unsupported URL: http://127.0.0.1:8000/lectures/9Cu2UfNO-gw` |

실행을 막지는 않는 경고도 있었습니다. Deno가 PATH에 없을 때 나오는 `No supported JavaScript runtime`과, GPU를 쓰지 않는다는 안내인 `pin_memory` 경고입니다.

## 다른 PC에서 실행할 때 (임시 설정)

문제 1·2가 고쳐지기 전까지는 아래 설정으로 실행할 수 있습니다.

**음성 인식을 CPU로 실행** (한 번 실행하면 새 터미널부터 계속 적용)

```powershell
setx WHISPER_DEVICE cpu
setx WHISPER_COMPUTE_TYPE int8
setx WHISPER_MODEL small
```

**Docker 없이 PostgreSQL 설치** (Windows 서비스로 자동 실행)

```powershell
winget install -e --id PostgreSQL.PostgreSQL.17 --override "--mode unattended --unattendedmodeui none --superpassword opensw --serverport 5432"
$env:PGPASSWORD="opensw"
$psql = "C:\Program Files\PostgreSQL\17\bin\psql.exe"
& $psql -U postgres -c "CREATE USER opensw WITH PASSWORD 'opensw';"
& $psql -U postgres -c "CREATE DATABASE opensw OWNER opensw;"
python -m app.storage   # "원본과 동일: True" 가 나오면 OK
```

## 정리

1. 모듈 단위로 따로 개발하고 테스트했고, 통합할 때 형식 문제 없이 연결됐습니다.
2. 실제 실행으로만 드러나는 환경·사용성 문제를 찾았습니다.
3. 문제마다 원인과 담당을 정해 **이슈 → 브랜치 → PR → 리뷰** 순서로 처리합니다 (#25 ~ #30).
