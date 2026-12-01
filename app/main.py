"""[C] 강의 노트 웹 UI (#9) — FastAPI + Jinja2

실행 (프로젝트 맨 위 폴더에서):
    uvicorn app.main:app --reload        ->  http://127.0.0.1:8000
    (또는 python -m app.main)

화면
    GET  /                      URL 입력 폼 + 처리 진행 상태
    GET  /sample                샘플 데이터(docs/samples/contract/result.json) 노트 화면
    GET  /lectures/{video_id}   저장된 강의(#8 load_result) 노트 화면
API
    POST /api/jobs              {"url": "..."} -> 처리 시작, job_id 반환
    GET  /api/jobs/{job_id}     진행 상태 조회 (화면이 몇 초마다 물어봄 = 폴링)
    GET  /files/{path}          슬라이드 이미지 (data/, docs/samples/ 아래만 허용)
    GET  /sample/docx           샘플 노트 Word 다운로드
    GET  /lectures/{video_id}/docx  저장된 강의 Word 다운로드 (#27)

1단계 메모
- 진행 상태는 서버 메모리에 보관한다. Redis + Celery(작업 큐)가 들어오면 그쪽으로 옮긴다.
- 처리는 한 번에 하나씩만 돌린다 (README: GPU 를 쓰는 단계가 동시에 돌지 않게).
"""
import logging
import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.export_docx import slide_title                # 슬라이드 제목 규칙은 Word 와 같은 함수 하나만 사용
from common.schema import LectureResult, load_result as load_result_json

ROOT = Path(__file__).resolve().parent.parent          # 프로젝트 맨 위 폴더
SAMPLE = ROOT / "docs/samples/contract/result.json"
ALLOWED_DIRS = [ROOT / "data", ROOT / "docs/samples"]   # 이미지로 내보내도 되는 폴더

app = FastAPI(title="강의 영상 요약기")
log = logging.getLogger("uvicorn.error")              # 서버 터미널에 찍히는 로그 (개발자용)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def clock(sec: float) -> str:
    """화면용 시간: 95.3 -> '1:35', 3725 -> '1:02:05' (1시간 넘을 때만 시 표시)"""
    sec = int(sec)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def minutes(sec: float) -> str:
    """강의 길이: 300 -> '5분', 30 -> '1분 미만'"""
    m = round(sec / 60)
    return f"{m}분" if m >= 1 else "1분 미만"


templates.env.filters["clock"] = clock                 # 템플릿에서 {{ 95.3 | clock }} -> 1:35
templates.env.filters["minutes"] = minutes

# ------------------------------------------------------------ 오류 안내 페이지
@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    if request.url.path.startswith(("/api/", "/files/")):          # 프로그램이 읽는 주소는 JSON 그대로
        return await http_exception_handler(request, exc)
    return templates.TemplateResponse(request, "error.html",
                                      {"code": exc.status_code, "message": exc.detail}, status_code=exc.status_code)


# ------------------------------------------------------------ 백그라운드 작업
executor = ThreadPoolExecutor(max_workers=1)           # 동시에 1개만 처리
jobs: dict[str, dict] = {}                             # job_id -> {status, message, video_id}
jobs_lock = Lock()


def _set_job(job_id: str, **fields):
    with jobs_lock:
        jobs[job_id].update(fields)


def _run_job(job_id: str, url: str):
    """실제 처리: pipeline.process_lecture (다운로드 → 슬라이드 → 음성 → 정렬 → 요약 → 저장)"""
    _set_job(job_id, status="running", message="처리 중 (다운로드 → 슬라이드 인식 → 음성 인식 → 요약 → 저장)")
    try:
        from pipeline import process_lecture           # 무거운 모듈이라 실제로 처리할 때 불러옴
        result = process_lecture(url)
        _set_job(job_id, status="done", message="완료", video_id=result.meta.video_id)
    # 화면에는 쉬운 말만, 진짜 원인은 서버 로그에 (DB 오류 안내와 같은 방식)
    except NotImplementedError as e:                   # 팀원 모듈이 아직 완성 전
        log.warning("작업 %s: 아직 구현되지 않은 단계 (%s)", job_id, e)
        _set_job(job_id, status="failed", message="아직 준비 중인 단계가 있어서 노트를 만들 수 없어요.")
    except ImportError as e:                           # 라이브러리가 설치 안 됨 (예: faster-whisper)
        log.error("작업 %s: 라이브러리 없음 → pip install -r requirements.txt 확인 (%s)", job_id, e)
        _set_job(job_id, status="failed", message="서버 설정에 문제가 있어 노트를 만들 수 없어요. 잠시 후 다시 시도해 주세요.")
    except Exception:                                  # 그 밖의 모든 오류 (다운로드 실패 등)
        log.exception("작업 %s 실패 (url=%s)", job_id, url)   # 전체 에러 내용을 로그에
        _set_job(job_id, status="failed", message="노트를 만드는 중에 문제가 생겼어요. 링크가 맞는지 확인하고 다시 시도해 주세요.")


class JobRequest(BaseModel):
    url: str


YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


