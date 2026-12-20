# PRD：D 模块 · 基础动效（render/effects.py）

> 版本：v1.0 ｜ 定稿日期：2026-11-24
> 修订：v1.2（2026-11-27）补跨模块接口契约；v1.3（2026-12-01）按《D分支PRD验收》修复四项阻塞（换行保真、自检有效性、跨行高亮、错误契约）；v1.4（2026-12-07）按《分工说明_新版.md》扩展 D 职责——新增横竖屏缩放/裁切（F7），需求本身不变；v1.5（2026-12-15）按《下一阶段五人分工与开发建议》——动效尊重 A 多套预设（accent_terms 选词口径、chapter_badge_ms 角标时长封顶），新增高亮元数据 highlight_word 输出（F8），供前端叠加层「预览=成片」；v1.6（2026-12-18）按《01_基础版》分工——配乐混音修复与选曲目录（F9）、片段转场（F10）、字幕动效可完整关闭（F11）、章节/已讲重点卡片元数据（F12）；v1.7（2026-12-20）按《02_进阶版》与《B快剪验收问题清单》——随包字体与字体解析修复 A-1（F13）、中文数字高亮修复 D-1（F14）、金句上浮与总结卡滑入（F15）、方向推入/遮罩过渡与多人跟拍（F16）。v1.7.1（2026-12-20）按《D进阶版核验_2026-12-20》返修六项：滑入假动画/双淡入/换人抖动/贯通与方向/元数据口径/仓库内样例（详见接口契约 §15）。v1.7.2（2026-12-20）按《D进阶版复核_v1.7.1》返修边界两项：持续丢脸不再幽灵框充数、低覆盖回退安全画幅；滑入卡最短 800ms 且动画不再吞卡（详见接口契约 §16）。
> 地位：本文件是 D 模块后续所有开发的唯一依据。与《一键口播成片_五人分工说明.docx》冲突时，以分工说明的硬约束为准，其余以本 PRD 为准。
> 宿主项目：videocut（MIT，本地已克隆于 `videocut/`）｜ 负责人：D ｜ 互检人：B（B 看 D 的产出）

---

## 1. 产品目标和使用场景

### 1.1 产品目标

在「一键口播成片」流水线中，D 模块负责让字幕**克制地动起来**：给静态字幕加上淡入、重点词高亮、章节角标三种轻动效，使成片达到「能直接发」的观感，同时**绝不改变原片时长、不挡脸、不贴边、不超两行**。

一句话：观众感觉字幕「舒服、有重点」，但说不出哪里动了特效。

### 1.2 使用场景

- **场景一（主链）**：B 的一键命令跑完转录、轻剪、字幕断句后，调用 D 模块，把 C 产出的字幕片段烧录成带轻动效的成片。
- **场景二（对照演示）**：同一段片子、同一条时间轴，输出「无动效版」和「轻动效版」两个 MP4，供互检和验收时肉眼对比，证明动效带来的观感差异。
- **场景三（自检）**：每次渲染后自动抽帧检查，产出「挡脸／贴边／超两行 = 0」的逐帧记录，作为交付物之一。
- **场景四（独立开发）**：A 的配置、C 的断句尚未就绪时，D 用自造的样例数据（假配置 + 假字幕片段）独立跑通全部功能，不排队等待。

### 1.3 明确不做产品级的事

本模块不做预览界面、不做下载入口（归 E）、不做断句（归 C）、不做静态样式定义（归 A）、不串主流程（归 B）。

---

## 2. 模块的用途

### 2.1 在流水线中的位置

```
C 的字幕片段(segments) ──┐
A 的模板配置(template) ──┼──> 【D: render/effects.py】 ──> 带动效 ASS ──> ffmpeg/libass 烧录 ──> 成片 MP4
章节切换点(chapters) ────┘                                    │
                                                              └──> 无动效 ASS ──> 对照版 MP4
                                                              └──> 逐帧自检报告(JSON/文本)
```

