# 字幕断句模块 · 交付说明

> 分工：B（文字与时间）  
> 版本：subtitle_segmentation v1.0.0  
> 日期：2026-11-28  
> 边界：本模块只负责字幕的**文本、分行、标点、术语保护、cue 起止时间、剪辑后时间轴**；字体、字号、颜色、描边、阴影、位置、淡入动效由 A 的 `subtitle_style.py` 负责。本次**未改动仓库内任何已有文件**。

---

## 1. 交付物

| 文件 | 说明 |
| --- | --- |
| `subtitle_segmentation.py` | 断句模块，单文件、仅标准库，可独立运行。含语义断句、标点恢复、术语表、阅读速度控制、`remap_transcript_for_cut`、`generate_srt`、验收自检和命令行。 |
| `subtitle_glossary.json` | 术语表：188 个规范词条（195 个匹配面，含 7 个别名），6 类，另含 6 条数字、日期、英文型号正则。 |
| `字幕断句对照_原片A.png` | 三段原片之一：旧版 15 字硬切 vs 新版语义断句，含时间轴、指标表。 |
| `字幕断句对照_原片B.png` | 同上，重点展示 `生成式人工智能` 被旧版切断、新版完整保留。 |
| `字幕断句对照_原片C.png` | 同上，重点展示旧版第 5 条以「的」开头、新版恢复完整句与标点。 |
| `SRT_原片A.srt` / `B` / `C` | 新版断句生成的 SRT，可直接给 A 的烧录/剪映使用。 |
| `clip_manifest.json` | 三段原片的源文件、入出点、模拟删除区间、剪后时长。 |
| `layout_contract.json` | 给 A 的版式契约：安全区、每行字数、最多行数、淡入时长。只描述约束，不写样式。 |
| `验收报告.json` | 三段对照指标、VAD 对齐实测、SRT↔烧录 ASS 一致性、14 项自检结果。 |
| `README_交付说明.md` | 本文件。 |

---

## 2. 结论摘要

三段原片（720×1280 竖屏，30 fps）各模拟 1–4 处删减后重新断句：

| 片段 | 旧版条数 | 新版条数 | 术语/专名跨条（旧→新） | 缺句末标点（旧→新） | 峰值语速 字/秒（旧→新） | 剪后嘴型最大偏差 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A 国家安全认知 | 4 | 3 | 0 → 0 | 4 → 0 | 5.1 → 5.5 | **0.162 s** |
| B AI 与数据安全 | 4 | 3 | **1 → 0** | 4 → 0 | 6.4 → 5.5 | **0.013 s** |
| C 深度伪造与法律风险 | 5 | 3 | 0 → 0 | 5 → 0 | 5.6 → 5.3 | **0.053 s** |

- 三段全部：术语跨条 0、缺标点 0、超过 9 字/秒 0、超过 2 行 0。
- 三段 SRT 与 A 的 `build_ass` 烧录事件逐条一致：**9/9 条文本一致、时间一致（±5 ms）**。
- 14 项自检全部通过（见 `验收报告.json`）。
- 嘴型偏差按 VAD 实测最大 **0.162 s**，低于 0.2 s 上限。

---

## 3. 旧逻辑与新逻辑

### 3.1 旧逻辑（`output/local.py`）

```python
# 满 15 字硬切 / 满 3 秒硬切 / 遇标点切
if len(current_chars) >= 15:
    should_break = True
if char.end - current_chars[0].start >= 3.0:
    should_break = True
if char.char in '。！？，、；：':
    should_break = True
```

问题：

1. **按字数切，不按意思切**：15 字处可能在「生成 / 式人工智能」「严重 / 的法律风险」中间断开。
2. **没有标点恢复**：一条字幕停在半句话上，下一条从「的」「就是」开头。
3. **术语、公司名、数字、英文缩写没有保护**：`生成式人工智能`、`120 亿元`、`OpenAI GPT-4o` 都可能跨条。
4. **预览、烧录、SRT 各自生成**：一旦剪辑删段，时间轴容易各算各的。

### 3.2 新逻辑（`subtitle_segmentation.py`）

1. **原子化**
   - 术语、公司名、产品名、英文缩写/型号、数字+单位、日期、「第 N」先合并成不可拆原子。
   - 断句只允许发生在原子边界，从结构上保证「专业词不跨条」。

2. **语义断句（动态规划）**
   - 断点打分综合：停顿长度、句末/句内标点、篇章连接词（但是/所以/如果/也就是/这里…）、句末语气词（吗/呢/吧…）。
   - 粘着成分前后禁止硬断：的/了/着/过/吗/呢/个/位/家、很/最/不/把/被/和/与/在…
   - 常用词表避免「我 / 们」「生 / 活」「这 / 件事」被拆到两行或两条。
   - 在全局代价上同时约束目标字数、时长、阅读速度，而不是到 15 字才后悔。

