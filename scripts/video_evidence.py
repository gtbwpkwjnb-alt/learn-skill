"""Produce a local, time-indexed evidence pack. No summary or automatic import."""
import argparse
import hashlib
import sys
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def rea_python():
    """Only read this skill's own optional setting, never the caller's working directory."""
    value = os.environ.get("LEARN_REA_PYTHON")
    config = Path(__file__).resolve().parents[1] / ".env"
    if value is None and config.is_file():
        for line in config.read_text(encoding="utf-8-sig").splitlines():
            key, _, val = line.partition("=")
            if key.strip() == "LEARN_REA_PYTHON":
                value = val.strip().strip("'\"")
                break
    if value is None and importlib.util.find_spec("rea_video"):
        value = sys.executable
    return Path(value or "")



def sha(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def run(args, timeout=60):
    return subprocess.run(args, check=True, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout).stdout


def probe(video):
    meta = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                           "-of", "json", video]))
    streams = meta["streams"]
    picture = next((s for s in streams if s["codec_type"] == "video"
                    and not s.get("disposition", {}).get("attached_pic")), None)
    if not picture:
        return None
    duration = float(picture.get("duration") or meta["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("视频时长不可用")
    return duration, any(s["codec_type"] == "audio" for s in streams)


def timeline(video, directory, duration, warnings, limit=16):
    python = rea_python()
    if python.is_file() and duration <= 600:
        try:
            worker = Path(__file__).with_name("rea_shots.py")
            data = json.loads(run([python, "-I", "-B", "-X", "utf8", worker,
                                   video, directory, str(limit)], 240))
            if data["visual"] and data["shots"]:
                return "rea-video", data["shots"], data["visual"]
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
            warnings.append("逐帧拆片失败或超出预算 " + type(e).__name__)
    warnings.append("等时抽样，时间为请求位置，不代表镜头边界")
    images = []
    count = min(limit, max(1, math.ceil(duration / 3)))
    for i in range(count):
        t = (i + .5) * duration / count
        image = f"sample{i+1:03}.jpg"
        run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", video, "-map", "0:V:0",
             "-frames:v", "1", "-vf", "scale=min(960\\,iw):-2", "-q:v", "2", directory / image])
        if (directory / image).is_file():
            images.append(dict(start=t, image=image))
    if not images:
        raise ValueError("未提取到画面")
    return "sample", [], images


def read_srt(path):
    def seconds(t):
        h, m, s, ms = map(int, re.split(r"[:,.]", t))
        return h * 3600 + m * 60 + s + ms / 1000
    fmt = r"(\d+:\d\d:\d\d[,.]\d{3})"
    rows = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        match = re.search(fmt + r"\s*-->\s*" + fmt + r"[^\n]*\n(.+)", block, re.S)
        if not match:
            raise ValueError("字幕时间格式异常")
        a, b, text = match.groups()
        rows.append(dict(start=seconds(a), end=seconds(b), text=text.strip()))
    return rows


def timed_text(rows, duration):
    result = []
    for row in rows:
        a, b = float(row["start"]), float(row["end"])
        if not 0 <= a < b <= duration + 1 or a >= duration:
            raise ValueError("转录时间超出视频范围，请核对是否同源")
        if row["text"].strip():
            result.append(dict(id=f"A{len(result)+1:03}", start=a, end=min(duration,b),
                               text=row["text"].strip()))
    return result


def transcribe(video):
    from faster_whisper import WhisperModel
    for name in dict.fromkeys([os.getenv("LEARN_ASR_MODEL", "medium"), "base"]):
        try:
            model = WhisperModel(name, device="cpu", compute_type="int8", local_files_only=True)
        except (OSError, ValueError, RuntimeError):
            continue
        print("本地转写", Path(name).name)
        segments, _ = model.transcribe(str(video), vad_filter=True, beam_size=3)
        return [(s.start, s.end, s.text) for s in segments if s.text.strip()]
    raise RuntimeError("本机没有可用的 Whisper 权重")


def review_points(speech, duration, limit=16):
    """Ordinal mentions suggest where to look. They do not establish list membership."""
    cues = []
    for row in speech:
        match = re.search(r"第\s*([一二三四五六七八九十百零〇两\d]{1,5})\s*(名|篇|位|项|步|条|个|章|节)", row["text"])
        if match:
            cues.append((row, match[1]))
    if len({n for _, n in cues}) < 3:
        return []
    if len(cues) > limit:
        cues = [cues[round(i * (len(cues)-1) / (limit-1))] for i in range(limit)]
    last = max(0, duration - .6)
    picks = []
    for row, _ in cues:
        t = min(last, row["start"] + 2.5)
        if not picks or abs(t - picks[-1][0]) > .5:
            picks.append((t, row["id"]))
    if last - picks[-1][0] <= .5:
        picks.pop()
    picks.append((last, "end"))
    return picks


