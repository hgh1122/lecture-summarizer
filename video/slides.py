"""[A] 슬라이드 추출 모듈 (#5)

강의 영상(mp4) 하나를 받아
  1) 슬라이드가 바뀌는 구간을 찾고          (PySceneDetect)
  2) 구간마다 대표 화면 한 장을 캡처하고      (OpenCV)
  3) 캡처한 화면의 글자를 읽어서             (EasyOCR)
  4) list[Slide] 로 반환한다.

빠른 테스트 (앞 3분만):
    python -m video.slides data/<영상ID>/video.mp4 180
"""
import os

import cv2                                            # 영상 프레임 읽기, 이미지 저장
from scenedetect import ContentDetector, detect       # 장면(슬라이드) 전환 감지

from common.schema import Slide                       # 출력 형식 (common/schema.py)

# 감지 기준값 ------------------------------------------------------------------
# WEIGHTS       : 화면 변화를 잴 때 어떤 성분을 볼지 정하는 가중치
#                 슬라이드는 대부분 흰 배경이라 색(hue, sat)은 거의 안 바뀌고 글자·도형만 바뀐다.
#                 그래서 밝기(lum)와 윤곽선(edges)만 보도록 설정한다.
#                 (기본 설정인 색 위주 비교로는 슬라이드 전환 값이 1~2 정도라 거의 감지되지 않음)
WEIGHTS = ContentDetector.Components(delta_hue=0.0, delta_sat=0.0, delta_lum=1.0, delta_edges=1.0)
# THRESHOLD     : 위 기준으로 잰 앞뒤 프레임 차이가 이 값을 넘으면 "화면이 바뀌었다"고 판단
#                 슬라이드 전환은 약 7, 압축 잡음은 0.3 이하 -> 3.0 이 안전한 경계
#                 값이 작을수록 민감 (작은 변화도 전환으로 잡음), 클수록 둔감
THRESHOLD = 3.0
# MIN_SLIDE_SEC : 이보다 짧게 떠 있던 구간은 애니메이션·깜빡임으로 보고 앞 슬라이드에 합침
MIN_SLIDE_SEC = 3.0

# EasyOCR 모델 객체 (처음 한 번만 만들고 재사용 -> 로딩에 수 초~수십 초 걸리기 때문)
_reader = None


def _get_reader():
    """EasyOCR Reader 를 최초 1회만 생성해서 돌려준다.

    반환값: easyocr.Reader 객체 (한국어 + 영어 인식, GPU 있으면 자동 사용)
    """
    global _reader
    if _reader is None:
        import easyocr                                # 무거운 라이브러리라 실제로 쓸 때 불러옴
        _reader = easyocr.Reader(["ko", "en"])        # 첫 실행 시 인식 모델 다운로드
    return _reader


def _video_info(video_path: str) -> tuple[float, float]:
    """영상의 FPS 와 전체 길이(초)를 구한다.

    반환값: (fps, duration)  예) (30.0, 1927.0)
    """
    cap = cv2.VideoCapture(video_path)                # 영상 파일 열기
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0           # 초당 프레임 수 (못 읽으면 30으로 가정)
    frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)        # 전체 프레임 수
    cap.release()                                     # 파일 닫기
    return fps, frames / fps


def _sec(tc) -> float:
    """PySceneDetect 시간 객체(FrameTimecode) -> 초(float)

    0.7 버전은 .seconds 속성, 0.6 버전은 get_seconds() 함수를 쓴다.
    """
    return float(tc.seconds) if hasattr(tc, "seconds") else float(tc.get_seconds())


def _detect_ranges(video_path: str, end_time: float | None) -> list[tuple[float, float]]:
    """슬라이드가 떠 있던 구간 목록을 구한다.

    반환값: [(시작초, 끝초), ...]  예) [(0.0, 95.3), (95.3, 210.0), ...]
    """
    fps, duration = _video_info(video_path)
    if end_time is not None:                          # 테스트용: 앞부분만 처리
        duration = min(duration, end_time)

    # detect(...) -> [(시작 FrameTimecode, 끝 FrameTimecode), ...]
    # min_scene_len : 프레임 수 단위. MIN_SLIDE_SEC 초보다 짧은 장면은 만들지 않음
    scenes = detect(
        video_path,
        ContentDetector(
            threshold=THRESHOLD,
            min_scene_len=int(fps * MIN_SLIDE_SEC),
            weights=WEIGHTS,
        ),
        end_time=end_time,
    )

    # FrameTimecode -> 초(float) 로 변환
    ranges = [(_sec(s), _sec(e)) for s, e in scenes]

    # 전환이 한 번도 없으면 영상 전체를 슬라이드 1장으로 본다
    if not ranges:
        ranges = [(0.0, duration)]

    # 너무 짧은 구간은 앞 구간에 합친다 (detect 가 놓친 짧은 깜빡임 대비)
    merged: list[tuple[float, float]] = []
    for start, end in ranges:
        if merged and end - start < MIN_SLIDE_SEC:
            merged[-1] = (merged[-1][0], end)         # 앞 구간의 끝을 늘림
        else:
            merged.append((start, end))
    return merged


