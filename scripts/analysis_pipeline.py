"""Pure helpers for evidence-first Map-Reduce-Verify analysis."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from typing import Any


class JsonPayloadError(ValueError):
    """Raised when a model response does not contain the expected JSON value."""


def split_transcript(text: str, *, max_chars: int = 6000) -> list[str]:
    """Split a transcript at paragraph/sentence boundaries without dropping text."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    paragraphs = [item.strip() for item in re.split(r"\n{2,}", text) if item.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_size = 0

    def flush() -> None:
        nonlocal current, current_size
        if current:
            chunks.append("\n\n".join(current))
            current = []
            current_size = 0

    for paragraph in paragraphs:
        if len(paragraph) > max_chars:
            flush()
            sentences = [part.strip() for part in re.split(r"(?<=[。！？.!?])\s*", paragraph) if part.strip()]
            fragment = ""
            for sentence in sentences:
                if fragment and len(fragment) + 1 + len(sentence) > max_chars:
                    chunks.append(fragment)
                    fragment = sentence
                elif not fragment and len(sentence) > max_chars:
                    for start in range(0, len(sentence), max_chars):
                        chunks.append(sentence[start:start + max_chars])
                else:
                    fragment = f"{fragment} {sentence}".strip()
            if fragment:
                chunks.append(fragment)
            continue

        separator = 2 if current else 0
        if current and current_size + separator + len(paragraph) > max_chars:
            flush()
        current.append(paragraph)
        current_size += separator + len(paragraph)
    flush()
    return chunks


def parse_json_payload(raw: str, expected_type: type) -> Any:
    """Extract the first valid JSON object/array from a model response."""
    decoder = json.JSONDecoder()
    text = (raw or "").strip().replace("```json", "").replace("```", "")
    for index, char in enumerate(text):
        if char not in "[{":
            continue
        try:
            value, _ = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, expected_type):
            return value
    raise JsonPayloadError(f"未找到 {expected_type.__name__} JSON")


def validate_ranking(ranking):
    """Check coverage against the host's declared count, not inferred ASR numbers."""
    total, items = ranking.get("total"), ranking.get("items")
    if type(total) is not int or total <= 0 or not isinstance(items, list) or len(items) != total:
        raise ValueError("榜单声明数量与条目数不符，逐项检查，不能补造内容")
    seen = set()
    for item in items:
        rank, status = item.get("rank"), item.get("status")
        if type(rank) is not int or not 1 <= rank <= total or rank in seen:
            raise ValueError("名次重复或越界")
        seen.add(rank)
        title = item.get("title", "").strip()
        if status not in ("named", "open", "uncertain") or (status == "named") != bool(title):
            raise ValueError("明确公布的条目须有标题，留白或待核项不得填入标题")
        if not item.get("text", "").strip():
            raise ValueError("缺少入选理由、留白说明或待核原因")
    return items


def bind_evidence(payload, manifest):
    """Resolve each selected quote within its own segment. Never trust submitted times."""
    from pathlib import Path
    import hashlib
    verified = deepcopy(payload)
    path = Path(manifest)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if data.get("schema") != 1:
        raise ValueError("不支持的视频证据格式")
    lookup = {}
    for key, prefix in (("speech", "A"), ("visual", "V")):
        for row in data[key]:
            rid = row["id"]
            if rid in lookup or not re.fullmatch(prefix + r"\d+", rid):
                raise ValueError("证据编号异常")
            lookup[rid] = row
    if not (verified.get("central_thesis") or {}).get("text") and not verified.get("core_points") and not verified.get("ranking"):
        raise ValueError("需要有依据的主旨或核心要点")
    fields = list(verified.items())
    if verified.get("ranking"):
        # Each optional rationale must pass the same fragment checks as the title.
        reasons = [r["support"] for r in verified["ranking"] if "support" in r]
        if any(not isinstance(r, dict) for r in reasons):
            raise ValueError("榜单理由证据格式有误")
        fields.append(("ranking_support", reasons))
    for field, values in fields:
        if not values:
            continue
        for item in ([values] if field == "central_thesis" else values):
            rid = item.get("evidence_id", "")
            row = lookup.get(rid)
            quote = _normalize_evidence(item.get("evidence") or "")
            observed = bool(item.get("frame_sha256"))
            if not row or not quote or (not observed and quote not in _normalize_evidence(row["text"])):
                raise ValueError(f"{field} 的引文与指定证据 {rid} 不符")
            visual = rid.startswith("V")
            if observed and (not visual or item["frame_sha256"] != row["sha256"]):
                raise ValueError(f"{rid} 读图记录没有绑定正确的原图")
            if visual:
                frame = (path.parent / row["image"]).resolve()
                if frame.parent != path.parent.resolve() or frame.suffix.lower() != ".jpg":
                    raise ValueError("关键帧路径异常")
                if hashlib.sha256(frame.read_bytes()).hexdigest() != row["sha256"]:
                    raise ValueError(f"{rid} 关键帧已变化")
                if item.get("reviewed") is not True:
                    raise ValueError(f"{rid} 需先查看原图，不能直接引用 OCR")
            t = float(row["start"])
            if not 0 <= t < data["duration"]:
                raise ValueError("时间越界")
            minutes, ms = divmod(round(t * 1000), 60000)
            time = f"{minutes:02}:{ms / 1000:06.3f}"
            if visual and (data["mode"] == "sample" or row.get("cue")):
                time = "约" + time
            kind = "读图记录" if observed else "画面 OCR" if visual else "转录/字幕"
            item["time"] = item["timestamp"] = time
            inline = f" · {time}" if field in {"deep_thinking", "glossary", "flashcards"} else ""
            item["evidence"] = f"〔{kind} {rid}{inline}〕{item['evidence']}"
    return verified, data


def _normalize_evidence(value: str) -> str:
    return re.sub(r"\s+", "", value or "").lower()


def verify_analysis_payload(payload: dict[str, Any], transcript: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Match evidence quotes to a transcript; this does not verify semantics or timestamps."""
    verified = deepcopy(payload)
    source = _normalize_evidence(transcript)
    report: dict[str, Any] = {"verified": {}, "rejected": {}, "duplicates": {}}

    thesis = payload.get("central_thesis")
    if isinstance(thesis, dict):
        evidence = _normalize_evidence(str(thesis.get("evidence", "")))
        if evidence and evidence in source:
            verified["central_thesis"] = thesis
            report["verified"]["central_thesis"] = 1
            report["rejected"]["central_thesis"] = 0
        else:
            verified["central_thesis"] = None
            report["verified"]["central_thesis"] = 0
            report["rejected"]["central_thesis"] = 1

    fields = (
        "core_points", "logic_flow", "examples", "limitations",
        "highlights", "glossary", "chapters", "flashcards", "deep_thinking",
    )
    for field in fields:
        items = payload.get(field, []) or []
        kept: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        seen: set[str] = set()
        duplicates = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            evidence = _normalize_evidence(str(item.get("evidence", "")))
            if evidence and evidence in source:
                if field == "logic_flow":
                    claim = _normalize_evidence(" ".join(str(item.get(key, "")) for key in ("from", "relation", "to")))
                else:
                    claim = _normalize_evidence(str(item.get("text") or item.get("claim") or item.get("term") or ""))
                identity = claim or evidence
                if identity in seen:
                    duplicates += 1
                    continue
                seen.add(identity)
                kept.append(item)
            else:
                rejected.append(item)
        verified[field] = kept
        report["verified"][field] = len(kept)
        report["rejected"][field] = len(rejected)
        report["duplicates"][field] = duplicates
    return verified, report
