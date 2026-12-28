# AI 分析提示词

> zhixi-learn v5.8.0 AI 综合分析提示词（Map-Reduce-Verify 三段式）。参见 SKILL.md「执行流程」。

---

## 4a. Map — 分段建证据图

将转录按逻辑切分为若干段落（每段约 2-5 分钟 / 500-1500 token）。对每段独立执行提取：

> 分析以下转录段落，提取原子主张并记录其作用和关系。目标是保留足以重建整段论证的信息，不是尽可能多地收集碎片。
>
> 对每个知识点输出：
> - `claim`: 知识点陈述（一句话，不超过 30 字）
> - `evidence_quote`: 转录中的**原句引用**（逐字，不可改写）
> - `timestamp`: 该句在视频中的时间戳（如 `[MM:SS]`）
> - `confidence`: 置信度 (`"high"` = 原文明确陈述 / `"medium"` = 原文直接隐含 / `"low"` = 推测但合理)
> - `topic`: 所属主题标签（如 `"架构"`、`"概念"`、`"案例"`）
> - `contribution`: 主张在内容中的作用（如 `thesis`、`reason`、`cause`、`effect`、`step`、`condition`、`contrast`、`example`、`limit`、`background`）
> - `relations`: 与其他主张的关系；记录关系类型和原文证据。跨段目标暂时未知时可留空。
> - `entity_type`: `person` / `product` / `organization` / `tool` / `concept` / `metric` / `unknown`
> - `role`: 实体在内容中的角色或用途；工具必须说明解决的问题
>
> **严禁**：
> - ❌ 合并多个事实到一条 `claim`
> - ❌ 添加转录中不存在的信息
> - ❌ 改写 `evidence_quote` —— 必须是原文逐字引用
> - ❌ 跳过时间戳
>
> 转录段落：
> ```
> {segment_text}
> ```
>
> 输出 JSON 数组：`[{"claim": "...", "evidence_quote": "...", "timestamp": "MM:SS", "confidence": "high", "topic": "...", "contribution": "reason", "relations": [{"target_claim": "...", "type": "supports", "evidence_quote": "..."}]}]`

---

## 4b. Reduce — 合并验证

将所有段落提取的知识点汇总，执行：

1. **重建主线** — 重建中心论点及推理、因果、先后、条件和对比关系；不要把要点写成孤立目录。
2. **去重压缩** — 合并重复表达；每个要点承担不同信息，不重复摘要。
3. **区分事实与推断** — 标清来源明确陈述、转写直接支持的事实和分析推断；推断不得伪装成原文结论。
4. **保留例子与边界** — 仅保留能说明观点或机制的例子；记录条件、限制、反例与未解决处。
5. **检查分段覆盖** — 对照各段 Map 结果检查全片主线、转折和结尾结论是否保留，避免长视频只剩局部内容。
6. **生成简洁 Markdown** — 结论先行；只输出实际存在且有助理解或复用的部分，不为固定模板补写“未提及”。

核心输出格式（只输出这些必需字段；后面的扩展字段按内容选择，缺失时省略）：

```json
{
  "category": "主题分类（具体，如'机器学习'非'科技'）",
  "tags": ["标签1", "标签2", "标签3"],
  "central_thesis": {"text": "用一两句回答作者的核心主张及其理由；它就是笔记摘要，不另写重复摘要", "evidence": "原文依据", "timestamp": "MM:SS"},
  "core_points": [{"text": "不可再删的关键主张；论述类通常 3-8 条，榜单和步骤另行逐项保留", "contribution": "reason|cause|effect|step|condition|contrast|example|limit", "evidence": "原文依据", "timestamp": "MM:SS"}],
  "logic_flow": [{"from": "前提或原因", "relation": "supports|causes|precedes|depends_on|contrasts_with", "to": "结论或结果", "evidence": "原文依据", "timestamp": "MM:SS"}],
  "examples": [{"text": "例子说明了什么（必要时在正文中点出对应主张）", "evidence": "原文依据", "timestamp": "MM:SS"}],
  "limitations": [{"text": "条件、范围、反例或未解决问题", "evidence": "原文依据", "timestamp": "MM:SS"}]
}
```

榜单与盘点优先检查报幕、改口、留白及片尾，参见 [视频证据](video-evidence.md)。不要用主题压缩丢掉具体条目。保留讲者为什么选择它、相邻项之间的过渡及可复用的阅读或写作方法。

中心论点是唯一摘要。核心要点按信息密度控制数量，保留理解主线所需的理由、步骤、条件和结论；避免同一内容在论点、要点、关系和扩展栏目重复展开。

可选扩展字段仅使用组装器支持的 `highlights`、`deep_thinking`、`glossary`、`chapters`、`flashcards`。只有它能增加理解或复用价值时才输出，沿用该字段现有对象结构；每个事实性条目附 `evidence`，涉及定位时附 `time` 或 `timestamp`。不要用空数组或“未提及”占位。其他人物、工具、指标和行动建议可整合进核心要点，不生成组装器无法保存的字段。

---

## 4c. Verify — 二次验证

对主论点、核心要点、逻辑关系、例子、限制和可选事实条目逐项核验。组装 CLI 在提供 `--transcript-file` 时会执行确定性引文匹配：去除空白后检查每条 `evidence` 是否出现在转录中，并过滤不匹配条目、报告数量。它只证明引文出现过，不证明主张或关系可由引文推出，也不验证时间戳。当前 agent 还必须对照完整转录复核主张、关系方向、时间戳和分段覆盖；未完成语义复核时不能声称验证通过。

> 验证以下 AI 提取结果是否准确。对中心论点、`core_points`、`logic_flow`、`examples`、`limitations` 和实际输出的可选条目逐一检查：
>
> 1. **原文支持**：`evidence` 是否在转录或关键帧中找到？✅/❌
> 2. **正确性**：`claim` / `definition` 是否与原文一致？✅/❌
> 3. **完整性**：人物、工具、步骤、原因、方法论、指标是否覆盖？✅/❌
> 4. **边界**：是否将 `source_claim` 错写成独立核验事实，或把推导伪装成原文？✅/❌
> 5. **可用性**：是否能从章节、行动清单和实体名称中复用这份笔记？✅/❌
>
> 无法支持的关系或主张不得保留为事实；必要时标为推断或删除。报告验证和去重数量。不要为了填满版面保留无来源内容，也不要为了字段齐全输出空章节。