3. **标点恢复**
   - 每条句末必须有标点：疑问语气用「？」，祈使用「！」，长停顿/末条用「。」，其余用「，」。
   - 句内停顿 ≥ 0.32 s 补「，」；转折、举例、话题转换前补「，」或「。」。
   - `、` 结尾统一改成「，」，避免「、」孤零零挂在条尾。

4. **版式**
   - 竖屏每行 12–16 字，横屏每行 16–22 字，最多 2 行。
   - 行内优先在标点、连接词、词边界断开；左右各留 8%，底部留 15%，淡入 120 ms（80–150 ms 区间内）。
   - 行宽同时用「可见字数」和「估算宽度」检查，英文/数字不会因半角窄而被误判。

5. **阅读速度**
   - 硬上限 9 字/秒。超速时优先在合法断点拆条；拆完仍超速则标记 `speed_over`，不静默放行。
   - 若并入相邻条可以回到 9 字/秒内，则合并，避免出现「根据数据安全法，」这种为凑速度产生的碎条。

6. **剪辑时间轴**
   - `remap_transcript_for_cut` 使用与 `editor.calculate_keep_segments` 相同的保留段逻辑。
   - 字符跨剪切点时按重叠部分裁剪，不再整字丢弃；每个字符最多映射一次。
   - `build_subtitle_plan` 一次生成 cues；SRT、预览、烧录用**同一份 cues**，不会各算一套时间。

---

## 4. 术语表

`subtitle_glossary.json`：

- 188 个规范词条（195 个匹配面，含 7 个别名），6 类：
  - `tech` 51：总体国家安全观、生成式人工智能、大语言模型、数据安全、深度伪造、认知战、媒介素养…
  - `org` 55：字节跳动、腾讯、阿里巴巴、华为、OpenAI、Anthropic、纳斯达克、科创板…
  - `en` 44：AI、LLM、ASR、GPT-4o、IPO、GDP、5G、Wi-Fi、A/B 测试…
  - `product` 21：ChatGPT、DeepSeek、Claude、Sora、鸿蒙、抖音…
  - `metric` 10：国内生产总值、居民消费价格指数、采购经理指数…
  - `law` 7：数据安全法、网络安全法、个人信息保护法、反间谍法…
- 6 条正则：数字+单位、百分比、日期、「第 N」、英文词组/型号、英文缩写。
- 匹配规则：最长优先；英文按 ASCII 边界匹配（`AI` 不会误伤 `AIGC`）；ASR 常见错字作为别名保护（如「生成是人工智能」→「生成式人工智能」）。
- 术语只用于**断句保护**，不改写原文；显示文本仍以校对后的转录为准。

---

## 5. 协作边界（与 A）

| 归属 | 负责内容 | 文件/接口 |
| --- | --- | --- |
| B（本模块） | 文本、分行、标点、术语、cue 起止时间、剪辑时间轴、SRT 文本/时间 | `subtitle_segmentation.py` |
| A | 字体、字号、颜色、描边、阴影、位置、淡入动效、最终烧录 | `subtitle_style.py` |

- 本模块输出 `layout_contract.json`，只包含安全区比例/像素、每行字数、最多行数、淡入时长、字段归属，不写字体和颜色。
- A 的 `build_ass` 直接消费 `plan.to_role_a_cues()` 的 `cue_id / start_ms / end_ms / text`；`text` 已按 ≤2 行切好，A 不需要再拆条。
- 本次验证用 A 的 `build_ass` 生成 ASS 做文本/时间比对，但**没有改动 A 的任何文件**，也没有把 A 的样式复制进本模块。

---

## 6. 接入方式（不改变现有文件的前提下，三步替换）

> 以下只是接入说明；本次交付没有改仓库文件。

### 6.1 `output/local.py`

把 `create_subtitle_segments` 的实现替换为模块入口（保留旧函数名，调用方不用改）：

```python
from ..subtitle_segmentation import (
    SubtitlePolicy, Glossary, create_subtitle_segments as _semantic_segments,
    generate_srt as _semantic_srt,
)

def create_subtitle_segments(chars, max_chars=None, max_duration=None):
    return _semantic_segments(
        chars,
        SubtitlePolicy.from_template("portrait", 720, 1280,
                                     template_path="videocut/template_defaults.json"),
        Glossary.default(),
    )

def generate_srt(transcript, output_path, max_chars=None, max_duration=None):
    return _semantic_srt(transcript, output_path)
```

`SubtitleCue` 保留了 `index / start / end / text` 字段，旧的 `SubtitleSegment` 消费方可以直接用；新增的 `lines / chars / cps` 不影响旧代码。