### 2.2 技术路线（已调研确认，不再变更）

| 决策 | 内容 | 依据 |
|---|---|---|
| 字幕载体 | **ASS 格式**（放弃纯 SRT 烧录） | libass 原生支持 `\fad`/`\c`/`\pos` 特效标签；SRT+force_style 做不了逐词特效 |
| ASS 生成 | **pysubs2**（MIT，纯 Python，零依赖） | https://github.com/tkarabela/pysubs2 |
| 渲染引擎 | **ffmpeg 内置 libass**（`-vf ass=` 或 `subtitles=` 喂 .ass） | 现有 `output/local.py` 已走此链路，只换输入格式，单次烧录、`-c:a copy`、不改时长 |
| 高亮实现参考 | vorojar/bilingual-subtitle-skill 的 `scripts/process.py`（MIT，可抄改） | https://github.com/vorojar/bilingual-subtitle-skill |
| 样式配置结构参考 | MoneyPrinterTurbo 的 `app/services/subtitle.py`（MIT，仅借思路） | https://github.com/harry0703/MoneyPrinterTurbo |
| 角标实现 | ASS 独立定位事件（首选）；ffmpeg `drawtext enable='between(t,..)'` 仅作备选对照 | ffmpeg 原生能力，无新依赖 |
| 新增依赖 | 仅 `pysubs2` 一个 | 不引入 moviepy/ImageMagick（重编码、慢、碰无损红线） |

### 2.3 许可证红线

- videocut 为 MIT。**只允许引入 MIT/Apache/BSD/ISC 代码**。
- VideoCaptioner 实际为 GPL-3.0（其首页标 MIT 是错的）：**禁止复制任何代码**，仅可看架构思路。
- 抄用 bilingual-subtitle-skill / MoneyPrinterTurbo 代码片段时保留 MIT 版权声明。

### 2.4 与他人的边界（分工说明原文约束）

- A 管静止的样子（字号、行数、边距、配色、底板），D 管随时间变化的效果（淡入、高亮、角标）。**D 只读 A 的配置，不写 A 的文件**（`subtitle_style.py`、`template_defaults.json` 归 A）。
- D 的动效必须基于 C 的同一条时间轴，不另造时间。
- D 不改 `output/local.py` 的断句函数（归 C）、不改 `cut_cmd.py`/`generate_cmd.py`（归 B）、不写 `preview.py`/`verify.py`（归 E）。

---

## 3. v1 里模块最必需的数据和操作

### 3.1 输入数据（v1 用自造样例，字段约定即内部接口）

**① 字幕片段列表 segments**（与现有 `output/local.py` 的 `SubtitleSegment` 同构）：

```json
[
  {"index": 1, "start": 1.00, "end": 3.20, "text": "大家好，欢迎来到我的频道。"},
  {"index": 2, "start": 3.40, "end": 6.10, "text": "今天聊聊 FunASR 的用法。"}
]
```

- `start`/`end`：秒，浮点；`text`：已断句、已含标点的最终文本（C 负责，D 不改文本内容，只加特效标签）。

**② 模板配置 template**（v1 自造 `template_defaults.sample.json`，字段名与 A 未来对齐；数值直接用 PRD 数字）：

```json
{
  "orientation": "portrait",
  "chars_per_line": {"portrait": [12, 16], "landscape": [18, 24]},
  "english_chars_per_line": [35, 45],
  "max_lines": 2,
  "manual_text": false,
  "safe_area": {"left_pct": 8, "right_pct": 8, "bottom_pct": 15},
  "font": {"name": "Microsoft YaHei", "size_portrait": 48, "size_landscape": 36},
  "colors": {"primary": "&H00FFFFFF", "outline": "&H00000000", "highlight": "&H0000FFFF"},
  "effects": {
    "fade_in_ms": 120,
    "highlight_max_per_segment": 1,
    "badge": {"enabled": true, "position": "top_right", "shrink_when_speaking": true}
  }
}
```