def _capture(video_path: str, ranges: list[tuple[float, float]], out_dir: str) -> list[str]:
    """구간마다 가운데 시점의 화면을 png 로 저장한다.

    반환값: 저장한 이미지 경로 목록  예) ["data/abc/slides/001.png", ...]
    """
    os.makedirs(out_dir, exist_ok=True)
    cap = cv2.VideoCapture(video_path)
    paths = []
    for i, (start, end) in enumerate(ranges, 1):      # i : 1부터 시작하는 슬라이드 번호
        mid = (start + end) / 2                       # 구간 가운데 시각 (전환 직후 잔상을 피함)
        cap.set(cv2.CAP_PROP_POS_MSEC, mid * 1000)    # 그 시각으로 이동 (밀리초 단위)
        ok, frame = cap.read()                        # ok: 읽기 성공 여부, frame: 이미지 배열
        path = f"{out_dir}/{i:03d}.png"               # 001.png, 002.png ... (정렬 순서 = 시간 순서)
        if ok:
            cv2.imwrite(path, frame)                  # 이미지 파일로 저장
        paths.append(path)
    cap.release()
    return paths


def _read_text(image_path: str) -> str:
    """이미지 속 글자를 위에서 아래 순서로 읽는다.

    반환값: 줄바꿈으로 이은 문자열  예) "합성곱 연산\\n필터(커널)를 밀며 곱·합"
            이미지가 없으면 빈 문자열
    """
    if not os.path.exists(image_path):
        return ""
    # readtext(..., detail=0) -> 좌표 없이 글자만 담은 리스트
    # paragraph=True          -> 가까운 글자를 문단 단위로 묶음
    lines = _get_reader().readtext(image_path, detail=0, paragraph=True)
    return "\n".join(line.strip() for line in lines if line.strip())


def extract_slides(
    video_path: str,
    out_dir: str | None = None,
    end_time: float | None = None,
) -> list[Slide]:
    """영상 -> 슬라이드 전환 구간 검출 + 키프레임 캡처 + OCR

    입력:  video_path  다운로드된 mp4 경로  예) "data/abc123/video.mp4"
           out_dir     캡처 이미지 저장 폴더 (기본: 영상 옆 slides/)
           end_time    테스트용. 앞에서부터 이 초까지만 처리 (None 이면 전체)
    출력:  list[Slide] (no 1부터, start/end 초 단위, image_path, ocr_text)
    샘플:  docs/samples/contract/slides.json
    """
    if not os.path.isfile(video_path):
        raise FileNotFoundError(f"영상 파일이 없습니다: {video_path}")

    # out_dir 기본값: "data/abc123/video.mp4" -> "data/abc123/slides"
    if out_dir is None:
        out_dir = os.path.join(os.path.dirname(video_path), "slides")
    out_dir = out_dir.replace("\\", "/")              # Windows 에서도 / 로 통일

    ranges = _detect_ranges(video_path, end_time)     # [(시작, 끝), ...]
    images = _capture(video_path, ranges, out_dir)    # ["…/001.png", ...]

    slides = []
    for no, ((start, end), image_path) in enumerate(zip(ranges, images), 1):
        slides.append(Slide(
            no=no,                                    # 슬라이드 번호 (1부터)
            start=round(start, 2),                    # 나타난 시각 (초)
            end=round(end, 2),                        # 사라진 시각 (초)
            image_path=image_path,                    # 캡처 이미지 경로
            ocr_text=_read_text(image_path),          # 슬라이드 글자
        ))
    return slides


if __name__ == "__main__":
    # 사용법: python -m video.slides <영상경로> [처리할 초]
    import sys

    from common.schema import save_json

    video = sys.argv[1]
    limit = float(sys.argv[2]) if len(sys.argv) > 2 else None
    result = extract_slides(video, end_time=limit)
    for s in result:
        first = s.ocr_text.split("\n")[0] if s.ocr_text else "(글자 없음)"
        print(f"{s.no:3d}  {s.start:7.1f} ~ {s.end:7.1f}s  {first[:40]}")
    out = save_json(result, os.path.join(os.path.dirname(video), "slides.json"))
    print(f"슬라이드 {len(result)}장 -> {out}")
