"""Small worker for the video workspace's isolated Python. No VLM or network."""
import json
import sys
from pathlib import Path

from rea_video.media import video_info, extract_frames
from rea_video.shots import build_track, detect_shots


def main(path, directory, limit):
    info = video_info(path)
    # build_track retains thumbnails. Use time sampling in the parent for long material.
    if not 0 < info.duration or max(info.duration * info.fps, info.nb_frames or 0) > 18000:
        raise ValueError("超出逐帧预算")
    track = build_track(path, info)
    shots = detect_shots(track)
    if not shots or shots[0].start_frame != 0 or shots[-1].end_frame != track.n:
        raise ValueError("无完整镜头序列")
    if info.duration - shots[-1].end > max(.5, 2 / info.fps):
        raise ValueError("解码不完整")
    rows = [dict(start=s.start, end=s.end, frames=[s.start_frame, s.end_frame]) for s in shots]
    # Cover every shot first, then subdivide the longest remaining intervals.
    chosen = shots if len(shots) <= limit else [
        shots[round(i * (len(shots) - 1) / (limit - 1))] for i in range(limit)]
    counts = [1] * len(chosen)
    for _ in range(limit - len(chosen)):
        i = max(range(len(chosen)), key=lambda j: chosen[j].duration / counts[j])
        if chosen[i].duration / counts[i] <= 15:
            break
        counts[i] += 1
    picks = []
    for shot, n in zip(chosen, counts):
        a, z = shot.start_frame, shot.end_frame
        for j in range(n):
            frame = a + int((z - a) * (j + .5) / n)
            picks.append((frame, shot.t(frame)))
    images = [dict(frame=f, start=t, image=f"V{i:03}.jpg")
              for i, (f, t) in enumerate(picks, 1)]
    paths = [(p["frame"], directory / p["image"]) for p in images]
    if len(extract_frames(path, paths, width=min(960, info.width))) != len(paths):
        raise ValueError("抽帧不完整")
    print(json.dumps({"shots": rows, "visual": images}, allow_nan=False))


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]))