- `fade_in_ms` 合法区间 **80–150**，越界时钳制到区间内并在日志提示。
- 上述中文/英文行数是 **AI 生成**限制；人工重烧时流水线写入 `manual_text=true`，D 不折行、
  不检查 `max_lines`，人工文本按原样输出。

**③ 章节切换点 chapters**（v1 自造样例）：

```json
[{"start": 0.0, "label": "开场"}, {"start": 62.5, "label": "第2节 · 实操"}]
```

**④ 输入视频**：一段口播原片 MP4（开发期自备测试片；竖屏、横屏各一段）。

### 3.2 输出数据

| 输出 | 格式 | 说明 |
|---|---|---|
| 轻动效字幕 | `.ass` | 含 `\fad`、高亮 `\c`、角标事件 |
| 无动效字幕 | `.ass` | 同时间轴、同样式，无任何特效标签 |
| 轻动效成片 | `.mp4` | H.264 + AAC（音频 copy），时长与输入一致 |
| 无动效成片 | `.mp4` | 同上，对照用 |
| 自检报告 | `.json` + 控制台摘要 | 逐帧检查记录：挡脸/贴边/超两行违规数、抽帧总数、每条字幕高亮数统计 |

### 3.3 最必需的操作（v1 函数清单，全部落在 `render/effects.py`）

1. `load_template(path) -> dict`：读配置、校验区间、缺字段用默认值补齐。参数可为 JSON 路径、dict 或 None。
2. `build_ass(segments, template, chapters, effects_on: bool) -> SSAFile`：核心。同一份输入，开关决定有无特效标签。入口先经 `validate_segments`/`validate_chapters` 校验。
3. `pick_highlight_word(text, glossary) -> str|None`：选词规则（见 4.2），每条最多返回 1 个词。
4. `burn(video, ass_path, out_path) -> bool`：调 ffmpeg 单次烧录，`-c:a copy`，失败抛 `RenderError`（含 stderr 尾部）。
5. `render_pair(video, segments, template, chapters, out_dir) -> dict`：一键出「无动效/轻动效」两版成片 + 两份 ASS。
6. `check_frames(video, ass_path, template, report_path) -> dict`：抽帧 + 几何自检，写报告。
7. `python -m videocut.render.effects --demo`：用内置样例数据独立跑通 1–6（不依赖 A/C/B/E）。

**跨模块配对接口（v1.2 新增，契约全文见 `docs/D模块_接口契约.md`）**

8. `render_ass(segments, template, chapters, out_path, effects_on) -> str`：只生成 ASS，返回字幕文件路径（给 E 自行烧录用）。
9. `render(video, segments, template, chapters, out_dir, orientation="auto", run_check=True) -> RenderResult`：顶层入口，输入 3.1 三件套 + 视频路径，返回渲染结果对象（orientation / 两版 ass / 两版 mp4 / report_path / checks / .ok）。
10. 错误类型：`EffectsError` 基类；`InputError(ValueError)` 输入非法、`MediaError(RuntimeError)` 视频缺失或读不出、`RenderError(RuntimeError)` 烧录/落盘失败。CLI 退出码 0/1/2/64。

---

## 4. v1 必须完成的功能

### F1 字幕淡入
- 每条字幕出现时以 `\fad(fade_in_ms, 0)` 淡入，时长读配置，落在 80–150ms。
- 不做淡出（分工说明只要求淡入）；消失为硬切，与 SRT 时间轴一致。

### F2 重点词高亮（每条最多 1 个）
- **选词规则（v1 定死，机械可验证）**：按优先级取第一个命中者——① 术语表（glossary，v1 内置样例表，含专业词/公司名/英文缩写）；② 数字（含百分数、年份）；③ 都没有则**不高亮**。
- **v1.5 多预设口径**：A 模板配置 `accent_terms` 时改按**列表顺序**取第一个命中的词（与 A 静态预览的 `_accent_span` 口径一致，不再数字兜底）；未配置时维持上述原规则。词表非法（非字符串列表/空项）抛 `InputError`。
- 高亮 = 该词换 `colors.highlight` 颜色（可加 `\b1`），其余文字保持 A 的静态样式。
- 硬约束：任何一条字幕的高亮词数 ≤ 1，由代码保证（不是靠自觉）。
- 高亮不改变文本内容、不改变字数统计口径。

