# D 模块 · 跨模块接口契约 v1.7.2

> 目的：D（视频动效）与 A（模板配置）/ B（剪辑）/ C（字幕断句）/ E（合成导出）配对。
> 实现位置：`videocut/render/effects.py`（Python）；CLI：`python -m videocut.render.effects`。
> 所有输入均为 JSON 可序列化对象；D 只读不改 C 的文本、只读 A 的配置。
> v1.3（2026-12-01）：按 PRD 验收报告修复换行保真、自检有效性、高亮跨行、错误契约四项。
> v1.4（2026-12-07）：按新版分工说明新增横竖屏缩放/裁切（`crop_plan`/`fit_video`，`render(fit=...)`、CLI `--fit`）。
> v1.5（2026-12-15）：按下一阶段分工——动效尊重 A 多套预设（`accent_terms` 选词、`chapter_badge_ms` 角标时长封顶）、新增高亮元数据 `highlight_word` 输出，供前端叠加层「预览=成片」同步。
> v1.6（2026-12-18）：按 01_基础版分工——配乐混音修复与选曲目录（§6）、片段转场（§7）、字幕动效开关（§8）、章节/已讲重点卡片元数据（§9）。
> v1.7（2026-12-20）：按 02_进阶版与 B 快剪验收清单——随包字体与字体解析（§11，A-1）、中文数字高亮（§12，D-1）、金句上浮/方向推入遮罩/总结卡滑入/多人跟拍（§13）。

## 1. 输入约定

**时间单位总则：字幕/章节时间一律「秒」（float，s）；动效时长一律「毫秒」（int，ms）。**

### 1.1 `segments` —— C 的字幕片段列表（必填，非空）

| 字段 | 类型 | 必填 | 约束 | 说明 |
|---|---|---|---|---|
| `index` | int | 否 | ≥1，缺省自动按 1 起补号 | 段落序号 |
| `start` | float | 是 | ≥ 0，单位秒 | 出现时间 |
| `end` | float | 是 | > `start`，单位秒 | 消失时间 |
| `text` | str | 是 | 非空 | C 断句后的最终文本（含标点）；**D 不改内容、不改 C 已排好的分行**，只加特效标签。分行写法见 §1.5 |

### 1.5 分行保真规则（v1.3 新增）

- 输入 `text` 里 C 已排的分行，无论写成真实换行 `\n` 还是字面转义 `\N`，D 都统一归一为 ASS 分行符 `\N` 并**原样保留**，绝不合并成一行，也不在 `\N` 中间切断。
- 每条字幕先按 `\N` 拆成 C 的行，再**逐行**按语言对应的行长折行：中文用
  `chars_per_line`，英文用 `english_chars_per_line`；某行折行后若总行数 > `max_lines`，
  D **不改 C 文本**，直接抛 `InputError`，把问题退回 C 侧重新断句。
- `manual_text=true` 时（B 的人工重烧）D 不做折行、不检查 `max_lines`，人工文本和分行
  原样进入 ASS，以满足“人工修改长度不限制”的要求；空文本仍由输入校验拒绝。
