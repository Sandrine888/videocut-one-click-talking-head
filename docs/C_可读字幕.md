# C · 可读字幕模块

本模块把语音识别的字符级时间戳转成**按意思断句、带标点、术语不跨条**的 SRT，
AI 生成时保证中文竖屏每行 12–16 字、横屏每行 18–24 字、最多两行，中文单条
竖屏约 ≤30 字、横屏约 ≤45 字；英文每行 35–45 字符、最多两行；阅读速度不超过
9 字/秒。它只负责文字与时间，字体、颜色、描边、位置由 A 的 `subtitle_style.py`
负责。

## 1. 入口

### 1.1 主流程 / 网页

`videocut generate` 与网页快剪、进阶版默认调用：

```python
from videocut.team_adapters import build_subtitles
segments, report = build_subtitles(transcript, template, media)
```

返回的 `segments` 是 `SubtitleSegment`，`text` 已按 C 的行切好（`\n` 分隔）。
主流程把同一份 `segments` 写 SRT、JSON，并交给 A 排版，避免三套时间轴。

### 1.2 只有 transcript.json 时

```bash
python -m videocut.cli subtitles transcript.json \
  --out readable.srt \
  --report readable_report.json \
  --width 720 --height 1280
```

也可以直接调用：

```python
from videocut.readable import transcript_from_json, render_readable_srt

transcript = transcript_from_json("mapped_transcript.json")
result = render_readable_srt(
    transcript, "readable.srt",
    width=720, height=1280,
    report_path="readable_report.json",
)
```

`mapped_transcript.json` 是剪辑后的时间轴，直接传入不会重复 remap。
`report` 中包含 C 的 `validation` 和逐条 `cues`，与主流程的
`subtitle_report.json` 同口径。

### 1.3 旧 cut 命令

`videocut cut` 仍保留旧交互，但 `output.local.generate_srt` 默认已切到 C：

```python
generate_srt(cut_transcript, srt_path, width=frame_width, height=frame_height)
```

需要旧「满 15 字 / 3 秒」行为时显式传 `readable=False`。

## 2. 规则

| 规则 | 取值 / 行为 |
| --- | --- |
| 竖屏每行 | 12–16 字，最多 2 行 |
| 竖屏单条 | 约 ≤30 字 |
| 横屏每行 | 18–24 字，最多 2 行 |
| 横屏单条 | 约 ≤45 字 |
| 英文每行 | 35–45 字符，最多 2 行 |
| 长度偏好 | `short` 目标每行下限、避免把两条并成两行；`standard` 约 82% 行上限；`long` 约 95% 行上限并降低两行惩罚 |
| 左右安全区 | 各 8% |
| 底部安全区 | 15% |
| 淡入 | 120 ms（A 的模板） |
| 阅读速度 | ≤9 字/秒 |
| 术语 | 189 个规范词条 / 196 个匹配面，最长优先 |
| 数字 | 数字+单位、百分比、日期、第 N 整体保护 |
| 英文 | 缩写、型号、英文词组整体保护 |
| 标点 | 每条句末必须有；长停顿补逗号，转折/话题转换补句号 |
| 同步 | 字音提前 50 ms 出现，延后 100 ms 消失，总预算 150 ms |

以上行数/字数/单条总字数是 **AI 生成（C 模块）** 的限制。人工在“字幕精修”里修改的
字幕不经过这组限制，重新烧录时 A/D 会保留人工文本与分行，不再因字数、行数或像素宽度
拒绝输出（空字幕仍会提示）。

`length_preference` / 网页“AI 字幕长度偏好”有三个值：`short`（短字幕）、`standard`
（标准，默认）、`long`（长字幕）。它影响 C 的目标行长和两行合并惩罚，从而改变分条
粒度；只对下一次新生成生效，不会自动重排已有字幕。


## 3. 校验

`validate_plan` 会检查：

- 术语 / 公司名 / 数字+单位 / 英文缩写跨条；
- 丢字、空条、时间轴重叠、超出原片时长；
- 每行字数、最多行数、单条总字数（中文和英文分别按上述上限）；
- 阅读速度；
- 每条句末标点。

主流程对丢字、术语拆分、时间轴错误是硬失败；阅读速度、行数、单条总字数等待复核项
会写入 `subtitle_report.json` 并给出 warning，不冒充质量验收通过。

## 4. 测试

```bash
python -m pytest tests/test_readable_subtitles.py -q
python -m pytest -q
```

新增测试覆盖：

- transcript JSON → 竖屏可读 SRT；
- 旧 `generate_srt` 默认使用 C，且可显式回退旧算法；
- 横屏 24 字/行、竖屏单条 ≤30、横屏单条 ≤45；
- 英文每行 35–45 字符、单条 ≤90 字符；
- 短/长长度偏好会改变 C 的分条粒度（短偏好更多条、长偏好更少条）；
- 人工修改不限字数/行数，重烧按原样输出（A/D 和完整成片路径）；
- 数字、英文缩写、术语不跨条；
- 非法 transcript 输入拒绝。