### F3 章节角标
- 在 chapters 每个切换点起，显示小角标（默认右上角，位于安全区内），内容为 `label`。
- **有人说话时缩成小角标**：角标事件与任一字幕时间段重叠时，字号缩小（默认 60%）并降低不透明度；无人说话时段可正常大小。纯时间轴逻辑，不检测音频。
- 角标不遮挡字幕区（底部 15% 安全区）、不超出左右 8% 边距。
- **时长封顶（v1.5）**：角标从章节 `start` 起显示 `chapter_badge_ms` 毫秒（读 A 模板，默认 1200）后自动消失，不再占满整章/拖到片尾；每章恒 1 个角标（含末章与超短章节，不丢数量）。与 B 契约的 `chapter_duration_exceeded`/`chapter_count_changed` 检查兼容。
- **不改原片时长**：角标只是叠加事件，不插入任何帧。
- 全屏章节卡：只留 `render_fullscreen_card()` 空函数占位 + docstring 注明「v2 可选」，v1 不实现。

### F4 无动效／轻动效对照
- `render_pair` 对同一输入产出两版成片，**时间轴逐条一致**（两份 ASS 的 Dialogue 起止时间完全相同，仅特效标签有无之差）。
- 两版均保持原画幅、原声（音频 copy）、原时长。

### F5 逐帧自检
- 抽帧策略：每条字幕的 start、start+fade_in_ms、end 附近各抽 1 帧，角标出现/缩小切换点各抽 1 帧，其余按 1fps 兜底。
- 检查三项（几何判断，不引入人脸检测模型）：
  - **贴边**：字幕/角标渲染包围盒是否越出安全区（左右 8%、底部 15%）；
  - **超两行**：ASS 事件文本按配置每行字数折行后行数 ≤ 2；
  - **挡脸**：角标包围盒是否侵入画面中央人脸保守区（v1 定义为画面中央 50% 宽 × 上半 60% 高的矩形；角标在角落即天然通过）。
- 输出报告：每项违规帧数、违规明细（时间戳+原因）、抽帧总数。目标全部为 0。

### F6 独立可跑
- `--demo` 模式用内置样例（假 segments/假配置/假 chapters + 一段测试视频或 ffmpeg 生成的纯色测试片）完整跑通 F1–F5，不依赖其他四人的代码。

### F7 横竖屏缩放/裁切（v1.4 新增，分工说明：D 处理缩放、裁切，确保人物不被裁掉）
- 目标：把一段片子安全地在横屏（1920×1080）与竖屏（1080×1920）之间互转，供 B 主流程按需调用。
- 两条路线（`crop_plan` 纯几何可单测，`fit_video` 落地）：
  - **crop（等比放大铺满 + 裁切）**：裁掉多余边，窗口偏移**必须完整容纳人物保守区**——`SUBJECT_BOX` 归一化中央 38% 宽 × 14%–55% 高（main 联调后放宽为头肩保守区：头顶、头发、双耳与双肩；几何判断，不引入人脸检测）。保守区放不下（如超宽转竖）时不隐瞒，`subject_kept=False` 交调用方决定。
  - **pad（等比缩入 + 居中黑边）**：人物必然不被裁，用于保守区放不下的回退。
  - **auto**：能 crop 就 crop，放不下自动回退 pad。
- 约束：单次 ffmpeg、`-c:a copy`、不改时长与帧率；裁切只在烧字幕**之前**做一次，动效链路（F1–F5）不变。
- 入口：`render(..., fit="off|auto|crop|pad")`（默认 off，不影响既有成片主链）；CLI `--fit`；`RenderResult.fit` 记录所用方案。

