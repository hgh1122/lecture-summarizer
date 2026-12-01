"""[B] 음성 인식 모듈 (#6)"""

import gc
import math
import os
from pathlib import Path

import ctranslate2
from faster_whisper import WhisperModel

from common.schema import Segment


# 모델 및 실행 환경 설정
MODEL_SIZE = os.getenv("WHISPER_MODEL", "auto")
DEVICE = os.getenv("WHISPER_DEVICE", "auto")
COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "auto")

_model = None
_model_config = None


def _candidate_configs():
    """현재 실행 환경에 맞는 Whisper 설정 후보를 생성한다."""

    if DEVICE not in ("auto", "cuda", "cpu"):
        raise ValueError(f"Unsupported Whisper device: {DEVICE}")

    known_compute_types = {
        "auto", "default", "int8", "int8_float32",
        "int8_float16", "int8_bfloat16", "int16",
        "float16", "bfloat16", "float32",
    }

    if COMPUTE_TYPE not in known_compute_types:
        raise ValueError(
            f"Unsupported compute type: {COMPUTE_TYPE}"
        )

    candidates = []

    def add(device, compute_type):
        size = MODEL_SIZE

        if size == "auto":
            size = "medium" if device == "cuda" else "small"

        config = (size, device, compute_type)

        if config not in candidates:
            candidates.append(config)

    # CPU가 명시된 경우 CUDA를 검사하지 않는다.
    if DEVICE == "cpu":
        add(
            "cpu",
            "int8" if COMPUTE_TYPE == "auto" else COMPUTE_TYPE,
        )
        return candidates

    # CUDA 장치 및 지원 정밀도 확인
    supported = set()

    try:
        count = ctranslate2.get_cuda_device_count()

        print(f"[STT] CUDA devices: {count}")

        if count > 0:
            supported = ctranslate2.get_supported_compute_types(
                "cuda"
            )

            print(
                "[STT] CUDA supported compute types: "
                + ", ".join(sorted(supported))
            )
        else:
            print("[STT] No CUDA device available")

    except (RuntimeError, ValueError, OSError) as exc:
        print(f"[STT] CUDA availability check failed: {exc}")
        supported = set()

    if supported:

        preferred = (
            "float16"
            if COMPUTE_TYPE == "auto"
            else COMPUTE_TYPE
        )

        for precision in dict.fromkeys((preferred, "int8")):

            if precision == "default" or precision in supported:
                add("cuda", precision)
            else:
                print(
                    f"[STT] Skipping cuda/{precision}: "
                    "unsupported compute type"
                )

    # GPU가 없거나 GPU 실행에 실패한 경우를 위한 대체 설정
    add("cpu", "int8")

    return candidates


def _clear_model():
    """사용하지 않는 Whisper 모델의 참조를 해제한다."""

    global _model, _model_config

    _model = None
    _model_config = None

    gc.collect()


def _get_model(config):
    """실행 설정이 동일하면 기존 Whisper 모델을 재사용한다."""

    global _model, _model_config

    if _model is None or _model_config != config:

        _clear_model()

        size, device, compute_type = config

        print(
            f"[STT] Loading Whisper: {size}, "
            f"device={device}, compute_type={compute_type}"
        )

        _model = WhisperModel(
            size,
            device=device,
            compute_type=compute_type,
        )

        _model_config = config

    else:
        print(f"[STT] Reusing Whisper: {config}")

    return _model


def _is_gpu_error(exc):
    """GPU 실행과 관련된 오류를 일반 입력 오류와 구분한다."""

    message = str(exc).lower()

    markers = (
        "cublas",
        "cudnn",
        "libcuda",
        "cuda error",
        "cuda failed",
        "cuda runtime",
        "cuda driver",
        "cuda device",
        "cuda initialization",
        "cuda inference",
        "cuda support",
        "not compiled with cuda",
        "out of memory",
        "no kernel image",
        "invalid device ordinal",
    )

    if any(marker in message for marker in markers):
        return True

    if "compute type" in message:
        return any(
            marker in message
            for marker in (
                "not support",
                "unsupported",
                "not efficient",
            )
        )

    return False


def transcribe(
    audio_path: str,
    language: str = "ko"
) -> list[Segment]:
    """음성 파일을 타임스탬프가 포함된 발화 구간으로 변환한다.

    입력:
        audio_path: 음성 파일 경로
        language: 음성 인식 언어

    출력:
        list[Segment]
        start, end: 초 단위 시간
        text: 인식된 발화 내용
    """

    if not Path(audio_path).is_file():
        raise FileNotFoundError(
            f"Audio file not found: {audio_path}"
        )

    # 이전 실행에서 CPU 전환에 성공했다면 재사용한다.
    if _model_config is not None and _model_config[1] == "cpu":
        candidates = [_model_config]
    else:
        candidates = _candidate_configs()

        if _model_config in candidates:
            candidates = candidates[
                candidates.index(_model_config):
            ]

    for index, config in enumerate(candidates):

        try:
            results = _transcribe_once(
                audio_path, language, config
            )

        except (RuntimeError, ValueError, OSError) as exc:

            has_next = index + 1 < len(candidates)

            if (
                config[1] != "cuda"
                or not has_next
                or not _is_gpu_error(exc)
            ):
                raise

            print(
                f"[STT] Failed: {config[1]}/{config[2]}: {exc}"
            )

        else:
            backend = getattr(_model, "model", None)
            actual_compute = getattr(
                backend, "compute_type", config[2]
            )

            print(
                f"[STT] Success: {config[0]}, "
                f"device={config[1]}, "
                f"compute_type={actual_compute}, "
                f"segments={len(results)}"
            )

            return results

        # 실패한 시도의 모델과 부분 발화 결과를 폐기한다.
        _clear_model()

        next_config = candidates[index + 1]

        print(
            f"[STT] Fallback -> {next_config[0]}, "
            f"device={next_config[1]}, "
            f"compute_type={next_config[2]}"
        )

    raise RuntimeError("All Whisper configurations failed")


def _transcribe_once(
    audio_path: str,
    language: str,
    config: tuple[str, str, str],
) -> list[Segment]:
    """하나의 실행 설정으로 전체 음성 인식을 수행한다."""

    model = _get_model(config)

    segments, info = model.transcribe(
        audio_path,
        language=language,
        vad_filter=True,
        beam_size=5,
    )

    duration = float(info.duration)
    results = []

    for seg in segments:
        text = seg.text.strip()

        if not text:
            continue

        raw_start = float(seg.start)
        raw_end = float(seg.end)

        # 실제 음성 길이 범위로 타임스탬프 보정
        start = max(0.0, raw_start)
        end = min(duration, raw_end)

        if start != raw_start or end != raw_end:
            print(
                f"[STT] Timestamp corrected: "
                f"({raw_start:.4f}, {raw_end:.4f}) -> "
                f"({start:.4f}, {end:.4f})"
            )

        if not (
            math.isfinite(raw_start)
            and math.isfinite(raw_end)
            and 0 <= start < end <= duration
        ):
            print(f"[STT] Invalid segment skipped: {seg}")
            continue

        results.append(
            Segment(
                start=start,
                end=end,
                text=text,
            )
        )

    return results
