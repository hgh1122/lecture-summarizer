"""[B] 슬라이드–음성 정렬 모듈 (#7)"""

from common.schema import Note, Segment, Slide


def align(
    slides: list[Slide],
    segments: list[Segment]
) -> list[Note]:
    """발화 구간을 중심 시각 기준으로 슬라이드에 배정한다."""

    # 슬라이드별 발화 저장 공간
    transcripts = [[] for _ in slides]

    # 발화를 시간순으로 정렬
    sorted_segments = sorted(
        segments,
        key=lambda seg: (seg.start, seg.end),
    )

    unmatched_count = 0

    for segment in sorted_segments:
        text = segment.text.strip()

        if not text:
            continue

        # 발화 중심 시각 계산
        center = (segment.start + segment.end) / 2

        # 해당 시간의 슬라이드에 발화 배정
        for index, slide in enumerate(slides):
            if slide.start <= center < slide.end:
                transcripts[index].append(text)
                break
        else:
            unmatched_count += 1

    # 슬라이드별 발화 내용 병합
    notes = [
        Note(
            slide_no=slide.no,
            transcript=" ".join(transcripts[index]),
        )
        for index, slide in enumerate(slides)
    ]

    if unmatched_count:
        print(
            f"[ALIGN] Unmatched segments: {unmatched_count}"
        )

    return notes
