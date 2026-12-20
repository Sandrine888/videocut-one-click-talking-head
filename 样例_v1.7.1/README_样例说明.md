# D v1.7.1 返修样例说明（2026-12-20）

对应《D进阶版核验_2026-12-20》第 6 项：原素材、开关效果对照、参数、重点时间点、预期表现。
素材为本地测试视频《微信视频2026-11-26_231213_886.mp4》（1280x720/30fps）第 24–35s 摘录，
仅团队内部验收用，不外发。全部产物可用 `python 样例_v1.7.1/gen_samples.py --src <原片>` 复现，
机器可读参数与跟踪报告见 `reports.json`。

## 1. 单人移动 + 跟拍（核验 #3 相关）

| 文件 | 参数 | 时间点 | 预期表现 |
| --- | --- | --- | --- |
| `src_clip.mp4` | 原片 6s 摘录（t=24s 起） | — | 对照基准 |
| `mover.mp4` | 取景框 6s 内右移 300px（人物相对画面左移） | 0–6s | 模拟主体横移 |
| `mover_pad.mp4` | `fit_video(mode="auto")`，横转竖 720x1280 | 0/2/4/6s | 裁切窗口随人物平滑左移（reports 里 `direction=right_to_left`、18 个轨迹点单调递减），人物始终不出框、无跳动 |
| `mover_noface.mp4` | 同上但 `VIDEOCUT_FACES=off` | 0–6s | 无跟拍，人物在末段贴近画面边缘，作为关闭态对照 |

## 2. 字幕 + 金句上浮（核验 #2）

| 文件 | 参数 | 时间点 | 预期表现 |
| --- | --- | --- | --- |
| `quote_on.mp4` | `effects.quote_ms=150`；第 2 条 `quote=True` | 2.6–5.4s（金句「坚持就是胜利。」） | 金句只上浮一次、只有一组淡入（ASS 内 `\move`、`\fad` 各出现 1 次，`quote_on.ass` 可直接核对）；无二次淡入闪烁 |
| `quote_off.mp4` | 同一字幕不传 `quote_ms` | 2.6–5.4s | 普通淡入，无位移 |

## 3. 总结卡滑入 vs 静态（核验 #1/#5）

| 文件 | 参数 | 时间点 | 预期表现 |
| --- | --- | --- | --- |
| `card_slide.mp4` | `summary_cards(anim_ms=300, duration_ms=2600)` | 2.60s 起自左侧滑入，2.90s 到位，5.20s 结束 | 只写 `\move`（`summaries.ass` 可核对）；meta 回报 slide_ms=300 为执行后有效值 |
| `card_static.mp4` | 同一卡 `anim_ms=0` | 2.6s 直接出现 | 只写 `\pos`，位置与滑入终点一致 |

真实渲染位移的自动化对账见单测 `test_summary_card_slide_renders_real_displacement`
（纯色底 2.04/2.16/2.36/2.52s 四点像素包围盒中心 17.5→72→135→135）。

## 4. 多人交叉跟拍（核验 #3）

| 文件 | 参数 | 时间点 | 预期表现 |
| --- | --- | --- | --- |
| `duet_cross.mp4` | 同一张脸复制两份，t=3s 处左右对穿（合成交叉走位） | 0–6s | 双人交叉素材 |
| `duet_multi.mp4` | `fit_video(mode="multi")` | 0/1.5/3/4.5s | 状态 `tracked_multi`；横坐标全程 146–162 小幅跟随，**不出现 80/296 式来回翻**（`reports.json` 的 `duet.points_px` 可逐帧核对） |

身份锁定规则（`framing._subject_series`）：IoU≥0.3 视为同一主体；换人需另一脸连续 2 个采样主导且与当前主体 IoU<0.15；大幅往复横跳直接判 `unstable_track` 回退 pad。
注意：`multi` 跟踪的是**视觉主导人物**，不等于「正在讲话的人」，与 C 说话人信息的对应需上层显式传入。

## 5. 推入 / 遮罩转场，方向可选（核验 #4）

| 文件 | 参数 | 时间点 | 预期表现 |
| --- | --- | --- | --- |
| `transition_push_left.mp4` | `apply_transitions(mode="push", fade_ms=300, direction="left")` | 2.30s、4.60s 两处边界 | 新内容自左推入 |
| `transition_push_right.mp4` | 同上 `direction="right"` | 同上 | 新内容自右推入（方向已可选，不再是固定向左） |
| `transition_wipe_left.mp4` / `transition_wipe_right.mp4` | `mode="wipe"` 两方向 | 同上 | 遮罩擦除方向可选 |

四段时长均为 3×2.6−2×0.3=7.200s；重叠只扣一次（`reports.json` 含每段 plan）。

## 6. 字体一致性（核验清单「随包字体」人工项）

`../fonts_compare.png`（项目目录样例_v1.7 内同名文件）：同一句「饕餮麒麟龘靐齉 商用字体核对 1234567890」
分别用思源宋体/霞鹜文楷/MiSans/得意黑/猫啃珠圆体渲染，字形各异、无豆腐块。
菜单→预览→导出的一致性属 E 人工清单第 1 条，需在 B 的下拉接入 manifest 后联调。

## 与核验清单的对应

- #1 滑入：动静卡分离 + 渲染位移单测；本目录含人眼对照成片。
- #2 双淡入：`quote_on.ass` 每事件 `\fad` 恰 1 组；单测断言标签数量。
- #3 换人跳动：`duet_multi.mp4` + 单测（波动框不跳、往复振荡判 `unstable_track`）。
- #4 贯通：`fit_mode=multi` 已入 web.py/pipeline.py/CLI/页面下拉白名单；转场方向已可选。
  API 侧 `transition/quote_ms/anim_ms` 字段透传需 B 适配层联调（契约见 docs）。
- #5 元数据：`slide_ms/duration_ms` 输出执行后有效值（900→600 单测覆盖）。
- #6 样例：本目录。