def youtube_id(url: str) -> str | None:
    """유튜브 영상 링크면 영상 ID(11글자)를, 아니면 None 을 돌려준다 (#29)

    통과: https://www.youtube.com/watch?v=ID, https://youtu.be/ID, .../shorts/ID, .../live/ID, .../embed/ID
    거절: 유튜브가 아닌 주소, 재생목록만 있는 주소, 영상 ID 가 없는 주소
    """
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or (u.hostname or "").lower() not in YOUTUBE_HOSTS:
        return None
    if u.hostname == "youtu.be":                                   # youtu.be/<ID>
        vid = u.path.lstrip("/").split("/")[0]
    elif u.path == "/watch":                                       # youtube.com/watch?v=<ID>
        vid = parse_qs(u.query).get("v", [""])[0]
    else:                                                          # /shorts/<ID>, /live/<ID>, /embed/<ID>
        parts = u.path.strip("/").split("/")
        vid = parts[1] if len(parts) >= 2 and parts[0] in ("shorts", "live", "embed") else ""
    return vid if re.fullmatch(r"[\w-]{11}", vid) else None


@app.post("/api/jobs")
def create_job(req: JobRequest):
    url = req.url.strip()
    if youtube_id(url) is None:                        # 다운로드까지 가지 않고 입력 단계에서 바로 거절
        raise HTTPException(400, "유튜브 영상 링크를 넣어 주세요. (youtube.com 또는 youtu.be 주소)")
    job_id = uuid.uuid4().hex[:12]
    with jobs_lock:
        waiting = sum(j["status"] in ("queued", "running") for j in jobs.values())
        jobs[job_id] = {"status": "queued", "message": f"대기 중 (앞에 {waiting}개)", "video_id": None}
    executor.submit(_run_job, job_id, url)
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "없는 작업입니다.")
        return dict(job)


# ------------------------------------------------------------ 화면
def _view(result: LectureResult) -> list[dict]:
    """슬라이드와 노트를 slide_no 로 짝지어 템플릿에 넘길 목록으로"""
    notes = {n.slide_no: n for n in result.notes}
    rows = []
    for s in result.slides:
        n = notes.get(s.no)
        rows.append({"slide": s, "title": slide_title(s.ocr_text, s.no),
                     "transcript": n.transcript if n else "", "summary": n.summary if n else ""})
    return rows


def _render_lecture(request: Request, result: LectureResult, is_sample: bool = False):
    docx_url = "/sample/docx" if is_sample else f"/lectures/{result.meta.video_id}/docx"
    return templates.TemplateResponse(request, "lecture.html", {
        "result": result, "rows": _view(result), "is_sample": is_sample, "docx_url": docx_url,
    })


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {})


@app.get("/sample", response_class=HTMLResponse)
def sample(request: Request):
    """A·B·DB 없이도 화면을 확인할 수 있는 샘플 (이슈 #9 '샘플 데이터 렌더링 검증')"""
    return _render_lecture(request, load_result_json(str(SAMPLE)), is_sample=True)


def _load_saved(video_id: str) -> LectureResult:
    """DB(#8 저장 모듈)에서 강의를 꺼낸다. 실패 이유를 사용자가 알 수 있는 안내로 바꿔서 던짐"""
    from app.storage import StorageUnavailable, load_result
    try:
        return load_result(video_id)                  # DB -> 안 되면 data/<id>/result.json (#26)
    except KeyError:
        raise HTTPException(404, "주소가 바뀌었거나 아직 만들어지지 않은 노트예요.")
    except StorageUnavailable as e:                   # DB 도 안 되고 백업 파일도 없음
        # 진짜 원인은 서버 로그에만 남기고, 화면에는 사용자가 이해할 수 있는 말만 보여줌
        log.error("DB 연결 실패 (PostgreSQL 이 켜져 있는지, DATABASE_URL 이 맞는지 확인): %s", e)
        raise HTTPException(503, "잠깐 문제가 생겼어요. 잠시 후 다시 시도해 주세요.")


@app.get("/lectures/{video_id}", response_class=HTMLResponse)
def lecture(request: Request, video_id: str):
    return _render_lecture(request, _load_saved(video_id))


# ------------------------------------------------------------ Word 다운로드 (#27)
def _docx_response(result: LectureResult) -> FileResponse:
    """LectureResult -> Word 파일을 만들어 다운로드로 보냄 (파일은 data/<video_id>/ 아래, git 에 안 올라감)"""
    from app.export_docx import export_docx
    path = export_docx(result, str(ROOT / "data" / result.meta.video_id / "lecture_notes.docx"))
    # 받을 때 파일 이름 = 강의 제목 (파일 이름에 못 쓰는 글자 \ / : * ? " < > | 는 _ 로 바꿈)
    name = re.sub(r'[\\/:*?"<>|]', "_", result.meta.title or result.meta.video_id).strip() or "lecture_notes"
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=f"{name}.docx",
    )


@app.get("/sample/docx")
def sample_docx():
    return _docx_response(load_result_json(str(SAMPLE)))


@app.get("/lectures/{video_id}/docx")
def lecture_docx(video_id: str):
    return _docx_response(_load_saved(video_id))      # DB 오류·없는 강의는 _load_saved 가 안내 페이지로


@app.get("/files/{path:path}")
def files(path: str):
    """슬라이드 이미지 전달. ../ 같은 경로로 다른 폴더를 못 읽게 허용 폴더 안인지 확인"""
    target = (ROOT / path).resolve()
    if not any(target.is_relative_to(d.resolve()) for d in ALLOWED_DIRS) or not target.is_file():
        raise HTTPException(404, "파일이 없습니다.")
    return FileResponse(target)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