### 6.2 `commands/cut_cmd.py`

`remap_transcript_for_cut` 保持原签名，返回 `TranscriptResult`；需要 EDL 时：

```python
from ..subtitle_segmentation import remap_transcript_for_cut, build_subtitle_plan, write_srt

cut_transcript = remap_transcript_for_cut(transcript, confirmed_tasks)
plan = build_subtitle_plan(transcript, confirmed_tasks, policy, glossary)
write_srt(plan, srt_path)
```

`srt_path`、预览、烧录都从同一个 `plan.cues` 取文本和时间，避免「剪辑后 SRT 越走越偏」。

### 6.3 `pipeline.py` 预览

把：

```python
from .output.local import create_subtitle_segments
segments = create_subtitle_segments(transcript.chars)
```

改为：

```python
from .subtitle_segmentation import build_subtitle_plan, SubtitlePolicy, Glossary
plan = build_subtitle_plan(transcript, tasks, SubtitlePolicy.from_template(), Glossary.default())
segments = plan.cues
```

### 6.4 A 的烧录

```python
from videocut.subtitle_style import SubtitleCue as ACue, load_style, build_ass

a_cues = [ACue(c["cue_id"], c["start_ms"], c["end_ms"], c["text"])
          for c in plan.to_role_a_cues()]
ass, checks = build_ass(a_cues, load_style(720, 1280),
                        protected_terms=glossary.surface_terms())
```

---

## 7. 三段原片与验收方法

### 7.1 原片片段

仓库内只有已烧录字幕的成片（`国家安全_成片.mp4`、`国家安全主题口播_成片.mp4`，均为 720×1280 / 30 fps）。本次从前者按句边界截取三段，作为「原片片段」：

| 片段 | 入点–出点 | 模拟删除 | 剪后 | 内容 |
| --- | --- | --- | ---: | --- |
| A | 00:05.32–00:16.46 | 重复「以为」0.34 s；重复「其实」0.44 s | 10.36 s | 国家安全认知 |
| B | 00:17.62–00:28.98 | 重复「就会被」0.92 s | 10.44 s | AI 大模型与数据安全 |
| C | 00:30.06–00:45.80 | 语气词「那个」「对吧」；重复「就是」「就会」；共 2.86 s | 12.88 s | 深度伪造、网络诈骗、数据安全法 |

转录使用 `faster-whisper small`（word timestamps），按词时长分配到字；人工校对同音字（如「生成是」→「生成式」），不改时间戳。旧版数据由 `create_subtitle_segments_legacy` 逐行复刻原算法；新版由 `build_subtitle_plan` 生成。

> 如果提供未烧录的原始素材，模块无需改动；重新跑 ASR 后按同样流程即可。当前成片自带硬字幕，直接二次烧录会叠字，因此验收用 A 的 `build_ass` 做同源比对，而不是在成片上再烧一层。

### 7.2 嘴型偏差

- 对剪后视频跑 `ffmpeg silencedetect=noise=-35dB:d=0.10`，得到语音活动区间。
- 只对落在 VAD 语音边界 ±0.35 s 内的 cue 边界计算偏差；连续语音中间的 cue 没有「嘴型边界」可测，不计入。
- 实测边界数：A 4 个、B 2 个、C 3 个；最大偏差 A 0.162 s、B 0.013 s、C 0.053 s，均 ≤ 0.2 s。
- 构造预算：`lead_in 0.05 s + tail 0.10 s = 0.15 s`，即使 VAD 有 1–2 帧误差也留有余量。

### 7.3 SRT 与画面文本

由于原片已有硬字幕，本次没有在成片上二次烧录；改为：

1. 用 A 的 `load_style` + `build_ass` 把同一份 `plan.to_role_a_cues()` 渲染成 ASS（A 的 `check_layout` 全部通过）。
2. 解析 SRT 与 ASS 的每一条事件，去掉 ASS 标签后逐条比对文本和起止时间。
3. 结果：A/B/C 各 3 条，共 9 条，文本全部一致；时间差 ≤5 ms（ASS 按 10 ms 取整）。

这就是烧录链路实际消费的文本与时间，因此 SRT 与画面文本、时间同源一致。

### 7.4 自检

`验收报告.json` 中 `acceptance` 为 14 项自检：

- 旧版会切断「生成式人工智能」；
- 新版术语、数字+单位、英文缩写/型号、公司名跨条均为 0；
- 每条都有句末标点；
- 竖屏每行 ≤16 字、最多 2 行；
- 横屏每行 ≤22 字；
- 8.8 字/秒样本不超速；
- 11 字/秒压力样本会被明确标记（见下）；
- 剪辑点落在字中间时不丢字；
- remap 后时长等于保留段之和；
- SRT 条数与内容一致；
- 模板参数为竖屏 12–16、横屏 16–22、两行、8%、15%、120 ms；
- 空转录不崩溃。

