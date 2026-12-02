"""[C] 결과 저장 모듈 (#8)

LectureResult 를 PostgreSQL 의 lectures / slides / notes 테이블에 저장하고 다시 꺼낸다.

DB 가 없어도 결과가 사라지지 않게 (#26):
    저장: data/<video_id>/result.json 에 먼저 저장 -> 그다음 DB 저장 (DB 실패해도 파일은 남음)
    조회: DB 에서 먼저 찾고, DB 가 안 되거나 DB 에 없으면 result.json 에서 꺼냄

DB 띄우기 (Docker, 처음 한 번):
    docker run -d --name opensw-db -p 5432:5432 \
        -e POSTGRES_USER=opensw -e POSTGRES_PASSWORD=opensw -e POSTGRES_DB=opensw \
        -v opensw-pgdata:/var/lib/postgresql/data postgres:17
접속 주소는 환경변수 DATABASE_URL 로 바꿀 수 있음 (기본값은 위 컨테이너 기준)
Docker 없이 설치하는 법: README "Getting started / 시작하기" 의 PostgreSQL 항목
검증: python -m app.storage
"""
import logging
import os
import re

from common.schema import LectureResult, Note, Slide, VideoMeta, save_json
from common.schema import load_result as load_result_json

log = logging.getLogger(__name__)
DATA_DIR = "data"                     # 영상·결과 파일 폴더 (git 에 안 올라감)


class StorageUnavailable(Exception):
    """DB 에도 연결할 수 없고 result.json 백업 파일도 없을 때"""


def _backup_path(video_id: str) -> str:
    """data/<video_id>/result.json  (video_id 에 / 나 .. 같은 글자가 있으면 거절)"""
    if not re.fullmatch(r"[\w-]+", video_id or ""):
        raise KeyError(f"잘못된 강의 ID: {video_id}")
    return os.path.join(DATA_DIR, video_id, "result.json")

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://opensw:opensw@localhost:5432/opensw"
)

# 테이블 설계: 강의 1 : 슬라이드 N : 노트 N  (video_id 로 연결)
# - end 는 SQL 예약어라 start_sec / end_sec 로 이름 붙임
# - 시간은 초 단위 실수 -> DOUBLE PRECISION (REAL 은 95.3 이 95.30000305 로 바뀜)
# - 강의를 지우면 그 강의의 슬라이드·노트도 같이 지워짐 (ON DELETE CASCADE)
SCHEMA = """
CREATE TABLE IF NOT EXISTS lectures (
    video_id   TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    video_path TEXT,
    audio_path TEXT,
    duration   DOUBLE PRECISION,
    overview   TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS slides (
    video_id   TEXT NOT NULL REFERENCES lectures(video_id) ON DELETE CASCADE,
    no         INTEGER NOT NULL,
    start_sec  DOUBLE PRECISION NOT NULL,
    end_sec    DOUBLE PRECISION NOT NULL,
    image_path TEXT,
    ocr_text   TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (video_id, no)
);
CREATE TABLE IF NOT EXISTS notes (
    video_id   TEXT NOT NULL REFERENCES lectures(video_id) ON DELETE CASCADE,
    slide_no   INTEGER NOT NULL,
    transcript TEXT NOT NULL DEFAULT '',
    summary    TEXT NOT NULL DEFAULT '',
    keywords   TEXT[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (video_id, slide_no)
);
"""


def _connect():
    """DB 연결 + 테이블이 없으면 생성"""
    import psycopg  # 여기서 import: DB 안 쓰는 팀원은 psycopg 없어도 pipeline import 가능

    conn = psycopg.connect(DATABASE_URL)
    conn.execute(SCHEMA)
    conn.commit()
    return conn


def _save_db(result: LectureResult) -> None:
    """DB 에 저장 (lectures / slides / notes). 같은 video_id 를 다시 저장하면 덮어씀"""
    m = result.meta
    with _connect() as conn:  # with 블록 = 트랜잭션: 끝나면 commit, 에러 나면 전부 rollback
        conn.execute("DELETE FROM lectures WHERE video_id = %s", (m.video_id,))
        conn.execute(
            "INSERT INTO lectures (video_id, title, video_path, audio_path, duration, overview)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (m.video_id, m.title, m.video_path, m.audio_path, m.duration, result.overview),
        )
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO slides (video_id, no, start_sec, end_sec, image_path, ocr_text)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                [(m.video_id, s.no, s.start, s.end, s.image_path, s.ocr_text) for s in result.slides],
            )
            cur.executemany(
                "INSERT INTO notes (video_id, slide_no, transcript, summary, keywords)"
                " VALUES (%s, %s, %s, %s, %s)",
                [(m.video_id, n.slide_no, n.transcript, n.summary, n.keywords) for n in result.notes],
            )


