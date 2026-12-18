# 拾言剪辑 · A 基础版交接

团队基线 `704b0cd`，个人分支 `role-a/studio-subtitle-controls`。本次覆盖 10、15，配合 14、16。待 E 真人验收基础版 01–16 后再启动进阶版。

## E 复验

1. 在精修页选「室外口播 · 半透明黑底」，保持字号 100%、距底边 15%，字幕为「实践队走访了 12 个社区」。关闭字幕动效，分别选择思源黑体、宋体、幼圆。对照 1.00 秒的中文笔画、数字 12、底板边缘。浏览器与 libass 的抗锯齿有细微差异。
2. 回到宋体，套「纸白墨蓝」，将高亮改为 `#0066BB`。保存本机草稿，在相同浏览器、端口和任务重开，重新生成。预期正文 `#14253B`、描边宽 0、底板 `#FFF8EA` 94%。单项恢复高亮回到 `#A33618`，恢复模板回到黑底 68%。确认另一任务未变化。
3. 依次打开 default、bold_short、clean_box、minimal、mint、white、gold。检查无 subtitle_style 的旧草稿。切模板保留自选，切配色只重置四个颜色和底板不透明度。用缺少幼圆的机器检查回退提示，宋体输入「𠀀」核对导出警告。
4. 横竖屏 1280×720、720×1280，各用 75% 和 125%。自动测试的静态灰底在 0–0.49 秒显示单行、0.50–0.99 秒显示满宽双行，检查同一条内每帧相同且边距内没有字。C 已分行时按原行和原时间输出。未分行的静态输入保留词组换行。超限时查 layout.json，不自动更改时间轴。

## 接口与文件

- A 的 `videocut/subtitle_style.py` 定义模板、五套配色和样式校验。合并顺序为模板、配色、单项。底板使用 RoleAShadow，RoleA 单独绘制文字和描边。内置思源黑体 Medium、Bold 随包保留 presets/fonts/OFL.txt。宋体、幼圆等只按本机安装情况使用，不分发系统字体。系统字体的加粗可能是合成字重。
- E 的面板入口为 `videocut/webui/index.html`、`studio.css`、`studio.js`。用 `readSubtitlePanel()` 读取，用 `writeSubtitlePanel(options)` 写入后调用 `paint()`。编辑器的保存、还原和重烧共用这两个方法。字体空字符串跟随模板。字号和距底边沿用原数字字段。
- B 的 `videocut/web.py` 在 `/api/presets?studio=1` 返回 presets、palettes、fonts。`pipeline.py` 在 effective_config.json 的 options 中保留请求，template 中记录合并值。新字段 subtitle_style 只记录明确选择，省略时兼容旧任务。可用字段为 palette、font_weight（500/700）、text_color、accent_color、outline_color、box_color（#RRGGBB）、box_opacity（0–1）、effects（布尔）。示例见下。
- D 的 `videocut/team_adapters.py` 保留静态高亮，关闭字幕动效时去掉字幕及其底层淡入，独立片头不受影响。layout.json 的 preview 提供 requested_font、font、font_warning、font_weight、颜色、描边和 summary_safe_rect（左、上、右、下，输出像素，供摘要避开字幕，仍需 D 结合人脸位置）。`videocut/media.py` 在 processing.json 记录 render_fonts 和 missing_glyphs，缺字在导出后提示。

```json
{"preset":"clean_box","font":"SimSun","subtitle_scale":100,"subtitle_bottom":15,"subtitle_style":{"palette":"纸白墨蓝","accent_color":"#0066BB","effects":false}}
```

## 本机验证

- `python -m pytest -q tests/test_role_a_presets.py tests/test_subtitle_style.py tests/test_style_integration.py` 通过 52 项及 4 个子测试。新增用例位于 test_role_a_presets.py 和 test_style_integration.py。
- `python -m pytest -q -rs tests` 通过 337 项及 4 个子测试。环境缺少 cv2、pypinyin，跳过人脸与拼音相关的 2 项。
- Edge 使用固定字幕和本地测试任务验证面板、旧格式选项、保存和重载、任务隔离、字体回退。用固定转写和真实短片跨进程重烧，核对成片及日志。覆盖的是样式链路，未复测语音识别准确率、全量历史草稿迁移或跨机器验收。真人素材和对照截图仅在本机交接包中，未上传仓库。
