# 输出格式参考

> zhixi-learn 深度模式产物结构和 Markdown 渲染模板。参见 SKILL.md「执行流程」。

---

## 深度模式产物结构

`learn-output/<id>/` 目录内容：

```
├── summary.md       ← 元数据+转录+关键帧引用+OCR文本（供AI分析，不入最终主题-日期 Markdown）
├── transcript.txt   ← 原始转录（AI内部使用，最终主题-日期 Markdown 仅输出提炼后的知识点）
├── video.mp4
├── audio.wav
├── audio_source.mp4 ← 抖音等来源的分离音频流（如有）
├── video_merged.mp4 ← 音视频合并版（抖音等分开发送的场合）
├── extraction.log   ← 提取过程的详细日志（含降级记录）
└── frames/
    ├── scene_001.jpg
    ├── scene_002.jpg
    └── ocr.txt
```

**注意**：原始转录仅用于 AI 分析，不进入最终主题-日期 Markdown。提取日志保留降级和回退方式；当前 Markdown 组装器不输出这些运行状态字段。

---

视频证据模式使用 `--video-evidence` 指定本次 evidence.json。有连续名次的榜单用 `--ranking-file` 补充逐项核对表，格式见 [视频证据与笔记组装](video-evidence.md)。表中时间为证据出现位置，可能晚于该段开头。读图和 OCR 均需对照原图，不能把自动转写当作校勘本。

## Markdown 模板（主题-日期.md）

```markdown
---
title: "{title}"
source: "{url}"
platform: "{platform}"
author: "{author}"
duration: "{duration}"
date: "{date}"
tags: [{tags_yaml}]
category: "{category}"
rating: {rating}
related: [{related_notes_yaml}]
---

# {title}

## 📋 Metadata / 元数据
...

## 核心论点
{central_thesis.text}
> 证据：[{central_thesis.timestamp}] {central_thesis.evidence}

## 核心要点
{core_points}

## 论证脉络
{logic_flow}

## 关键例子
{examples}

## 条件与边界
{limitations}

核心论点就是唯一摘要，不另设重复的摘要段。以上核心内容均应有时间戳和原文证据。后续章节只在原视频实际包含且对理解或复用有帮助时添加；缺失字段省略，不写“未提及”占位内容。组装器目前支持的可选扩展为亮点、深度思考、术语、章节、闪卡。
```

---

## 组装命令

```bash
python scripts/assemble_md.py \
  --title "<标题>" --url "<链接>" --platform "<平台>" \
  --author "<作者>" --duration "<时长>" \
  --category "<分类>" --tags "<tag1>,<tag2>" \
  --central-thesis '<中心论点JSON>' --core-points '<核心要点JSON>' \
  --logic-flow '<论证关系JSON>' --examples '<关键例子JSON>' --limitations '<边界JSON>' \
  --transcript-file "<任务目录>/transcript.txt" \
  --highlights '<亮点JSON>' \
  --deep-thinking '<深度思考JSON>' \
  --glossary '<术语JSON>' \
  --rating '<评分>' \
  --chapters '<章节JSON>' \
  --related-notes '<相关笔记JSON>' \
  --flashcards '<闪卡JSON>' \
  --out "learn-output/<slug>/<内容主题>-<YYYY-MM-DD>.md"
```
