# A · 字幕字体、配色与排版

请保留现有模板，把字体、颜色和排版做成能独立调整的选项。用同一段字幕演示每次修改的效果。

[拾言剪辑仓库](https://github.com/Sandrine888/videocut-one-click-talking-head) · 分工基线 `main@755255b` · 文件路径均相对仓库根目录。编号沿用 12 月 16 日需求清单，06a 指配乐听不到，06b 指选曲与预览。以下为待办，参数建议供联调时验证。

## 第一阶段 · 基础版

请先完成本阶段并交 E 验收。快剪模式需在断网且未配置 API 时可用。

### 修改文件与任务

- [ ] **10｜解决不同字体看起来一样。** 修改 `videocut/subtitle_style.py` 的 `normalize_font_name`、`load_style` 和 `preview_style`，核对请求字体、实际加载字体、字重及回退。核查 `videocut/presets/fonts/` 的字体资源和授权。保留“跟随模板”，提供黑体、宋体、圆体样张，缺失或缺字时提示实际替代字体。不要把粗细当作不同字形。
- [ ] **15｜保留模板，增加独立配色。** 在 `videocut/subtitle_style.py` 的 `load_template` 合并模板默认值和用户自选值。在 `videocut/presets/` 保留 default、bold_short、clean_box、minimal、mint、white、gold 七个 ID。修改 `videocut/webui/index.html` 中 edit-font、looks、size、pos 所在面板，以及 `videocut/webui/studio.css` 对应样式。增加字体、字重、配色、四个单色选择器、HEX 输入、底板不透明度、单项恢复和恢复模板。
- [ ] **15｜所见即所得。** 在 `videocut/webui/studio.js` 中只改模板样张和 `paint` 的样式绘制部分，消除底板固定黑色，描边宽度为零时不画描边。给 E 提供面板读写方法。让换色保留字形、字号、距底边和动效，切模板时保留用户明确指定的值。提供动效关闭选项，D 负责动画。
- [ ] **14、16 协作｜排版和卡片。** 在 `videocut/subtitle_style.py` 的 `layout_cue`、`check_layout`、`build_ass` 和 `videocut/output/styled.py` 的 `prepare_subtitles` 核对单行接续、双行排版和底板。按 C 的词组边界排版，给 D 提供重点摘要的样式与安全区。

### 首批配色建议

任一模板都可套用任一配色，再单独改色。表中最后一列是底板颜色与不透明度。

| 配色 | 正文 | 高亮 | 描边 | 底板 |
|---|---|---|---|---|
| 暖白金黄 | #FFF9EE | #FFDA66 | #201B18 | #201B18 · 0% |
| 深海薄荷 | #F5FFFF | #65F2CE | #092D37 | #092D37 · 65% |
| 纸白墨蓝 | #14253B | #A33618 | #FFFFFF | #FFF8EA · 94% |
| 夜幕冰蓝 | #FFFFFF | #89D9FF | #09172F | #09172F · 75% |
| 梅紫浅桃 | #FFF5FB | #FFB3C6 | #34182F | #34182F · 80% |

### 验收与交接

- [ ] 用“实践队走访了 12 个社区”固定模板、颜色和字号，只换黑体、宋体和圆体。中文与数字样张可辨，精修预览和烧录结果一致。模拟缺字体后有提示，不能显示成已成功应用原字形。
- [ ] 在黑底模板上换宋体、套纸白墨蓝、改高亮色、保存、重启、再导出。核对全部值和截图。恢复模板可回到原黑底，另一个任务不被改动。逐一打开七个旧模板和旧草稿。
- [ ] 用 1280×720、720×1280 各测一次，字号 75% 和 125% 下不裁字，长句有可读的换行或接续方案。关闭动效后逐帧无残留。
- [ ] 将模板 ID、字体及回退、文字色、高亮色、描边、底板色和透明度、自选值与默认值的区别交给 B、D、E。附同帧预览与 MP4 截图。
- [ ] 补测并运行 `python -m pytest -q tests/test_role_a_presets.py tests/test_subtitle_style.py tests/test_style_integration.py`。

## 第二阶段 · 进阶版

基础版 01–16 完成并通过 E 的真人验收后启动。保留基础版入口和旧草稿兼容性。

### 修改文件与任务

- [ ] 在 `videocut/presets/` 新增三种布局配置，在 `videocut/subtitle_style.py` 的 `list_presets`、`load_template`、`layout_cue`、`check_layout` 接入。与 B 对齐 `/api/presets?studio=1` 返回值，保留旧 ID。
- [ ] **观点金句**用一行引文和短强调条。**教程步骤**把序号、步骤标题、正文分层，避开操作区域。**人物访谈**用姓名标签和左右对齐区分说话人，允许手动更正，身份不明时用中性标签。
- [ ] 在 `videocut/webui/index.html`、`videocut/webui/studio.css` 的样式面板以及 `videocut/webui/studio.js` 的样张和绘制部分接入。复用基础版的字体、配色和恢复功能。向 D 提供锚点与占用范围，向 E 提供预览样张。

### 验收与交接

- [ ] 三套布局使用同一字体和单色仍可辨认。双人轮换时姓名与台词对应，长姓名不遮脸，步骤编号不挤掉正文。
- [ ] 横竖屏各导出一版，检查切换布局、改字、保存重开、关闭动效后的预览和烧录。七个旧模板仍可用。
- [ ] 在 `tests/test_role_a_presets.py`、`tests/test_style_integration.py` 增加新布局、长文本和旧草稿兼容用例，交 E 三组同帧对照图。

### 请回传

提交号、改动文件、测试命令及结果、样例与操作步骤、未通过项和需要协作的接口。请给 E 标明对照素材和重点复验的时间点。