### F8 高亮元数据 highlight_word（v1.5 新增，分工：避免「预览没高亮、成片突然变色」）
- `highlight_metadata(segments, template)` 纯函数：返回每条字幕**实际选中**的高亮词
  （`{index, start, end, text, highlight_word: str|null}`，时间秒），与 `build_ass` 同一选词口径。
- 三个逐字一致的出口：轻动效 ASS `[Script Info] D-Highlights`（内嵌单行 JSON）、
  sidecar `d_highlights.json`（`render_ass(meta_path=...)`/`render()` 落盘，
  外层带 `schema_version/owner/generated_by`，与 `d_contract.json` 同款头部）、
  `RenderResult.highlight_meta`（路径）。
- E 前端播放器叠加层按 `index` 对齐读取，即可与成片高亮逐条一致；B 转写任务目录时
  可直接取 `d_raw.ass` 内嵌字段，无需 D 额外参数。

### F9 配乐混音修复与选曲目录（v1.6 新增，06a/06b）
- 06a 根因：旧 `score()` 峰值×1150 ≈ **-39 LUFS**，比人声（-16）低 23dB → 混音听不见。
  现按曲目目标 RMS 归一合成，实测 bright -27.9 / calm -30.2 / restrained -33.9 LUFS。
- 首批三首 `bright`轻快 / `calm`舒缓 / `restrained`克制：numpy 原创和弦合成，无第三方素材、
  可自由分发（生成方式已在代码内声明）；循环无缝（首尾样本连续，无接缝爆音）。
- `music_settings(bool|dict)` 统一开关/选曲/音量（volume 0–1.5，0=关闭）；`music_graph`
  为导出与 `music_preview` 共用的唯一混音图——**预览和导出同一配置**；处理顺序固定
  人声降噪/响度 → 伴奏电平/淡入淡出 → amix(normalize=0) → limiter。
- `render_video(music=True|False|dict)` 把 settings dict 记入 `audio.music` →
  processing.json，B 改字重烧可核对参数存活；`music_preview` 输出人声/伴奏/混音三段
  可直接试听的 m4a + `music_report.json`（LUFS 实测与 audible 判定）供 E 验收。

### F10 片段转场（v1.6 新增，05 协作）
- `transition_plan(durations, mode, fade_ms)`：默认**硬切**；crossfade 钳制 120–250ms
  （建议 200ms）；短片段自动缩短（≤40% 短侧），不足 60ms 该点回退硬切并记录
  `fallbacks`；返回**实际重叠秒数** `overlaps/total_overlap`，B 时间映射只扣一次。
- `apply_transitions(clips, out, ...)`：硬切 concat / 叠化 xfade+acrossfade；关闭时成片
  与逐段硬拼时长一致（实测 1+2+3s：cut 6.0s，crossfade 5.6s）。

### F11 字幕动效可完整关闭（v1.6 新增，15 协作）
- `fade_in_ms=0` = 完全不写 `\fad`，不被 80ms 下限钳制重启；建议默认淡入 100ms。
- `fade_out_ms`（建议 80ms）模板显式开启，默认 0——保持 B `d_contract` 的 `\fad(in,0)`
  逐字校验绿；`short_cue_s` 开关启用后短字幕动画自动缩到 ≤30% 自身时长（默认关闭，
  开启需 B 放宽 fade 契约）；`highlight_at` 词级时间存在时变色只发生一次，
  时间不可靠自动回退整条静态高亮。

### F12 章节卡片与已讲重点元数据（v1.6 新增，16）
- `cards()` 新增 `cards_meta.json`（片头偏移 offset_ms + 每卡 start/end/label），与
  ASS 同源，供 B 时间核对、E 编辑列表；片头卡保持 ~1.2s，高层底衬确保原字幕不露出。