def _load_db(video_id: str) -> LectureResult:
    """DB 에서 조회 -> LectureResult (DB 에 없으면 KeyError)"""
    return _load_db_with_time(video_id)[0]


def _load_db_with_time(video_id: str):
    """DB 에서 조회 -> (LectureResult, DB 에 저장된 시각 timestamp)"""
    with _connect() as conn:
        row = conn.execute(
            "SELECT video_id, title, video_path, audio_path, duration, overview, created_at"
            " FROM lectures WHERE video_id = %s", (video_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"저장된 강의 없음: {video_id}")
        slides = [Slide(*r) for r in conn.execute(
            "SELECT no, start_sec, end_sec, image_path, ocr_text"
            " FROM slides WHERE video_id = %s ORDER BY no", (video_id,))]
        notes = [Note(*r) for r in conn.execute(
            "SELECT slide_no, transcript, summary, keywords"
            " FROM notes WHERE video_id = %s ORDER BY slide_no", (video_id,))]
    return LectureResult(VideoMeta(*row[:5]), slides, notes, row[5]), row[6].timestamp()


def save_result(result: LectureResult) -> None:
    """처리 결과 저장. 입력: LectureResult  (샘플: docs/samples/contract/result.json)

    1) data/<video_id>/result.json 에 먼저 저장 -> 몇 분 걸린 처리 결과가 DB 문제로 사라지지 않음
    2) DB 에 저장. 실패해도 에러를 내지 않고 경고만 남김 (결과는 1번 파일에 있음)
    """
    path = save_json(result, _backup_path(result.meta.video_id))
    try:
        _save_db(result)
    except Exception as e:                            # psycopg 미설치, DB 꺼짐, 주소 틀림 등
        log.warning("DB 저장 실패 -> 결과는 %s 에 저장됨 (PostgreSQL·DATABASE_URL 확인): %s", path, e)


def load_result(video_id: str) -> LectureResult:
    """저장된 결과 조회 -> LectureResult

    DB 에서 먼저 찾고, DB 가 안 되거나 DB 에 없으면 data/<video_id>/result.json 에서 꺼낸다.
    (DB 가 꺼진 동안 다시 처리해서 파일이 DB 보다 최신이면 파일 쪽을 돌려줌)
    둘 다 없으면 KeyError, DB 가 안 되는데 파일도 없으면 StorageUnavailable.
    """
    path = _backup_path(video_id)
    db_error = None
    try:
        result, saved_at = _load_db_with_time(video_id)
        # DB 가 꺼진 동안 같은 강의를 다시 처리했다면 파일이 더 최신 -> 파일을 보여줌
        if os.path.exists(path) and os.path.getmtime(path) > saved_at + 1:
            return load_result_json(path)
        return result
    except KeyError:
        pass                                          # DB 는 되는데 이 강의가 없음 -> 파일 확인
    except Exception as e:                            # DB 가 안 됨 -> 파일 확인
        db_error = e
        log.warning("DB 조회 실패 -> %s 에서 찾아봄: %s", path, e)
    if os.path.exists(path):
        return load_result_json(path)
    if db_error is not None:
        raise StorageUnavailable(str(db_error)) from db_error
    raise KeyError(f"저장된 강의 없음: {video_id}")


if __name__ == "__main__":
    # 샘플 데이터 저장 -> DB 에서 다시 조회 -> 원본과 비교 (DB 가 제대로 연결됐는지 확인용)
    sample = load_result_json("docs/samples/contract/result.json")
    save_result(sample)
    print("백업 파일:", _backup_path(sample.meta.video_id))
    try:
        loaded = _load_db(sample.meta.video_id)       # 파일이 아니라 DB 에서 직접 확인
    except Exception as e:
        print("DB 연결 실패 -> 결과는 백업 파일에만 저장됨:", e)
    else:
        print("슬라이드", len(loaded.slides), "개 / 노트", len(loaded.notes), "개")
        print("원본과 동일:", loaded == sample)