- 输出 ASS 落盘后重新解析，`\` + 去标签后的可见文本应与归一化后的 `text` 完全一致（含每一处 `\N`）。

### 1.2 `template` —— A 的模板配置（必填，dict 或 JSON 文件路径）

缺字段自动用 `DEFAULT_TEMPLATE` 补齐；完整字段与默认值见 `effects.DEFAULT_TEMPLATE`
（与 `videocut/render/template_defaults.sample.json` 一致）。**v1.3：合并前先递归校验嵌套结构——默认值为对象的键（如 `effects`、`colors`、`safe_area`、`font`），用户若传 `null`/列表/字符串等非对象，立即抛 `InputError`，不再漏到深层炸出裸 `TypeError`。** 关键字段：

| 字段 | 类型 | 单位/取值 | 非法时行为 |
|---|---|---|---|
| `orientation` | str | `portrait` / `landscape` | 抛 `InputError` |
| `chars_per_line` | {orient: [int, int]} | 中文每行最少/最多字数 | 抛 `InputError` |
| `english_chars_per_line` | [int, int] | 英文每行最少/最多字符数 | 抛 `InputError` |
| `max_lines` | int | 行数上限（AI 生成；人工重烧跳过） | — |
| `manual_text` | bool | 人工重烧模式：不折行、不限制行数 | 抛 `InputError` |
| `safe_area.{left,right,bottom}_pct` | number | 百分比 | — |
| `font.size_portrait` / `size_landscape` | int | PlayRes 像素字号 | — |
| `colors.*` | str | ASS 色 `&HAABBGGRR&` | — |
| `effects.fade_in_ms` | int | **毫秒**，合法区间 80–150 | 越界钳制并打警告；非数字抛 `InputError` |
| `effects.badge.enabled` / `.shrink_when_speaking` | bool | — | — |
| `accent_terms`（兼容键名 `glossary`，顶层） | list[str] | v1.5：A 预设的高亮词表，**列表顺序即优先级**（与 A `_accent_span` 口径一致）。未配置时沿用 D 内置样例词表→数字兜底；配置后不再数字兜底（避免 D 单方面高亮） | 非字符串列表或含空白项抛 `InputError` |
| `chapter_badge_ms`（顶层，亦支持 `effects.` 下） | int | v1.5：章节角标显示时长上限（毫秒），默认 **1200**（A `template_defaults.json` 同值）。角标不再占满整个章节 | 非正数/非数字抛 `InputError` |

### 1.3 `chapters` —— 章节切换点（可选，默认 `None`＝不加角标）

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `start` | float | 是 | ≥ 0，单位秒；整个列表须按 `start` 严格递增 |
| `label` | str | 是 | 非空，角标显示文字 |

角标语义（v1.5）：轻动效版**每个章节恒生成 1 个角标**（数量=章节数，含最后一章与超短
章节，不再因时间窗为负被丢弃）；显示时长封顶到 `chapter_badge_ms`（默认 1200ms），
从 `start` 起显示后自动消失，不再占满整章直至下一章节——与 B `build_d_effects` 的
`chapter_count_changed` / `chapter_duration_exceeded` 两项契约检查严格兼容。

CLI 未提供 `--chapters` 时 D 用 `auto_chapters(segments)` 自动生成（每节约 ≥12s 口播）。

### 1.4 `video` —— 原片路径（渲染时必填）

str/Path，指向存在的 MP4（或 ffmpeg 可解码文件）。分辨率用于判定横竖屏
（宽 ≥ 高 → landscape），可用 `orientation` 参数覆盖 `"auto"`。

## 2. 输出约定

### 2.1 `render_ass(segments, template=None, chapters=None, out_path=None, effects_on=True, meta_path=None) -> str`

只要字幕、不碰视频。**返回 ASS 文件路径（str）**。`out_path` 缺省写
`effects_output/light.ass`（或 `noeffects.ass`）。`meta_path`（v1.5）给出时同步写
高亮元数据 JSON（结构见 §2.6；`effects_on=False` 时 `highlight_word` 全为 `null`）。
轻动效版 ASS 的 `[Script Info]` 恒内嵌 `D-Highlights: <单行 JSON>`，与 `meta_path`
落盘内容逐字一致——B 的 `d_raw.ass` 无需额外参数即可携带元数据。

### 2.2 `render(video, segments, template=None, chapters=None, out_dir="effects_output", orientation="auto", run_check=True, fit="off") -> RenderResult`

顶层配对入口，**返回渲染结果对象** `RenderResult`（dataclass，可 `.to_dict()`）：

`fit`（v1.4）：横竖屏互转开关——`off`（默认，按原片方向烧录）/ `crop`（裁切铺满，保人物）
/ `pad`（缩入黑边）/ `auto`（能裁则裁，否则黑边）。非 off 时在烧字幕前先跑一次
`fit_video`，用转换后的中间片继续动效链路，时长与音频不变。

| 字段 | 类型 | 说明 |
|---|---|---|
| `orientation` | str | 实际使用的方向（auto 判定后） |
| `video` | str | 输入原片路径 |
| `ass_light` / `ass_noeffects` | str | 两版 ASS 路径（时间轴逐条一致） |
| `mp4_light` / `mp4_noeffects` | str | 两版成片路径（H.264 + AAC copy，时长不变） |
| `report_path` | str \| None | 自检报告 JSON（`run_check=False` 时 None） |
| `checks` | dict | `{"face_block": int, "edge_touch": int, "over_two_lines": int}`（按违规帧数计） |
| `valid` | bool | 自检报告是否逐条覆盖有效（`run_check=False` 时恒为 True） |
| `fit` | dict \| None | 缩放/裁切方案（`fit="off"` 时 None）；含 `mode`/`filter`/`crop`/`subject_kept`/`video` |
| `highlight_meta` | str \| None | v1.5：`<out_dir>/d_highlights.json` 路径（与轻动效 ASS 内嵌元数据一致），供 E 前端叠加层同步高亮 |
| `.ok` | property | bool，checks 全 0 **且** `valid` 为真才通过 |

### 2.4 `check_frames` 报告结构（v1.3 有效性强化）

自检报告除 `checks` 外新增逐条覆盖记录，**调用方不得只看 `checks` 判通过**：

| 字段 | 类型 | 说明 |
|---|---|---|
| `frames_expected` / `frames_extracted` | int | 计划抽帧数 / 实际成功抽帧数 |
| `valid` | bool | 每条字幕都至少被 1 帧覆盖才为真 |
| `coverage.per_segment` | list | 每条字幕：`{start_s, end_s, frames, text}` 覆盖帧数记录（AC5） |
| `coverage.uncovered` | list | 无任何抽帧覆盖的字幕条目 |

媒体不可用不再静默返回零违规：视频不存在或 ffprobe 读不出时长抛 `MediaError`；
抽帧全部失败抛 `RenderError`。

### 2.5 横竖屏缩放/裁切（v1.4，分工说明：处理缩放裁切、确保人物不被裁掉）

**`crop_plan(src_w, src_h, dst_w, dst_h, mode="auto") -> Dict`** —— 纯几何、可单测，不碰文件。
人物保守区 `SUBJECT_BOX = (0.31, 0.14, 0.69, 0.55)`（归一化：中央 38% 宽 × 14%–55% 高，覆盖近景人像头顶、头发、双耳与双肩）。
返回：

| 字段 | 类型 | 说明 |
|---|---|---|
| `mode` | str | `scale`（同比例仅缩放）/ `crop`（裁切铺满）/ `pad`（缩入黑边）/ `blurpad`（模糊背景保完整画面） |
| `filter` | str | 可直接喂 ffmpeg `-vf` 的滤镜链 |
| `crop` | [x,y,w,h] \| None | 裁切窗口；pad/blurpad/scale 时 None |
| `subject_box_px` | [x,y,w,h] | 保守区像素坐标，供调用方核验 |
| `subject_kept` | bool | 保守区是否完整落在窗口内 |

- `mode="crop"`：裁切窗口偏移保证 `subject_box_px` 完整保留；保守区宽/高超过窗口时（如 16:9→9:16 窗口仅 31.6% < 38%）`subject_kept=False`（不隐瞒）。
- `mode="pad"`：`scale=..:force_original_aspect_ratio=decrease,pad=..`，人物必然不裁。
- `mode="blurpad"`：模糊放大原画铺满背景 + 清晰原画居中叠加，人物必然不裁且观感优于纯黑边。
- `mode="auto"`：`crop` 能保人则裁，否则回退 `pad`。
- 尺寸非法或 `mode` 非 crop/pad/blurpad/auto 抛 `InputError`。

**`fit_video(video, out_path, target, mode="auto") -> Dict`** —— 落地执行：读原片分辨率→`crop_plan`→单次 ffmpeg（`-c:a copy`，不改时长/帧率）。`target` 取 `"portrait"`/`"landscape"`（对应 1080×1920 / 1920×1080）或 `(w, h)`。已是目标画幅则 `skipped=True` 原样返回。视频缺失/读不出分辨率抛 `MediaError`；ffmpeg 失败或缺失抛 `RenderError`。

> 说明：`fit` 只在烧字幕**之前**做一次画幅归一，动效（F1–F5）与两版对照逻辑完全不变。

### 2.3 底层函数（保留，供细粒度调用）

`load_template` / `build_ass`（返回 `pysubs2.SSAFile`）/ `burn` /
`render_pair`（返回两版路径 dict，v1.5 起附 `meta` 键）/ `check_frames`（返回报告 dict）。

### 2.6 高亮元数据 `highlight_word`（v1.5 新增，分工：避免「预览没高亮、成片突然变色」）

**`highlight_metadata(segments, template=None) -> List[Dict]`** —— 纯函数，与
`build_ass` 完全同一选词口径（含「词跨 C 分行或超单行字数则放弃高亮」约束）。返回：

```json
[{"index": 2, "start": 3.2, "end": 6.0, "text": "今天聊聊 FunASR 的用法。",
  "highlight_word": "FunASR"}]
