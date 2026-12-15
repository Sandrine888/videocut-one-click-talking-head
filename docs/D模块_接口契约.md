# D 模块 · 跨模块接口契约 v1.4

> 目的：D（视频动效）与 A（模板配置）/ B（剪辑）/ C（字幕断句）/ E（合成导出）配对。
> 实现位置：`videocut/render/effects.py`（Python）；CLI：`python -m videocut.render.effects`。
> 所有输入均为 JSON 可序列化对象；D 只读不改 C 的文本、只读 A 的配置。
> v1.3（2026-12-01）：按 PRD 验收报告修复换行保真、自检有效性、高亮跨行、错误契约四项。
> v1.4（2026-12-07）：按新版分工说明新增横竖屏缩放/裁切（`crop_plan`/`fit_video`，`render(fit=...)`、CLI `--fit`）。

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
- 每条字幕先按 `\N` 拆成 C 的行，再**逐行**按 `chars_per_line` 折行；某行折行后若总行数 > `max_lines`，D **不改 C 文本**，直接抛 `InputError`，把问题退回 C 侧重新断句。
- 输出 ASS 落盘后重新解析，`\` + 去标签后的可见文本应与归一化后的 `text` 完全一致（含每一处 `\N`）。

### 1.2 `template` —— A 的模板配置（必填，dict 或 JSON 文件路径）

缺字段自动用 `DEFAULT_TEMPLATE` 补齐；完整字段与默认值见 `effects.DEFAULT_TEMPLATE`
（与 `videocut/render/template_defaults.sample.json` 一致）。**v1.3：合并前先递归校验嵌套结构——默认值为对象的键（如 `effects`、`colors`、`safe_area`、`font`），用户若传 `null`/列表/字符串等非对象，立即抛 `InputError`，不再漏到深层炸出裸 `TypeError`。** 关键字段：

| 字段 | 类型 | 单位/取值 | 非法时行为 |
|---|---|---|---|
| `orientation` | str | `portrait` / `landscape` | 抛 `InputError` |
| `chars_per_line` | {orient: [int, int]} | 每行最少/最多字数 | 抛 `InputError` |
| `max_lines` | int | 行数上限（自检用） | — |
| `safe_area.{left,right,bottom}_pct` | number | 百分比 | — |
| `font.size_portrait` / `size_landscape` | int | PlayRes 像素字号 | — |
| `colors.*` | str | ASS 色 `&HAABBGGRR&` | — |
| `effects.fade_in_ms` | int | **毫秒**，合法区间 80–150 | 越界钳制并打警告；非数字抛 `InputError` |
| `effects.badge.enabled` / `.shrink_when_speaking` | bool | — | — |

### 1.3 `chapters` —— 章节切换点（可选，默认 `None`＝不加角标）

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `start` | float | 是 | ≥ 0，单位秒；整个列表须按 `start` 严格递增 |
| `label` | str | 是 | 非空，角标显示文字 |

CLI 未提供 `--chapters` 时 D 用 `auto_chapters(segments)` 自动生成（每节约 ≥12s 口播）。

### 1.4 `video` —— 原片路径（渲染时必填）

str/Path，指向存在的 MP4（或 ffmpeg 可解码文件）。分辨率用于判定横竖屏
（宽 ≥ 高 → landscape），可用 `orientation` 参数覆盖 `"auto"`。

## 2. 输出约定

### 2.1 `render_ass(segments, template=None, chapters=None, out_path=None, effects_on=True) -> str`

只要字幕、不碰视频。**返回 ASS 文件路径（str）**。`out_path` 缺省写
`effects_output/light.ass`（或 `noeffects.ass`）。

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
`render_pair`（返回两版路径 dict）/ `check_frames`（返回报告 dict）。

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
- C：`segments` 若带毫秒整数时间戳，请在 C→D 边界换算成秒 float（D 不做单位猜测）。
- E：若 E 统一负责烧录，用 `render_ass` 拿 ASS 即可，不必调 `render`。