- `summary_cards()`：已讲重点单行**静态**卡，start 取 C 原话结束时间，
  文本/位置/时长/开关四项 E 可编辑；`framing.card_placement()` 避开人脸与字幕带选位，
  检测失败一律保守回退默认位（绝不猜位），位置不足抛错提示「改位或关闭」。

### F13 随包字体与字体解析（v1.7 新增，A-1 修复）
- `videocut/presets/fonts/` 随包 5 款免费商用字体（思源宋体/霞鹜文楷/MiSans/得意黑/
  猫啃珠圆体，原件未修改）+ `manifest.json`（内部字族名↔界面名↔别名↔授权）+ `licenses/`。
- `resolve_bundled_font()` 把「宋体/楷体/圆体/黑体/微软雅黑/得意黑…」映射为 libass
  可命中的内部字族名；`load_style`、`effects` Default/Badge 样式接入；未知名称透传。
- 实测烧录：六种字体字形各不相同，生僻字「饕餮麒麟龘靐齉」+数字无豆腐块。

### F14 中文数字高亮兜底（v1.7 新增，D-1）
- `pick_highlight_word` 在术语表、阿拉伯数字之后新增**中文数字+量词**规则
  （「十二个」「三十天」触发；「一切/是否」不触发）；默认预设即生效，
  `highlight_metadata` 与 ASS 同口径，C 未规范化时成片仍有高亮。

### F15 金句上浮与总结卡滑入（v1.7 新增，进阶版）
- `segments[i].quote=true` + `effects.quote_ms`（默认 0=关闭，建议 150ms，钳制 80–600）：
  金句自约半个字高下方上浮并淡入一次；非金句条不受影响。
- `summary_cards(..., anim_ms=300)`（默认 0=静态，兼容基础版）：侧边/顶部滑入一次，
  `meta[].slide_ms` 回传 E；停留时长与位置仍可编辑。

### F16 方向推入/遮罩过渡与多人跟拍（v1.7 新增，进阶版）
- `TRANSITION_MODES` 增 `push`（slideleft）/`wipe`（wipeleft），默认 300ms、
  钳制 250–400ms；重叠时长从总时长只扣一次（`total_overlap` 口径同 crossfade）。
- `framing.tracking(allow_multi=True)` 多人画面按每帧最大脸跟踪（状态 `tracked_multi`）；
  `dynamic_plan` 增 `mode="multi"`；`plan["tracking"]` 回报 `direction`
  （stationary/left_to_right/right_to_left）与 `points_px` 轨迹，供 E 复用；
  默认 auto/crop 行为不变。

---

## 5. v1 刻意不做的功能

| 不做 | 原因/归属 |
|---|---|
| ~~与 A/C/B/E 的正式接口联调、接口格式文档~~ | **v1.2 已做**：接口契约见 `docs/D模块_接口契约.md`，配对入口 `render_ass`/`render`；字段名与 A/C 最终对齐时只需在 `load_template` 加映射层 |
| 静态样式定义（字号/行数/边距/底板本身的生成） | 归 A（`subtitle_style.py`） |
| 断句、标点恢复、术语表维护、时间轴重映射 | 归 C（`output/local.py`） |
| 一键主流程、去三次确认、进度条、转录缓存 | 归 B（`cut_cmd.py`/`generate_cmd.py`） |
| 预览界面、下载入口、6 条标准自动打勾脚本 | 归 E（`preview.py`/`verify.py`）；D 只保证自己的报告可被 E 调用 |
| 全屏章节卡 | 只留空接口占位 |
| 淡出、弹跳、缩放、逐字卡拉OK擦除等花哨动效 | 超出「轻动效」定位 |
| 每条高亮多个词、AI 语义选重点词 | v1 用机械规则；AI 选词留 v2 |
| 真实人脸检测模型 | v1 用保守几何区代替，避免重依赖 |
| moviepy / ImageMagick / 逐帧贴图渲染路线 | 重编码、慢、碰无损红线（ShortGPT 路线明确弃用） |
| 复制 VideoCaptioner 等 GPL 代码 | 许可证不兼容（MIT 宿主） |
| 批量处理、多说话人、自动配乐、字幕编辑纠错 | 分工说明「范围之外」原文 |
| 改原片时长、重编码音频 | 分工说明硬约束 |
| 周报/PPT/总结文档 | 分工说明：代码和片子就是交付物（本 PRD 除外，系用户要求） |