```

时间为秒 float；`highlight_word` 为 `str | null`；`text` 为分行归一（`\N`）后的正文。

三个出口，内容逐字一致：
1. **ASS 内嵌**：轻动效版 `[Script Info] D-Highlights = 上述数组的单行 JSON`
   （`render_ass` 产出的 `d_raw.ass`、`render` 的 `ass_light` 均含）；
2. **sidecar**：`render_ass(meta_path=...)` / `render()` / `render_pair()` 落盘
   `d_highlights.json`，外层为 `{"schema_version": 1, "owner": "D",
   "generated_by": "...", "highlights": [...]}`（与 `d_contract.json` 同款头部）；
3. **`RenderResult.highlight_meta`**：sidecar 路径。

**给 E 的用法**：播放器叠加层按 `index`（或 start/end）对齐字幕条，读
`highlight_word` 着色，即可与成片逐条一致。**给 B 的提醒**：`map_d_template`
目前未把 A 的 `accent_terms`、`chapter_badge_ms` 转发进 `d_template`——不转发时
D 按内置样例词表+数字兜底选词、角标按默认 1200ms 封顶（与 A 默认值一致，契约可过；
但 A 换预设词表后成片高亮将与 A 静态预览不一致）。建议 B 在 `map_d_template` 中补两行
透传，D 侧零改动即自动尊重 A 预设词表。

## 3. 错误处理

所有异常继承 `EffectsError`，消息为中文、含定位信息（下标/路径/stderr 尾部）：

| 异常 | 基类 | 触发条件 | 调用方建议 |
|---|---|---|---|
| `InputError` | ValueError | 字段缺失/类型错/`end<=start`/负时间/空 segments/chapters 非递增/template 非法（含嵌套小节非对象）/折行超 `max_lines`/SRT·JSON 读取失败 | 把消息转给使用者修正输入，可重试 |
| `MediaError` | RuntimeError | 视频不存在；ffprobe 读不出分辨率或时长（含 `check_frames` 收到损坏视频） | 检查路径与文件完整性 |
| `RenderError` | RuntimeError | ffmpeg 烧录失败（含 stderr 尾部）；ASS 落盘失败；抽帧全部失败 | 检查 ffmpeg 是否在 PATH、磁盘可写 |

高亮规则补充（v1.3）：高亮词作为**不可分割整体**参与折行——放不下整词挪到下一行；
若该词横跨 C 已排好的分行或本身超过单行字数，则**放弃高亮**，绝不为加高亮而拆词或拆行。
每条 Dialogue 的高亮颜色标签恒 ≤1。

高亮选词口径（v1.5）：A 预设给了 `accent_terms` 时**按列表顺序**取第一个在正文出现的
词（与 A `_accent_span` 一致），且不再数字兜底；未给时维持 D 原规则（样例词表最早出现
优先，其次数字）。实际选中的词逐条经 §2.6 元数据对外暴露。

CLI 退出码：`0` 成功；`1` 自检有违规；`2` 上述接口错误；`64` 命令行参数用法错误。

## 4. 调用示例

```python
from videocut.render import effects as fx

