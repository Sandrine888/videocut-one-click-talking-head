# B · 剪辑主流程、草稿与导出

请先解决丢稿和空字幕，再让手动剪段、无人声审阅、变速和转场共用同一条时间轴。你负责把各模块接入生成、预览与导出。

[拾言剪辑仓库](https://github.com/Sandrine888/videocut-one-click-talking-head) · 分工基线 `main@755255b` · 文件路径均相对仓库根目录。编号沿用 12 月 16 日需求清单，06a 指配乐听不到，06b 指选曲与预览。以下为待办，参数建议供联调时验证。

## 第一阶段 · 基础版

请先完成本阶段并交 E 验收。快剪模式需在断网且未配置 API 时可用。

### 修改文件与任务

- [ ] **11｜草稿恢复。** 修改 `videocut/web.py`、`videocut/jobs.py`，按任务 ID 提供编辑草稿的保存、读取和版本关联。区分原任务、编辑草稿、重新生成的成片。现有 `/api/jobs/{id}/draft` 用于剪映草稿，另设编辑草稿接口。与 E 约定旧浏览器草稿的迁移及保存失败反馈。
- [ ] **12｜允许空字幕。** 在 `videocut/pipeline.py` 的 `generate`、`canonical_segments`、`write_srt` 区分主动清空和识别失败。保留可恢复的空条，输出时跳过空条并连续编号。无可见字幕时允许只生成音画，避免因空 SRT 触发错误。保留对无效时间、重叠和识别异常的检查。
- [ ] **03｜手动剪段。** 修改 `videocut/editor.py` 的 `calculate_keep_segments`、`generate_ffmpeg_filter`、`cut_video` 和 `videocut/commands/cut_cmd.py` 的 `remap_transcript_for_cut`。支持多个选区、重叠合并、撤销和有声片段删除。保留原片，跨切点的字不重复，剪辑点做短淡化防爆音。
- [ ] **04｜逐处审阅无人声。** 在 `videocut/media.py` 的 `verified_silences`、`refine_filler_end` 和 `videocut/pipeline.py` 候选处理处区分静音、稳定底噪和轻声人声。把起止、时长、依据、保护原因及预计缩短量交给 E。开关关闭不删，开启后仅剪确认项，显示实际缩短量。保护 C 标出的正常字，探测失败回退到保守边界。
- [ ] **05｜变速和转场。** 在 `videocut/editor.py`、`videocut/pipeline.py` 接入整片及选段变速，建议首批 0.5、1、1.5、2 倍。接 D 的转场，统一映射人声、字幕、音乐、重点和章节时间。转场重叠只折算一次，校验以实际送入渲染的时长为准。
- [ ] **06a、06b、10、13–16 协作。** 在 `videocut/web.py` 的参数校验、字体资源和任务去重键、`videocut/pipeline.py` 的 `GenerateOptions`、`videocut/team_adapters.py` 的 `build_subtitles`、`map_d_template`、`build_d_effects` 接入新字段。保留旧任务默认值。向 D 传曲目、音量和样式，向 E 返回试听地址。08 在合并本地与模型候选后再次执行 C 的保护规则。

### 验收与交接

- [ ] 修改文字、分段、时间、模板、字体、色值、字号、位置、动效、音乐与剪辑，重启后从历史和精修重开。编辑框和预览恢复，再生成后 MP4/SRT 对应修改。模拟写入失败，旧稿仍可读，界面不报成功。
- [ ] 清空首尾和连续两条字幕，原声、视频时长及其他字幕时间不变，SRT 无空条、序号连续。恢复文字后能再导出。自动识别无语音仍有明确反馈。
- [ ] 纯静音、风扇声、轻声、拖音同片，只选风扇段，其他三段保留。剪头中尾，撤销后核对原时长。4 秒片段 2 倍速后约 2 秒，转场及片头叠加后核对首、中、末字幕和口型。
- [ ] 同一素材以 00:00 章节、停顿精简、竖屏、降噪、配乐连跑两次，不再报字幕对象或时长错误。停止处理中的任务后可重新提交，暂停队列不打断当前任务。
- [ ] 先交 A/C/D/E 字段、时间单位、旧值回退和一份示例请求及响应。补测 `tests/test_editor.py`、`tests/test_generate.py`、`tests/test_generate_media.py`、`tests/test_web.py`、`tests/test_team_adapters.py`。联调后运行 `python -m pytest -q`，记录失败项与修复结果。

## 第二阶段 · 进阶版

基础版 01–16 完成并通过 E 的真人验收后启动。保留基础版入口和旧草稿兼容性。

### 修改文件与任务

- [ ] 在 `videocut/pipeline.py` 的 `GenerateOptions`、`generate` 和 `videocut/team_adapters.py` 接收 C 的原话证据、纠字、剪段、章节和重点候选。给每项稳定 ID，记录接受、拒绝和未决状态，默认由用户确认。只应用所选项目，拒绝项不能通过其他入口自动生效。
- [ ] 在 `videocut/jobs.py`、`videocut/web.py` 增加方案版本、恢复和另存。给 E 提供原片及候选预览地址、逐项影响和预计时长。API 超时保留草稿并允许回到本地剪辑。
- [ ] 在 `videocut/editor.py`、`videocut/commands/cut_cmd.py` 沿用基础时间映射处理删段、转场、音乐和卡片。原话被删时标记关联卡片待复核。仅纠字不移动时间轴。

### 验收与交接

- [ ] 一次提交多条建议，只接受一处删减和一张卡片。重新打开、导出、重试后只出现两项改变。反复点击不重复剪切，撤销可回原版本。
- [ ] 模拟超时、空回复、重复 ID 和越界时间，原稿可恢复，无未确认的内容进入成片。草稿、预览、MP4 和 SRT 同版本。
- [ ] 在 `tests/test_advanced.py`、`tests/test_generate.py`、`tests/test_web.py`、`tests/test_team_adapters.py` 增加部分应用和回退用例。交 E 一组原稿、候选方案、已应用版本及两版导出结果。

### 请回传

提交号、改动文件、测试命令及结果、样例与操作步骤、未通过项和需要协作的接口。请给 E 标明对照素材和重点复验的时间点。
