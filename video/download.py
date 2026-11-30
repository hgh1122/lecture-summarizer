"""[A] 영상 다운로드 모듈 (#4)

YouTube URL 하나를 받아
  1) 영상(mp4)을 내려받고
  2) 음성 인식용 오디오(16kHz mono wav)를 추출한 뒤
  3) 두 파일의 경로와 영상 정보를 VideoMeta로 묶어 반환한다.
"""
import os            # 폴더 생성, 경로 조합, 파일 존재 여부 확인
import subprocess    # 외부 프로그램(FFmpeg) 실행

import yt_dlp        # YouTube 영상 정보 조회 및 다운로드 라이브러리

from common.schema import VideoMeta   # 모듈 간 약속된 출력 형식 (common/schema.py)


def download(url: str, base_dir: str = "data") -> VideoMeta:
    """YouTube URL -> VideoMeta

    url      : 내려받을 YouTube 영상 주소
               예) "https://www.youtube.com/watch?v=abc123"
    base_dir : 결과 파일을 저장할 최상위 폴더 (기본값 "data", git에 올라가지 않음)
    반환값    : VideoMeta (영상 ID, 제목, 영상 경로, 오디오 경로, 길이)
    """

    # ① 영상 정보 조회 ------------------------------------------------------
    # yt_dlp.YoutubeDL(옵션) : 다운로드 도구 객체 생성. {"quiet": True}는 진행 로그를 숨김
    # with ... as ydl        : 블록이 끝나면 도구를 자동으로 정리(닫기)
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        # extract_info(url, download=False)
        #   -> 파일은 받지 않고 영상 정보만 딕셔너리로 반환
        #   info 예) {"id": "abc123", "title": "CNN 기초 강의", "duration": 612, ...}
        info = ydl.extract_info(url, download=False)

    # ② 저장 경로 정하기 ----------------------------------------------------
    # video_id : YouTube 영상 고유 ID. 영상마다 폴더를 따로 만드는 이름으로 사용
    #            예) "abc123"
    video_id = info["id"]

    # work_dir : 이 영상의 결과물을 모아 둘 폴더
    #            os.path.join("data", "abc123") -> "data/abc123"
    work_dir = os.path.join(base_dir, video_id)

    # os.makedirs(경로, exist_ok=True)
    #   -> 폴더를 만든다. 이미 있으면 에러 없이 넘어감 (반환값 없음)
    os.makedirs(work_dir, exist_ok=True)

    # video_path : 내려받은 영상 파일 경로 -> "data/abc123/video.mp4"
    #              다음 단계 extract_slides()(#5)의 입력으로 쓰임
    video_path = os.path.join(work_dir, "video.mp4")

    # audio_path : 추출한 오디오 파일 경로 -> "data/abc123/audio.wav"
    #              B 담당 transcribe()(#6)의 입력으로 쓰임
    audio_path = os.path.join(work_dir, "audio.wav")

    # ③ 영상 다운로드 -------------------------------------------------------
    # os.path.exists(경로) -> 파일이 있으면 True, 없으면 False
    # 이미 받은 영상이면 건너뛰어서 테스트를 반복해도 다시 받지 않음
    if not os.path.exists(video_path):
        # opts : yt-dlp 다운로드 설정
        opts = {
            # 받을 화질 규칙: 720p 이하 영상(bv*) + 오디오(ba)를 받아 합침.
            # 그런 조합이 없으면 720p 이하 단일 파일(b), 그것도 없으면 아무 최고 화질(b)
            "format": "bv*[height<=720]+ba/b[height<=720]/b",
            # 저장 파일 이름 규칙: %(ext)s 자리에 실제 확장자가 들어감 -> "data/abc123/video.mp4"
            "outtmpl": os.path.join(work_dir, "video.%(ext)s"),
            # 영상과 오디오를 합칠 때 결과 형식을 mp4로 지정
            "merge_output_format": "mp4",
            # 단일 파일이 webm 등으로 받아져도 mp4로 변환 -> video_path와 파일 이름을 항상 일치시킴
            "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
            # 진행 로그 숨김
            "quiet": True,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            # ydl.download([url]) -> 영상을 실제로 내려받아 video_path에 저장
            #                       (반환값은 성공 여부 코드라 사용하지 않음)
            ydl.download([url])

    # ④ 오디오 추출 ---------------------------------------------------------
    # 음성 인식(Whisper)이 기본으로 쓰는 16kHz, 모노 wav 형식으로 변환
    if not os.path.exists(audio_path):
        # subprocess.run([명령어 목록], ...) -> FFmpeg를 실행해 audio_path 파일을 생성
        subprocess.run(
            [
                "ffmpeg",
                "-y",              # 같은 이름 파일이 있으면 덮어쓰기
                "-i", video_path,  # 입력 파일: 방금 받은 영상
                "-vn",             # 영상 트랙 제거 (소리만 남김)
                "-ac", "1",        # 채널 수 1 = 모노
                "-ar", "16000",    # 샘플링 레이트 16000Hz = 16kHz
                audio_path,        # 출력 파일: "data/abc123/audio.wav"
            ],
            check=True,                 # FFmpeg가 실패하면 즉시 에러 발생
            stdout=subprocess.DEVNULL,  # FFmpeg 출력 로그 숨김
            stderr=subprocess.DEVNULL,  # FFmpeg 진행 로그 숨김
        )

    # ⑤ 결과 반환 -----------------------------------------------------------
    # VideoMeta(...) -> common/schema.py에 약속된 형식의 객체 생성
    # 반환 예) VideoMeta(video_id='abc123', title='CNN 기초 강의',
    #                    video_path='data/abc123/video.mp4',
    #                    audio_path='data/abc123/audio.wav', duration=612.0)
    return VideoMeta(
        video_id=video_id,                          # 영상 고유 ID
        title=info.get("title", ""),                # 영상 제목. 없으면 빈 문자열
        video_path=video_path,                      # 영상 파일 경로 -> #5 입력
        audio_path=audio_path,                      # 오디오 파일 경로 -> #6 입력
        duration=float(info.get("duration") or 0),  # 영상 길이(초). 없으면 0.0
    )