# 只要 ASS（给 E 自行烧录）
ass_path = fx.render_ass(segments, template=tpl_dict, chapters=chapters)

# 完整渲染（对照两版 + 自检）
result = fx.render("input.mp4", segments, template=tpl_dict,
                   chapters=chapters, out_dir="out")
if not result.ok:
    print("自检违规:", result.checks)
print(result.to_dict())
```

CLI：

```bash
python -m videocut.render.effects --video x.mp4 --srt x.srt --template tpl.json --out out
python -m videocut.render.effects --video x.mp4 --segments segs.json --chapters chaps.json
# v1.4 横竖屏互转（先把原片缩放/裁切到目标画幅再烧字幕）：
python -m videocut.render.effects --video 横片.mp4 --srt x.srt --orientation portrait --fit auto
```

## 5. 待与其它模块确认的事项

- A：`template` 最终字段名若有出入，只需在 `load_template` 里做一层映射，D 功能不动。
  v1.5 预设接入后请确认：高亮词表键名 `accent_terms`、角标时长键名 `chapter_badge_ms`
  （与 `template_defaults.json` 同名即可，D 直接读）。
- B：**建议在 `map_d_template` 中转发 `accent_terms` 与 `chapter_badge_ms`**（各一行，
  D 侧零改动即尊重 A 预设）；`build_d_effects` 现有契约检查与 v1.5 行为完全兼容，
  另可直接读 `d_raw.ass` 内嵌 `D-Highlights` 或复制 `d_highlights.json` 给前端。
- C：`segments` 若带毫秒整数时间戳，请在 C→D 边界换算成秒 float（D 不做单位猜测）。
- E：若 E 统一负责烧录，用 `render_ass` 拿 ASS 即可，不必调 `render`。前端实时叠加层
  的高亮词请读 §2.6 元数据（按 `index` 对齐），不要自行重新选词。

## 6. 配乐混音与选曲（v1.6，06a/06b）

实现位置：`videocut/studio.py`（目录/合成/混音图/预览）+ `videocut/media.render_video`（导出）。

**根因修复（06a）**：旧 `score()` 峰值×1150 实测约 **-39 LUFS**，比响度归一后人声（-16 LUFS）低 23dB，混音后听不见。现按目标 RMS 电平合成归一，实测三条曲目 **-26 ~ -31 LUFS**，混音报告可直接核对。

| 接口 | 签名 | 说明 |
|---|---|---|
| `TRACKS` / `TRACK_IDS` | 常量 | 首批三首：`bright`轻快 / `calm`舒缓 / `restrained`克制。全部 **numpy 原创和弦合成**，无第三方素材、可自由分发；循环无缝（首尾样本连续） |
| `score(path, track="bright", seconds=16, sr=48000)` | → path | 未知曲目抛 `ValueError`；输出单声道 48k WAV，RMS 钳到曲目声明电平 |
| `music_settings(value)` | bool/dict → dict | `True/False/None/dict(track,volume,enabled)` 统一为 `{enabled, track, volume, gain_db}`；volume 0–1.5（0=关闭），非法抛 `ValueError` |
| `music_graph(duration, voice_filters, settings, *, voice_label, out_label)` | → str | 唯一混音图，导出/预览/试听共用；顺序固定：人声降噪/响度 → aresample → 伴奏电平/淡入淡出 → `amix normalize=0` → limiter |
| `music_preview(video, out_dir, music=True, *, start, seconds, audio_mode)` | → dict | 产出 `preview_voice/accompaniment/mix.m4a` + `music_report.json`（`owner:"D"`，含三段 LUFS 与 `audible`）。混音与 `render_video` 走同一 `music_graph` → 预览=成片 |
| `render_video(..., music: bool|dict)` | v1.6 扩展 | 接受 bool 或 dict；关闭也返回；`audio["music"] = settings`（dict）写入 processing.json，供 B 改字重烧核对参数存活 |

**给 B**：重烧时把 processing.json 的 `audio.music` 原样回传 `render_video(music=…)` 即可保持同配置；`music=True` 兼容旧调用。

## 7. 片段转场（v1.6，05 协作）

实现位置：`videocut/render/effects.py`。

- `transition_plan(durations, mode="cut", fade_ms=200)` → `{"mode","fade_ms","overlaps","fallbacks","total_overlap"}`。默认 **硬切**；`crossfade` 请求值钳制 **120–250ms**；两侧片段太短先缩短（≤40% 短侧时长），不足 60ms 该点回退硬切并记入 `fallbacks`。**overlaps/total_overlap 为成片实际扣除的重叠秒数——B 做变速/时间映射时直接读这两个字段，勿再二次扣时。**
- `apply_transitions(clips, out_path, mode="cut", fade_ms=200)` → `{"video","plan","duration"}`。硬切 concat、叠化 xfade+acrossfade 逐点串联；片段缺失抛 `InputError`，ffmpeg 失败抛 `RenderError`。
- 关闭（默认 `cut`）成片与逐段硬拼逐帧一致、时长不缩水——E 可直接做对照样片。

## 8. 字幕动效开关（v1.6，15 协作）

实现位置：`effects.build_ass` / `load_template`。

- `effects.fade_in_ms`：**0 = 完整关闭**（直接不写 `\fad`，不被 80ms 下限钳制重启）；非 0 越界仍钳 80–150；默认建议值 **100ms**。
- `effects.fade_out_ms`：新增，默认 **0**（B `d_contract` 逐条 `\fad(in,0)` 保持绿）；模板显式给值才启用淡出（建议 80ms），越界钳 80–1000。**B 侧若放宽契约请同步 `team_adapters.build_d_effects` 的 `fade_changed` 检查。**
- 顶层可选 `short_cue_s`（秒）：开启后时长小于该值的字幕淡入淡出 ≤30% 自身时长（淡入不吃短字幕）。**默认不启用**——启用会使 `\fad` 值偏离模板值，B 的 `fade_changed` 契约需同步放宽为 `≤ 模板值`。
- segment 可选 `highlight_at`（float 秒）：词级时间可靠时高亮只在读到该词时刻变色一次（拆为变色前后两个连续事件）；缺失/越界/非法一律回退整条静态高亮。B 不传该字段时事件数量与 v1.5 完全一致。

## 9. 章节卡片与已讲重点（v1.6，16）

实现位置：`videocut/studio.py`、`videocut/framing.py`。

- `cards(...)` 行为不变（片头卡 ~1.2s、段落边界中卡、高层全帧底衬不露字幕），**新增落盘 `folder/cards_meta.json`**：`{"schema_version":1,"owner":"D","offset_ms":片头偏移,"cards":[{label,start_ms,end_ms}]}`——B 的时间轴核对与 E 的可编辑列表同用此文件，与 ASS 同源生成。
- `summary_cards(asset, items, folder, shift_ms=0, video=None, info=None)` → `{"ass","meta"}`：已讲重点单行**静态**总结卡（无入场动画）。item：`{"text": ≤24字单行, "start": C 原话结束时间(秒), "duration_ms":1600, "position":"top|left|right|auto", "enabled":true}`——文本/位置/时长/开关四项 E 可直接编辑后重调用。同时写 `summaries_meta.json`。
- `framing.card_placement(frames, w, h, card_w, card_h, *, preferred)` → `{status, position, x, y}`：候选位 top/left/right(+下半侧位)，避开人脸（含 4% 余量）与底部字幕带；**检测失败/关闭 → status=fallback 用指定/顶部位，绝不猜位；全部被挡 → status=insufficient，调用方须提示「改位或关闭」**。
- 预览=成片：E 叠加层请读 `cards_meta.json` / `summaries_meta.json` 渲染，烧录用同名 ASS，二者同源。

## 10. v1.6 验收补记

- 混音可闻性以 `music_report.json` 为准（voice−music < 20dB 判 audible）；实测 bright -27.9 / calm -30.2 / restrained -33.9，半音量、关曲、换曲在预览与导出均可复现。
- `apply_transitions` 实测 1+2+3s 三片：硬切 6.0s，crossfade 5.6s（0.4s 重叠只扣一次）。
- 回归命令：`python -m pytest -q tests/test_effects.py tests/test_studio.py tests/test_quality.py tests/test_generate_media.py`。

---

## 11. 随包字体与字体解析（v1.7，A-1 修复）

- `videocut/presets/fonts/` 新增随包字体（全部免费商用，原件未改动随仓库分发）：
  思源宋体 `SourceHanSerifSC-Regular.otf`、霞鹜文楷 `LXGWWenKai-Regular.ttf`、
  MiSans `MiSans-Regular.otf`、得意黑 `SmileySans-Oblique.ttf`、
  猫啃珠圆体 `猫啃珠圆体 MaokenZhuyuanTi.ttf`；授权见 `licenses/` 与 `OFL.txt`。
- `manifest.json`：`fonts[] = {file, family(内部字族名), display, weight, style, aliases[], license}`。
  **A/E 字体下拉必须读此清单**，用 `family` 作为烧录值、`display` 作为界面名。
- `subtitle_style.bundled_fonts()` 返回清单；`resolve_bundled_font(name)` 把
  「宋体/SimSun→Source Han Serif SC、楷体→霞鶩文楷、圆体/幼圆→猫啃珠圆体、
  黑体/微软雅黑→Source Han Sans SC、得意黑→Smiley Sans」等映射为内部字族名，
  未知名称原样透传。`load_style(font=...)` 与 `effects._burn_font`（Default/Badge 样式）
  已接入，`render_video` 的 fontsdir 覆盖整个目录。
- 实测（fonts_compare.png）：六种字体烧录字形各不相同，生僻字「饕餮麒麟龘靐齉」
  无豆腐块（缺字由 libass 逐字回退同目录字体）。
- 与 A（main@f371cea）整合：`load_style` 仍保留 A 的 `requested_font`（用户原始输入）
  与 `font_warning`；D 的随包解析下沉在 `resolve_font` 内——命中 manifest 且文件在
  仓库即返回随包字族（无警告），未命中走 A 原系统字体/回退逻辑；
  `available_fonts()` 增列 manifest 字体，不再依赖系统安装。

## 12. 中文数字高亮（v1.7，D-1）

- `pick_highlight_word` 优先级：术语表 → 阿拉伯数字 → **中文数字+量词**
  （`_CN_NUM_RE`，如「十二个」「三十天」；无量词不触发，避免「一切/是否」误高亮）。
- 默认预设（未配置 `accent_terms`）即生效；`highlight_metadata` 与 ASS 同口径。
- 与 C 的联动：C 若已规范化为「12个」走数字规则，本兜底保证 C 未转时成片仍有高亮。

## 13. 进阶版动效（v1.7）

- **金句上浮**：`segments[i].quote=true` + 模板 `effects.quote_ms`（默认 0=关闭，
  建议 150，钳制 80–600）。build_ass 对该条首事件加
  `{\move(半字高下方→原位)\fad(q,0)}`，上浮淡入各一次；非金句条不受影响。
  B 注意：quote 条的 `\fad` 首值变为 quote_ms，审阅/重烧透传即可。
- **方向推入/遮罩过渡**：`TRANSITION_MODES=("cut","crossfade","push","wipe")`；
  push/wipe 默认 300ms、钳制 250–400ms（`MOTION_MS_*`），xfade 用 slideleft/wipeleft。
  实测 3+2+3s 三片 push/wipe 均 7.400s（重叠 0.6s 只扣一次，口径同 crossfade）。
- **总结卡滑入**：`studio.summary_cards(..., anim_ms=300)`（默认 0=静态，兼容基础版）。
  `meta[].slide_ms` 回传 E。
- **多人跟拍**：`framing.tracking(..., allow_multi=True)` 取每帧最大脸跟踪，状态
  `tracked_multi`；`dynamic_plan` 新增 `mode="multi"`；`plan["tracking"]` 增
  `direction`（stationary/left_to_right/right_to_left/none）与 `points_px`
  轨迹（[[秒, x], ...]），供 E 复用。默认 auto/crop 行为不变（多人仍回退 pad）。

## 14. v1.7 验收补记

- 回归命令同上；样例在 `样例_v1.7/`：fonts_compare.png（六字体+生僻字）、
  numeral_quote.mp4（十二个/十二份高亮 + 金句上浮，时码 0.4/2.8/5.2s）、
  transition_push.mp4、transition_wipe.mp4（均 7.400s）。
- 待协作：A 前端字体下拉改读 manifest；C 继续推进数字规范化（D 兜底不冲突）；
  B 透传 quote/audio.music 与转场 mode 参数。

## 15. v1.7.1 返修（对应《D进阶版核验_2026-12-20》）

- **#1 总结卡滑入**：动态卡只写 `\move`、静态卡只写 `\pos`（libass 中二者冲突时
  \pos 生效导致假滑入）。新增真实渲染位移单测（2.04/2.16/2.36/2.52s 像素包围盒
  中心 17.5→72→135→135）。进阶滑入卡默认停留 2500ms（约定 2–4s），滑入时长另受
  ≤卡片时长 1/3 约束（短卡不被动画吞掉）。
- **#2 金句单组淡入**：金句事件不再前置第二个 `ad`——整事件仅一组 `\move` +
  一组 `ad`；淡入关闭时借用 quote_ms 作为唯一淡入；金句段禁用词级 split，
  避免移动落在半截事件上。单测严格断言标签数量。
- **#3 多人跟拍身份锁定**：`_subject_series`（IoU≥.3 关联、换人需连续 2 采样主导
  且 IoU<.15 滞回、遮挡沿用旧框）替代每帧最大脸；往复横跳返回 `unstable_track`
  由 dynamic_plan 回退 pad。**multi 跟的是视觉主导人物，不是说话人**，与 C 说话人
  的对应必须上层显式传入。
- **#4 贯通推进**：`fit_mode=multi` 已入 pipeline.py / web.py / CLI / 页面下拉白名单；
  push/wipe 新增 `direction="left"/"right"`（xfade slideleft/right、wipeleft/right，
  plan 回传生效 direction），不再是固定向左。**剩余缺口在 B**：网页任务字段
  transition.mode/direction/fade_ms、quote 标记、quote_ms、summary anim_ms 的
  API→任务持久化→草稿恢复透传，需 B 适配层联调（字段名以本契约为准）。
- **#5 元数据一致性**：`meta[].slide_ms`/`duration_ms` 一律输出执行后有效值
  （请求 900 → 回报 600）；B/E 可直接对账画面。
- **#6 样例**：仓库内 `样例_v1.7.1/`（README_样例说明.md + gen_samples.py +
  reports.json + 全部对照成片），覆盖单人移动、多人交叉、字幕+总结卡+转场混合、
  四方向转场、字体对照图。

回归：`python -m pytest tests/ -q`（v1.7.1 共 402 passed，1 个既有的环境用例失败与
D 无关）。真实人脸样例需本机装 opencv（`pip install opencv-python-headless`）。

## 16. v1.7.2 边界返修（对应《D进阶版复核_v1.7.1_2026-12-20》）

- **复核#1 持续丢脸回退（高优先级，已修复）**：`_subject_series` 不再给空帧沿用旧框
  ——空采样如实计空，真实检测覆盖率与短暂遮挡保持分开统计。复核复现场景（18 采样
  仅首帧检测到两张脸）实测：`tracking(..., allow_multi=True)` 现返回 `low_coverage`
  + 0 轨迹点，`dynamic_plan` 随之回退 `mode=pad`，不再出现「tracked_multi + 全量轨迹
  + 继续裁切」的误导性成功。新增回归单测：只首帧有人脸、连续长时间漏检、短暂遮挡
  （2 采样）后重新出现仍 `tracked`，另加 `dynamic_plan` pad 回退端到端断言。
- **复核#2 极短卡片动画越界（已修复）**：`summary_cards` 在 `anim_ms>0` 时拒绝
  `duration_ms < CARD_MIN_MS(800)`，报错说明改法；滑入钳制一步到位
  `min(max(120, min(600, anim_ms)), dur//3)`，消除旧写法用 120ms 下限覆盖 1/3 上限的
  缺陷。100/300ms 卡片现直接拒绝而非返回 slide_ms=120；800ms 边界卡滑入 266ms，
  滑入+淡出 < 卡片总时长，meta 与执行一致。静态卡（anim_ms=0）不受影响，保留基础版
  原有自由度。补 100/300/800ms 边界单测。
- **复核#3 网页→导出联调（B 侧缺口，本轮复核证据）**：截至 origin/main f371cea，
  main 内仍无转场贯通相关实现（grep 无 `normalize_transitions`/transition 透传）；
  核验报告所指 `TRANSITION_KINDS=("hard","xfade")` 白名单在整合沙盒 B 侧文件，
  不在 D 分支——push/wipe、quote/quote_ms、anim_ms 的 API→持久化→草稿→导出仍待 B
  适配层联调，字段名以本契约 §13/§15/§16 为准。D 底层能力与样例已就绪。
- **能力命名边界（产品口径，本轮确认）**：`fit_mode=multi` 定位为**视觉主体跟拍**
  （锁定画面视觉主导人物），不是说话人跟拍；页面选项文案「多人跟拍 · 锁定主导人物」。
  与 C 说话人身份的对应关系需上层显式传入后方可宣传「自动跟随正在讲话的人」。