def add_review_frames(video, directory, images, speech, duration, warnings, review_at=()):
    points = review_points(speech, duration)
    points.extend((t, "manual") for t in review_at)
    for i, (t, cue) in enumerate(points, 1):
        if any(abs(item["start"] - t) <= (.01 if cue == "manual" else .4) for item in images):
            continue
        name = f"review{i:03}.jpg"
        try:
            run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", video, "-map", "0:V:0",
                 "-frames:v", "1", "-vf", "scale=min(960\\,iw):-2", "-q:v", "2", directory / name])
            if not (directory / name).is_file() or not (directory / name).stat().st_size:
                raise ValueError("empty image")
        except (OSError, ValueError, subprocess.SubprocessError):
            warnings.append(f"{cue} 附近补帧失败，请回看原片")
            continue
        images.append(dict(start=t, image=name, cue=cue))
    images.sort(key=lambda item: item["start"])


def recognize(directory, images, warnings):
    # The CLI uses installed language data only, without downloading models.
    if not shutil.which("tesseract"):
        warnings.append("缺少本地 Tesseract，按图复核")
        return
    for item in images:
        try:
            text = run(["tesseract", directory / item["image"], "stdout",
                        "-l", "chi_sim+eng", "--psm", "6"], 25)
            item["text"] = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", text).strip()
        except (OSError, subprocess.SubprocessError):
            warnings.append(f"{item['id']} OCR 失败，按图复核")


def build(video, out, captions=None, notes=(), review_at=()):
    video = Path(video).resolve(strict=True)
    duration, has_audio = probe(video) or (0, False)
    if not duration:
        raise ValueError("缺少视频流")
    if len(review_at) > 16 or any(not 0 <= t < duration for t in review_at):
        raise ValueError("指定补帧最多 16 处，秒数必须在片长内")
    out = Path(out)
    out.mkdir(exist_ok=True, parents=True)
    fingerprint = sha(video)
    warnings = list(notes)
    speech = []
    if captions:
        captions = Path(captions)
        rows = (read_srt(captions) if captions.suffix.lower() == ".srt"
                else json.loads(captions.read_text(encoding="utf-8-sig")))
        speech = timed_text(rows, duration)
    if not speech and has_audio:
        warnings.append("存在音轨但无可定位转录，不推断口播内容")
    # Never reuse picture filenames across attempts, even for the same source.
    folder = Path(tempfile.mkdtemp(prefix="evidence-", dir=out))
    mode, shots, images = timeline(video, folder, duration, warnings)
    add_review_frames(video, folder, images, speech, duration, warnings, review_at)
    for i, item in enumerate(images, 1):
        item.update(id=f"V{i:03}", text="", sha256=sha(folder / item["image"]))
    recognize(folder, images, warnings)
    if not any(i["text"] for i in images):
        warnings.append("画面未识别出文字，需要直接看图")
    # Overlap matters. A sentence can span multiple cuts.
    for shot in shots:
        a, b = shot["start"], shot["end"]
        shot["speech"] = [r["id"] for r in speech if r["start"] < b and r["end"] > a]
        shot["visual"] = [r["id"] for r in images if a <= r["start"] < b]
    if shots and any(not s["visual"] for s in shots):
        warnings.append("仅代表帧，未抽样的镜头不可据此判断画面")
    if sha(video) != fingerprint:
        raise ValueError("取证期间视频已变化")
    data = dict(schema=1, video=video.name, sha256=fingerprint, duration=duration,
                audio=has_audio, mode=mode, warnings=warnings, shots=shots,
                captions_sha256=sha(captions) if captions else None, speech=speech, visual=images)
    manifest = folder / "evidence.json"
    manifest.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    lines = [f"# {video.name} · 证据索引", "",
             f"{duration:.3f} 秒 · {mode} · {len(shots)} 镜头 · {len(images)} 张图 · {len(speech)} 段转录",
             "仅供定位。OCR、字幕和语音识别都可能有误。镜头边界不等于论点边界。", *warnings,
             "", "## 时间线", ""]
    for shot in shots:
        lines.append(f"- {shot['start']:.3f}–{shot['end']:.3f} 秒　" +
                     " ".join(shot["visual"] + shot["speech"]))
    lines.extend(["", "## 画面与 OCR 候选"])
    for item in images:
        cue = item.get("cue")
        label = f" · 约，补帧依据 {cue}" if cue else ""
        lines.extend(["", f"### {item['id']} · {item['start']:.3f} 秒{label}",
                      f"![{item['id']}]({item['image']})", "",
                      *["> " + line for line in item["text"].splitlines()]])
    lines.extend(["", "## 转录或字幕", ""])
    lines.extend(f"- {r['id']} · {r['start']:.3f}–{r['end']:.3f} 秒　{r['text']}" for r in speech)
    (folder / "证据索引.md").write_text("\n".join(lines)+"\n", encoding="utf8")
    for note in warnings:
        print("⚠", note)
    print("证据索引", manifest)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--captions", type=Path, help="同源 transcript.json 或 SRT")
    parser.add_argument("--review-at", action="append", type=float, default=[], help="按秒指定复核位置，最多 16 处")
    args = parser.parse_args()
    build(args.video, args.out, args.captions, review_at=args.review_at)