---

## 6. 真的能检查的验收标准

每条都给出可执行的检查方式；全部通过才算 v1 完成。检查命令在 `videocut/` 目录下执行。

### AC1 淡入存在且时长合规
- 检查：`grep -c "fad(" 输出.ass` 等于字幕条数；解析每个 `\fad(N,0)` 的 N，断言全部 80 ≤ N ≤ 150。
- 人眼：轻动效版逐条字幕出现为渐变而非闪现（抽 start+40ms 帧应为半透明）。

### AC2 高亮每条 ≤ 1
- 检查：脚本统计每行 Dialogue 中高亮颜色标签出现次数，断言 max ≤ 1；对内置样例跑 `pick_highlight_word` 单元测试：含术语词→命中该词；纯数字句→命中数字；无命中→None。

### AC3 角标正确且不越界
- 检查：ASS 中角标事件数 = chapters 数；每个角标 `\pos` 坐标落在安全区内；与字幕时间重叠的角标事件带缩小/降透明标签。
- 人眼：对照版中话题切换处出现角标，说话时角标变小。

### AC4 两版对照时间轴一致、时长不变
- 检查：脚本逐条 diff 两份 ASS 的 start/end，断言完全相等；`ffprobe` 读输入与两版输出时长，断言差值 < 0.05s；`ffprobe` 确认音频流 codec 与输入一致（copy）、分辨率不变。

### AC5 逐帧自检违规为 0
- 检查：运行 `check_frames`，报告 JSON 中 `face_block=0, edge_touch=0, over_two_lines=0`；报告含抽帧总数 > 0 和每条字幕的覆盖记录。
- 交付物：竖屏、横屏各一份报告。

### AC6 独立 demo 一键跑通
- 检查：全新环境 `pip install pysubs2`（+系统 ffmpeg）后，`python -m videocut.render.effects --demo` 退出码 0，产出两版 MP4、两份 ASS、一份报告，全程无 A/B/C/E 代码参与。

### AC7 依赖与许可证干净
- 检查：`pyproject.toml` 新增依赖仅 pysubs2；`git diff` 确认未改动 A/B/C/E 归属文件；引入的第三方片段保留 MIT 声明；无 GPL 代码。

### AC8 互检通过
- 检查：B 看过「无动效/轻动效」两版样片后说一声 OK（分工说明第四节：B 看 D）。同时 D 完成对 A 产出的一次互检（D 看 A）。

### AC9 缩放/裁切不裁人、不改时长（v1.4，F7）
- 检查：`crop_plan` 单元测试断言 1920×1080↔1080×1920 双向 crop 的裁切窗口完整包含 `subject_box_px`；超宽比例 auto 回退 `pad`；`fit_video` 输出用 ffprobe 断言分辨率=目标画幅、时长差 <0.05s、音频仍 aac copy。
- 人眼：转换版中人物头肩完整在画面内，无肢体被裁。

### AC10 多预设契约 + 高亮元数据一致（v1.5，F2/F3/F8）
- 检查（`tests/test_effects.py` v1.5 段）：4 套预设形态 × 横/竖屏经复刻 B `build_d_effects`
  校验口径的回归全部通过（正文逐字一致、单 `\fad`、高亮 ≤1、角标数量=章节数且时长
  ≤ `chapter_badge_ms`+5ms）；`accent_terms` 按列表顺序选词、非法词表抛 `InputError`；
  ASS 内嵌 `D-Highlights` == `highlight_metadata()` == 画面实际高亮标签；
  `render(fit="blurpad")` 端到端断言抽帧违规 0、时长漂移 <0.05s、`d_highlights.json` 落盘。
