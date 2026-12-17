# C · 语音识别、纠字与断句

请先定位漏字、多字发生在哪一步，再做纠字、合法重复保护和字幕接续。原始转写要能随时找回，隐藏文字和删除音视频分开处理。

[拾言剪辑仓库](https://github.com/Sandrine888/videocut-one-click-talking-head) · 分工基线 `main@755255b` · 文件路径均相对仓库根目录。编号沿用 12 月 16 日需求清单，06a 指配乐听不到，06b 指选曲与预览。以下为待办，参数建议供联调时验证。

## 第一阶段 · 基础版

请先完成本阶段并交 E 验收。快剪模式需在断网且未配置 API 时可用。

### 修改文件与任务

- [ ] **01｜快读漏字。** 在 `videocut/transcribe.py` 的 `transcribe_video`、`transcribe_with_cache` 和 `videocut/speech_tools.py` 的 `sense_segment` 核查分块边缘、字级时间和缓存。用同稿常速、快读两份录音定位漏字，处理分块交界的漏字与重复。调整配置后避免误用旧缓存。
- [ ] **02｜拖音多字。** 在 `videocut/speech_tools.py` 和 `videocut/text_review.py` 区分一次拖长与两次真实发音。合并错误重复时保留完整发音时间，证据不足时保留原文并提示校对。
- [ ] **07｜的、地、得。** 在 `videocut/text_review.py` 的 `review_subtitle_text` 增加本地语境检查，向 E 提供原字、建议字、所在句及位置。允许接受、拒绝、撤销，保留字级时间。基础版断网可用。
- [ ] **08｜合法重复。** 修改 `videocut/slip_detect.py` 的 `detect_local_suggestions` 和 `videocut/text_review.py`。保护叠词与跨词边界重字，输出可被 B 复用的保护规则，确保合并模型建议后仍生效。给 B 提供轻声、拖尾、下一字的保护区间，协作 04。
- [ ] **09｜术语识别与分句。** 在 `videocut/transcribe.py` 核对热词支持，在 `videocut/subtitle_segmentation.py` 的 `Glossary`、`wrap_text`、`build_subtitle_plan` 保护术语。识别后端不支持热词时提供本地术语建议，不能全局替换“时间”或“对”。
- [ ] **13、14｜语气词隐藏与单行接续。** 在 `videocut/slip_detect.py` 标出可隐藏语气词，在 `videocut/subtitle_segmentation.py` 基于字级时间、标点、阅读速度和 A 的宽度限制拆句。分别输出原文和显示文本，整条隐藏交 B 按 12 处理。保留双行选择，短到读不完时合并或回到双行。
- [ ] **16 协作｜本地重点和章节。** 在 `videocut/text_review.py` 按原句结束和段落停顿提取可选原话，交 D、E 原句、字符范围、结束时间和章节分界。回放时按 B 的剪后时间定位。

### 验收与交接

- [ ] 用人工稿对照修改前后的常速和快读，列出每处漏字、多字及所在时间。至少复测一个跨分块的句子。已识别文字不得在分句、SRT、烧录间丢失。
- [ ] “好——”仅一个字且覆盖尾音，“好，好，我知道了”保留两声。“真真切切”“宣传部部长”原文原声完整且不出现删减建议。真说岔后重说仍能识别旧起句。
- [ ] “认真的态度、认真地讲解、讲得清楚”逐句验，正确句不误改，纠字前后时间一致。“实践队”原音识别和给定正确文本的排版分别验，“时间到了”“对大家说”保持原义。
- [ ] 隐藏“呃”后原声、时长不变，答复用的“嗯”可恢复。“实践队完成走访／随后整理访谈记录”单行接续无丢字、叠字、闪烁或专名拆分。交 E 原音、逐字稿、建议和预期分句对照。
- [ ] 补测并运行 `python -m pytest -q tests/test_text_review.py tests/test_slip_detect.py tests/test_c_phase2.py tests/test_readable_subtitles.py`，另附快读、拖音和分块边界的实录结果。

## 第二阶段 · 进阶版

基础版 01–16 完成并通过 E 的真人验收后启动。保留基础版入口和旧草稿兼容性。

### 修改文件与任务

- [ ] 在 `videocut/transcribe.py`、`videocut/speech_tools.py` 对比可用识别后端、热词和标点配置。记录模型名称、原始文本、耗时和错误位置。不可用时说明原因并保留本地处理入口。
- [ ] 在 `videocut/review_tools.py` 的 `same_reading`、`corrections` 和 `videocut/advanced.py` 的 `analyze` 提供逐字差异、原句依据及重说范围。纠字不改变时间或增删句意，重说删减另列，复用 08 的合法重复保护。
- [ ] 在 `videocut/advanced.py` 生成重点和章节候选，带原话、起止时间、置信度或待复核标记。只在观点结束后允许展示。在 `videocut/studio.py` 仅修改 `speaker_cues` 的说话人归属与待校对标记，D 负责画面和音乐。

### 验收与交接

- [ ] 同一录音比较后端差异。“时间”改为“实践”须有语境，接受后只改对应文字，拒绝后原稿与时间不变。合法重复不出现在模型删减建议。
- [ ] 每张总结卡可回到支持它的原话，剪掉原话时通知 B 重新核对。双人轮换时标签可纠正，归属不明不强制署名。
- [ ] 在 `tests/test_advanced.py`、`tests/test_text_review.py`、`tests/test_studio.py` 补充误改、未知说话人和无原话依据的反例。交 B、E 一组接受与拒绝前后的示例，向 A、D 提供姓名标签和观点结束时间。

### 请回传

提交号、改动文件、测试命令及结果、样例与操作步骤、未通过项和需要协作的接口。请给 E 标明对照素材和重点复验的时间点。
