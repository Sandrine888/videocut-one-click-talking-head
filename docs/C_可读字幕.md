# C · 可读字幕模块

本模块把语音识别的字符级时间戳转成**按意思断句、带标点、术语不跨条**的 SRT，
并保证单条字幕不超过两行、阅读速度不超过 9 字/秒。它只负责文字与时间，
字体、颜色、描边、位置由 A 的 `subtitle_style.py` 负责。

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
| 横屏每行 | 16–22 字，最多 2 行 |
| 左右安全区 | 各 8% |
| 底部安全区 | 15% |
| 淡入 | 120 ms（A 的模板） |
| 阅读速度 | ≤9 字/秒 |
| 术语 | 189 个规范词条 / 196 个匹配面，最长优先 |
| 数字 | 数字+单位、百分比、日期、第 N 整体保护 |
| 英文 | 缩写、型号、英文词组整体保护 |
| 标点 | 每条句末必须有；长停顿补逗号，转折/话题转换补句号 |
| 同步 | 字音提前 50 ms 出现，延后 100 ms 消失，总预算 150 ms |

## 3. 校验

`validate_plan` 会检查：

- 术语 / 公司名 / 数字+单位 / 英文缩写跨条；
- 丢字、空条、时间轴重叠、超出原片时长；
- 每行字数、最多行数；
- 阅读速度；
- 每条句末标点。

主流程对丢字、术语拆分、时间轴错误是硬失败；阅读速度、行宽等待复核项
会写入 `subtitle_report.json` 并给出 warning，不冒充质量验收通过。

## 4. 测试

```bash
python -m pytest tests/test_readable_subtitles.py -q
python -m pytest -q
```

新增测试覆盖：

- transcript JSON → 竖屏可读 SRT；
- 旧 `generate_srt` 默认使用 C，且可显式回退旧算法；
- 横屏 22 字/行；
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
- `content_candidates` 给出重点/章节候选，全部带原话与显示结束时间，
  默认需要人工复核。
- 本轮后测试结果：`335 passed, 1 skipped, 4 subtests passed`。
- 返修（2026-12-18）：`Glossary.default()` 现在直接读取仓库根的
  `subtitle_glossary.json`，避免默认词表与 JSON 脱节；“实践队”已通过
  `team_adapters.build_subtitles` 的集成测试，分句不拆专名。
  08 的正常字级时间回归确认：真真切切、宣传部部长不进入删减建议，
  “就是就是”仍作为真实卡顿给出建议。