## 5. 2026-12-18 第三轮补充

- `line_mode="single"`：最多 1 行；小间隙合并、相邻条无缝接续；
  单行排不下时回退两行并标记 `single_line_fallback`，不截断文字。
  网页编辑器、设置和 `--line-mode` 都支持。
- `display_transcript` 是真正进入 C 断句的文字；`transcript` /
  `mapped_transcript` 原样保留，只有显示层会隐藏语气词或合并强拖音。
- `review_subtitle_text` 的 `grammar` 给出本地“的/地/得”建议，带所在句、
  字级时间和 accept/reject/undo 数据；具体保护规则和事件见
  `docs/C_第三轮交付与验收_2026-12-18.md`。
- `content_candidates` 给出自动标题、重点和章节候选，全部带原话/证据、
  置信度与显示结束时间，默认需要人工复核。标题取首句原话，最早展示时间
  不早于首句结束；脚本不补造标题或摘要。
- 本轮后测试结果：`335 passed, 1 skipped, 4 subtests passed`。
- 返修（2026-12-18）：`Glossary.default()` 现在直接读取仓库根的
  `subtitle_glossary.json`，避免默认词表与 JSON 脱节；“实践队”已通过
  `team_adapters.build_subtitles` 的集成测试，分句不拆专名。
  08 的正常字级时间回归确认：真真切切、宣传部部长不进入删减建议，
  “就是就是”仍作为真实卡顿给出建议。

## 6. 2026-12-19 第四轮补充

- 显示层现在还会做两件事，均只改 `display_transcript`，原始 `transcript` /
  `mapped_transcript` 和音频不变：
  - 多字中文数量词后接量词时规范成阿拉伯数字（`十二个 → 12个`），在
    `display_edits.json` 的 `number_normalizations` 记录；
  - 用户显式填写的热词做整窗同音纠写（如 `实验/食盐/拾验 → 拾言`），在
    `hotword_corrections` 和 `term_suggestions.json` 中可查。未填热词时不做这类替换。
- 本地删除建议：连续拖音 `呃/额` 逐条建议；跨标点/语气词的重说生成 `重说`；
  `elongation_runs` 不再把语气词重复保护成拖音。
- 进阶语义删减建议（`advanced.analyze`）每条增加 `confidence`（高/中/低）和
  `confidence_reason`，网页建议列表同时显示置信级别与依据；本地建议已有的置信度
  也一并显示。
- 本地校对：状语“的”+动词增加 `的→地`（`认认真真的开展工作`、`认真的解释`），
  名词性/歧义用法继续保守。
- 可读字幕：ct-punc 造成的短碎片会合并，字词边界由 jieba 保护，独立字幕条
  不再以逗号收尾；SenseVoice 分块同时间戳 token 增加最短时间片，分块重复按来源去重。
- 本轮测试：指定四个 C 验收文件 `72 passed`；全量
  `344 passed, 1 skipped, 4 subtests passed`。
- 逐项取证、未解决的模型级问题和命令见 `docs/C_第四轮返修_2026-12-19.md`。

## 7. 2026-12-19 参考文稿（Word/PDF/图片/文本，语音优先）

- 网页“参考文稿”可上传 Word、PDF、图片（png/jpg等）、RTF、ODT、PPTX、XLSX、HTML 和常见文本
  （`.txt/.md/.srt/.vtt` 等）；文本仍按 UTF-8/UTF-16/GB18030 解码并剥离 SRT/VTT 时间码、序号
  和标签。Word 读取正文、表格和文本框；PDF 读取文字层，扫描版 PDF 和图片使用本地 RapidOCR；
  旧版 doc/wps/xls/ppt 需要 Word 或 LibreOffice。CLI 用 `--reference-text-file`。
- 识别仍先由人声/ASR 产生逐字时间；参考文稿只在连续两个及以上音节同音的对齐
  片段上采用文稿写法（`实验/食盐 → 拾言`、助词 `的 → 地`）。发音不同、人声多字、
  人声少字、文稿独有片段全部保留人声，不增删字、不改时间轴。
- 产物 `reference_alignment.json` 给出 `homophone_corrections` 与
  `voice_differences`（`different`/`voice_only`/`text_only`）以及
  `skipped_single_character_matches`、`source_format`；`reference_text.txt` 保存清洗后文稿。
- 网页接口 `POST /api/reference`；任务用 `reference_id`；清理时保留被任务引用
  的参考文稿。报告弹窗可下载参考文稿和差异记录。
- 自动测试：指定四个 C 验收文件 `75 passed`；`test_reference_text.py` `15 passed`；全量
  `377 passed, 4 subtests passed`。
- 详细说明和实测：`docs/C_参考文稿对齐.md`。