- 另跑 B 真实适配器联调（`team_adapters.build_d_effects`，竖屏+横屏）：`d_contract.json`
  `ok=true`，角标时长恒 ≤1200ms。

### AC11 v1.6 基础版四项验收（F9–F12）
- 混音（`tests/test_generate_media.py` music 段）：开/关/换曲/半音量成片响度可测差异，
  volume=0 与关闭逐样本一致（LUFS 差 <0.5），时长不变；`music_report.json` audible=true；
  三曲目实测 -26~-31 LUFS、循环首尾连续无爆音；`audio.music` settings dict 落 processing.json。
- 转场（`tests/test_effects.py` 05 段）：默认硬切时长零扣减；crossfade 钳制 120–250ms、
  短片段回退记入 fallbacks；端到端 3 片叠化时长 = 原总长 − total_overlap（重叠只扣一次）。
- 字幕动效（15 段）：fade_in_ms=0 输出不含 `ad`（不被钳制重启）；fade_out 默认 0 保持
  B 契约逐字 `ad(in,0)`；short_cue_s 开启时短字幕动画 ≤30% 自身时长、关闭时与 v1.5 一致；
  highlight_at 命中拆两事件且变色仅一次，越界/非法回退单条静态高亮。
- 卡片（16，`tests/test_studio.py`）：`cards_meta.json` offset/每卡时长 ≤1200ms；
  总结卡静态、单行、layer 盖过字幕、enabled=false 不渲染；card_placement 无检测数据→
  fallback、全挡→insufficient，均不猜位。

### AC12 v1.7 进阶版四项验收（F13–F16）
- 字体（F13，`tests/test_subtitle_style.py` BundledFontManifestTests）：manifest 字体文件
  齐全、字族唯一；宋/楷/圆/黑/得意黑/MiSans 各别名解析到内部字族；未知名透传；
  `样例_v1.7/fonts_compare.png` 六字体字形差异肉眼可辨、生僻字无豆腐块。
- 中文数字（F14，`tests/test_effects.py` D-1 段）：「十二个社区/十二份调查材料」高亮
  「十二个/十二份」；「一切/是否/第三阶段/一二三四」不高亮；数字优先于中文数字；
  ASS 与 highlight_metadata 同词。
- 金句/滑入（F15）：quote_ms=0 输出不含 `\\move`；开启后仅金句条含一次
  `\\move(...)+\\fad(q,0)`；总结卡 anim_ms 默认 0 保持静态、开启后 meta 回传 slide_ms。
- 转场/跟拍（F16）：push/wipe 默认 300ms、钳制 250–400；3+2+3s 端到端 7.400s；
  多人帧默认拒绝、allow_multi 取最大脸 tracked_multi；direction/points_px 落
  plan.tracking。回归：`python -m pytest -q tests/test_effects.py tests/test_studio.py
  tests/test_subtitle_style.py tests/test_quality.py tests/test_generate_media.py`。

### 交付物清单（对齐分工说明）
1. `render/effects.py` 动效渲染模块 + 默认模板样例配置；
2. 同一段片子的「无动效/轻动效」两版样片（竖屏、横屏各一套）；
3. 逐帧记录：挡脸/贴边/超两行 = 0 的自检报告；
4. 本 PRD 与《D模块_可复用开源仓库清单.md》作为开发依据存档。

---

## 附：开发前置待办（不阻塞 v1 功能开发）
- [ ] 确认本机 ffmpeg 含 libass/libfreetype：`ffmpeg -filters | findstr /i "ass drawtext"`
- [ ] 准备竖屏、横屏测试口播原片各一段（可用 ffmpeg 生成带人声的测试片替代）
- [ ] 向组员索取 PRD 原文与 A 的 `template_defaults.json` 最终字段（到位后仅改字段映射，不动功能）