### 7.5 阅读速度压力样本

- 8.8 字/秒、横屏 1280×720 样本：峰值 8.05–8.9 字/秒，0 条超速，`validation.ok = true`。
- 11 字/秒样本：2 条被标记 `speed_over`（峰值 9.3–10.1 字/秒）。11 字/秒本身超过「不快于 9 字/秒」的物理上限，靠断句无法变出时间；模块选择**如实标记**，由内容侧删句或重录，而不是静默超标。
- 三段正式原片峰值 5.3–5.5 字/秒，余量 3.5 字/秒以上。

---

## 8. PRD 参数说明

工作区内没有找到 PRD 原文/第 7 页文件，本次按任务消息中给出的第 7 页口径实现，并与仓库 `videocut/template_defaults.json` 对齐：

| 参数 | 取值 | 来源 |
| --- | --- | --- |
| 竖屏每行 | 12–16 字 | 任务消息 + template `portrait` |
| 横屏每行 | 16–22 字 | 任务消息 + template `landscape` |
| 最多行数 | 2 | template `max_lines` |
| 左右安全区 | 各 8% | template `side_margin_ratio` |
| 底部安全区 | 15% | template `bottom_margin_ratio` |
| 淡入 | 120 ms（80–150 ms 内） | template `fade_in_ms` |
| 阅读速度 | ≤9 字/秒 | 任务消息 |
| 嘴型偏差 | ≤0.2 s | 任务消息 / 验收 |

如果 PRD 第 7 页还有字号、强调色、章节角标等参数，属于 A 的样式范围，本模块不覆盖；A 仍以 `template_defaults.json` 为准。

---

## 9. 运行

```bash
# 1. 生成术语表
python subtitle_segmentation.py glossary --out subtitle_glossary.json

# 2. 对带字符时间戳的转录断句（可带剪辑删除区间）
python subtitle_segmentation.py seg \
  --transcript-json transcript.json \
  --cuts cuts.json \
  --out out.srt \
  --report report.json \
  --layout layout.json \
  --orientation portrait

# 3. 代码内调用
python -c "from subtitle_segmentation import *; ..."
```

`transcript.json` 最小格式：

```json
{
  "video_file": "input.mp4",
  "duration": 12.3,
  "chars": [
    {"char": "你", "start": 0.00, "end": 0.12},
    {"char": "好", "start": 0.12, "end": 0.26}
  ]
}
```

`cuts.json`：

```json
[[1.20, 1.55], [4.10, 4.32]]
```

---

## 10. 已知限制

1. **断句是规则 + DP，不是大模型语义理解**：对反讽、跨句指代、极长无标点口语，边界可能不如人工；术语和数字是硬保护，普通词组靠常用词表和停顿打分。
2. **标点恢复是启发式**：疑问/祈使靠句首句尾特征，不能保证 100% 语气判断；成片前建议快速过一遍 SRT。
3. **11 字/秒以上无法满足 9 字/秒**：这是物理约束，模块会标记 `speed_over`，需要内容侧删句/重录。
4. **横屏只用合成样本验证**：三段原片均为竖屏；横屏 16–22 字、1280×720 由自检覆盖，尚未用真实横屏原片做 VAD 对齐。
5. **「原片」为成片截段**：当前素材只有带硬字幕的成片；如果提供未烧录原片，重新跑 ASR 即可，模块无需改。
6. **ASR 时间戳精度**：faster-whisper small 的词级时间戳在 0.1 s 量级；本次用 VAD 复核，最大 0.162 s。若换 FunASR 或更大模型，建议重跑同一套验收。

---

## 11. 交接确认

- [x] 打开 `output/local.py` 的 `create_subtitle_segments`，定位「满 15 字硬切」逻辑，并复刻为 `create_subtitle_segments_legacy` 做对照。
- [x] 改成按意思断句，并补标点。
- [x] 用术语表与断句约束，避免专业词、公司名、数字、英文缩写跨条。
- [x] 复用 `remap_transcript_for_cut` 与 `generate_srt`，让预览、烧录、SRT 共用剪辑后的时间轴。
- [x] 控制单条字幕节奏：竖屏 12–16 字、横屏 16–22 字、最多两行、左右 8%、底部 15%、淡入 120 ms、阅读速度 ≤9 字/秒。
- [x] 三段原片新旧断句对照：词不跨条、标点恢复（三张 PNG）。
- [x] 剪后字幕和嘴型偏差 ≤0.2 s；SRT 与烧录文本/时间一致（`验收报告.json`）。
- [x] 不改变已有文件；新增代码为单文件 `subtitle_segmentation.py`。
