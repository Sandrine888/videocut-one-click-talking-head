# B 主流程接口与运行方式

## 使用

Windows 双击仓库根目录的“打开口播工具.bat”。选择视频，点击生成，在页面预览并保存 MP4 和 SRT。默认保留全部内容。

当前提供本机试用页面，支持两种模式、预览、下载和六类自检。默认入口统一接入 A 的模板和排版、C 的语义字幕、D 的基础动效与 E 的自检。实际听辨、音画同步、画面观感与跨机器统计仍待验收，不能把模块接入完成当作完整成片质量通过。本文后面的日期章节为历史记录，当前状态以本段和 2026-12-06 收尾说明为准。

需要 Python 3.11、项目依赖和 FFmpeg / FFprobe；FFmpeg 包含 libass、libx264 和 AAC。新机器可先执行 `scripts/setup_runtime.ps1`，它会创建 `venv_build`、安装依赖并把模型下载到 `models/paraformer-zh/`。默认 FunASR 模型已缓存时直接从本地加载，新入口在模型未准备时提示复制离线模型到 `models/paraformer-zh/`。快剪不调用 init、License 校验或外部模型。进阶版通过本机页面保存模型配置后可分析转写内容。已有 cut 保持交互式兼容行为，但 `generate_srt` 默认已切到 C 的可读断句；需要旧行为时传 `readable=False`。

源码命令入口（在仓库根目录执行）：

    .\venv_build\Scripts\python.exe -m videocut.cli generate "原片.mp4" --output-dir results
    .\venv_build\Scripts\python.exe -m videocut.cli generate "原片.mp4" --trim-silence
    .\venv_build\Scripts\python.exe -m videocut.cli generate "横片.mp4" --target-orientation portrait --fit blurpad
    .\venv_build\Scripts\python.exe -m videocut.cli generate "原片.mp4" --hotword "生芽 寒溪 惜花怜草"
    .\venv_build\Scripts\python.exe -m videocut.cli generate "原片.mp4" --font "KaiTi"
    .\venv_build\Scripts\python.exe -m videocut.cli subtitles "transcript.json" --out "out.srt" --report "report.json"
    .\venv_build\Scripts\python.exe -m videocut.cli serve
    .\venv_build\Scripts\python.exe -m videocut.cli subtitles "mapped_transcript.json" --out readable.srt --report readable_report.json --width 720 --height 1280

新环境安装后可用 videocut generate、videocut serve 和 videocut subtitles。`subtitles` 只做
转录 JSON → 可读 SRT，不重新识别、不转码；断句规则见 [C 可读字幕](C_可读字幕.md)。

自动删停顿仅取持续低音量的长停顿，排除识别文字相交区间。内部起始配置为 -45 dB、持续 1.8 秒、两端各保留 0.25 秒，是保守试验起点，不能替代真人样片验证。不会删除语气词、重复话语或调用 AI 建议。

## 进阶版建议与应用

`GET /api/advanced/settings` 返回服务商、模型、地址和配置状态。`POST /api/advanced/settings` 接受 provider、model、key、base_url，测试成功后才替换本机设置。任务参数和状态中不包含 Key。

`POST /api/jobs` 支持 `mode`（默认 `quick`）、`auto_apply`（默认 false）和 `font`（字幕字体名称，留空使用模板默认）。`advanced` 默认返回一份保留发言的成片和 `suggestions`。用户确认后用同一 `import_id`、`mode=advanced`、来源 `review_task` 和勾选的 `selected_ids` 创建新成片，复用转写和原建议。各建议的 start、end 按原片秒数记录。`applied_ids` 表明实际执行的建议。字体名称只接受字体族名，不能包含逗号、花括号或换行；重烧录时也会沿用或更新该字体。

参考文稿：`POST /api/reference` 上传原始字节（头 `X-Filename`，支持 Word/PDF/图片/RTF/ODT/PPTX/XLSX/HTML/文本等）返回 `reference_id` 和识别格式；`POST /api/jobs` 传 `reference_id` 后，系统读取已保存的文稿并在识别后做同音校写。文稿不会覆盖发音不同或人声多/少的片段；详见 `docs/C_参考文稿对齐.md`。

## 文件交付

命令输出位于 results/<task_id>/；网页默认位于 .videocut-work/results/<task_id>/。每次运行使用独立目录。

- final.mp4：烧录字幕的 H.264 / AAC 视频。
- subtitles.srt 与 subtitles.json：同一份最终字幕条目。
- subtitle_report.json：默认 C 模块的有效断句策略、逐条分行、阅读速度、规则检查和统计，同时合并 B 的最终文本复核计数（原始 C 结果保留在 `c_validation`）。丢字、术语拆分与时间异常阻止导出；速度与可疑文本提醒单独保留，不标质量通过。
- text_review.json：B 对最终输出字幕分行和标点的复核记录（相邻重复、常见词拆词/词中逗号、可疑单字逗号），只提醒不自动改字或删音频。
- fit_report.json：当启用横竖屏互转（`target_orientation` / `fit_mode`）时，D 的 `fit_video` 缩放/裁切方案与人物保守区保留记录。
- d_effective_config.json、d_raw.ass、d_contract.json、effects.ass：显式 D 联调时的字段映射、原始输出、契约检查和最终渲染文件；失败保留原始输出和诊断。
- subtitles.ass 与 layout.json：使用默认静态渲染时，A 输出的排版文件和逐条行数、估算宽度检查；不能代替人工视觉检查。
- transcript.json、mapped_transcript.json：原始和映射后的识别结果。
- deletions.json：删段区间，默认空列表。
- effective_config.json、input_media.json：有效参数和媒体信息。
- progress.json、result.json：事件和成功结果。
- error.json、error.log：失败原因，失败不产生正常 result.json。
- checks.json：默认由 E 产出的六类检查；显式自定义适配器未接 E 时为 B 的基础交接记录，人工项目为未测。

缓存位于输出目录的 cache 子目录。缓存键包含文件内容 SHA256 和识别配置 SHA256。配置涵盖后端、模型路径或名称、FunASR 版本、本地权重版本和分段长度。改画面样式不重复识别。旧同名 transcript.json 不直接信任。

## 共用 Python 接口

videocut.pipeline.generate(options, adapters=..., on_event=...) 是网页与命令共用的唯一主链。

GenerateOptions 包括 video、output_dir、trim_silence、template、model_name、segment_length、silence_threshold、silence_padding、mode、auto_apply、review_task、selected_ids、target_orientation、fit_mode、hotword、reference_file、reference_name、reference_id、reburn_task、edited_subtitles；trim_silence 默认 False，target_orientation 默认 None，fit_mode 默认 "off"（可选 auto/blurpad/pad/crop），hotword 默认空字符串。reference_file 为清洗前的路径，reference_id 用于清理时保留上传文件；提供 reburn_task 与 edited_subtitles 时复用原任务转写与裁切结果直接重新烧录。内部时间统一为秒。

进度事件含 task_id、stage、status、message、elapsed_seconds 和 UTC timestamp。校验是前置步骤；四阶段为识别、字幕、动效、导出。事件 status 为 running、completed、failed。动效阶段准备渲染文件，导出阶段实际编码。

成功结果含产物路径、媒体信息、耗时、缓存命中、删段记录、警告和模块接入状态。completion_level=integration 表示适配器未齐；integrated 仅表示适配器已接入，不表示质量通过。quality_status 与生成状态分离：E 未运行或报告无效时为 not_tested，有效报告按六类结果归并为 passed、failed、partial 或 not_tested。失败抛出 GenerationError，可读取 stage、task_dir。

## A C D E 适配器

不传 --adapters 时使用 `videocut.team_adapters:release_adapters`，接入 D 和 E。Python 的 `generate(options)`、命令行和网页共用此默认值。显式传 --adapters 团队模块:工厂函数时按提供的工厂执行，工厂返回 videocut.pipeline.PipelineAdapters；不会偷偷补齐调用方明确省略的回调。只需要静态字幕时可选 `videocut.team_adapters:static_adapters`，仍保留 E 自检。

| 提供者 | 回调字段与参数 | 输出 |
| --- | --- | --- |
| A | template_loader() | 可保存为 JSON 的模板 dict |
| C | subtitle_builder(transcript, template) | SubtitleSegment 列表，字段 index/start/end/text，单位秒 |
| D | effect_builder(segments, template, task_dir, media) | 已存在的 ASS 或 SRT 路径 |
| E | verifier(result_manifest) | JSON 报告 dict，含六类 checks |

未提供 `template_loader` 时读取 A 的 `template_defaults.json`；自定义模板的缺省值从这份默认配置补齐并保存。未提供 `subtitle_builder` 时使用打包进 `videocut.subtitle_segmentation` 的 C 模块，通过 `team_adapters.build_subtitles` 传入实际宽高、方向、有效模板和扩展保护词。根目录 `subtitle_segmentation.py` 保留原有导入与独立命令兼容。

未提供 D 的 `effect_builder` 时，使用 `output.styled.prepare_subtitles` 生成静态 ASS，并核对 C 已确定的分行不被改变，视频仍由 B 单次编码。旧 `output.local` 保留旧 `cut` 的兼容接口；A 的独立 SRT 烧录入口为 `python -m videocut.output.styled`。

D 的旧显式联调入口仍兼容（仅接 D，不接 E；正式试用请直接使用默认入口）：

    python -m videocut.cli generate "原片.mp4" --adapters videocut.team_adapters:d_preview_adapters
    python -m videocut.cli serve --adapters videocut.team_adapters:d_preview_adapters

适配器映射 A 的字体、字号、颜色、字数、安全区、淡入字段，传给 D 的是 index/start/end/text 字典列表，秒单位保持不变。只调用 `D.render_ass`，不调用会重复编码的 `D.render`。没有显式 `template.chapters` 时传 None，不制造章节；章节坐标映射到原画幅，A 的字体和排版保持有效。正文、分行、时间（ASS 允许最多 5 ms 量化误差）、淡入、高亮数量和章节基础约定不符时，在编码前失败并写诊断。通过契约检查也不表示 D 已完成视觉验收。

识别沿用 TranscriptResult(video_file, full_text, duration, chars)，逐字项 CharTimestamp(char, start, end)。C 收到的是实际剪辑映射后的结果，不重复映射。

最终字幕规范化一次，保存 JSON、写出 SRT，并把同一份条目传给 D。默认 C 输出的 display_text（含真实换行）是唯一正文。D 的 ASS 应保留正文和起止时间，只添加样式动效。独立 ASS 的真实视觉与语义质量仍由 D、E 对照核验。

E 报告约定：checks 为列表，每项含 category、status，可附 message。必须恰好包含六个不重复类别：字幕准确、断句与标点、同步与时间轴、视觉与动效、输出完整、速度与可靠性。状态为 passed、failed、partial、not_tested。空报告、重复类别、未知状态或不能序列化的报告均标错误；自检运行失败不丢弃成片，不假报质量通过。

## 本机 HTTP 接口

只绑定 127.0.0.1。页面设置 HttpOnly 和 SameSite=Strict 会话 cookie；修改请求检查来源。客户端也可用页面注入的 X-Videocut-Token。服务重启后刷新页面取得新会话。

| 接口 | 输入 | 输出 |
| --- | --- | --- |
| GET / | 无 | 页面和会话 |
| GET /api/health | 会话 | ready、issues、模型提示 |
| GET /api/presets | 会话、可选 `?width=1280&height=720` | A 的 4 套字幕预设与前端预览样式元数据（`name/label/preview`） |
| GET /api/fonts/{font_file} | 会话、白名单文件名 | 内置思源黑体 `.otf` 文件，供前端 `@font-face` 加载 |
| GET /api/jobs | 会话 | 历史任务摘要列表与当前工作区磁盘占用 |
| DELETE /api/jobs/{task_id} | 会话、非运行中任务 | 删除任务目录与记录，返回释放字节 |
| POST /api/storage/cleanup | 会话、当前无运行任务 | 清理无关联 `imports/` 与孤立结果目录，返回释放字节 |
| POST /api/import | 视频原始字节；URL 编码的 X-Filename；Content-Length 必填 | import_id、name、media |
| POST /api/reference | 参考文稿原始字节；URL 编码的 X-Filename；≤20 MB；Word/PDF/图片/RTF/ODT/PPTX/XLSX/HTML/文本等 | reference_id、name、chars、digest、bytes、format |
| POST /api/jobs | JSON 的 import_id、trim_silence、可选 mode/auto_apply/local_review/preset/hotword/reference_id/target_orientation/fit_mode/reburn_task/edited_subtitles | task_id、status、message |
| GET /api/jobs/{task_id} | 任务标识 | 持久化状态、事件、成功结果 |
| GET /files/{task_id}/video | 完成任务 | MP4，支持单区间 Range |
| GET /files/{task_id}/source_video | 有效任务 | 工作区内上传原片，支持 Range 供试听 |
| GET /files/{task_id}/srt | 完成任务 | SRT 下载 |
| GET /files/{task_id}/checks | 完成任务 | 检查记录 |
| GET /files/{task_id}/subtitles | 完成任务 | 唯一字幕条目 JSON，供 E 预览 |
| GET /files/{task_id}/subtitle_report | 完成任务 | C 规则检查与统计（含 B 文本复核汇总） |
| GET /files/{task_id}/text_review | 完成任务 | B 最终字幕文本复核记录 JSON |
| GET /files/{task_id}/reference_text | 完成任务且上传参考文稿 | 清洗后的参考文稿文本 |
| GET /files/{task_id}/reference_alignment | 完成任务且上传参考文稿 | 同音校正与文稿/语音差异 JSON |
| GET /files/{task_id}/fit_report | 完成任务且启用横竖屏互转 | D 缩放/裁切方案与人物保留记录 |
| GET /files/{task_id}/layout_report | 完成任务 | A 排版检查 |
| GET /files/{task_id}/effect_report | 完成任务且已生成报告 | B 对 D 的契约检查 |
| GET /files/{task_id}/highlights | 完成任务且启用 D | D v1.5 每条字幕实际选中的高亮词 JSON（`d_highlights.json`） |
| GET /files/{task_id}/log | 失败任务 | 详细错误记录 |
| POST /api/shutdown | 会话、当前无运行任务 | 退出工具 |

任务状态为 queued、running、completed、failed。页面刷新继续查同一 task_id。服务重启把旧未完成任务标为中断失败，不实现断点恢复。同一导入正在处理时重复提交返回原任务，不同视频并发提交返回 409。

网页先限定 MP4 / MOV、最大 2 GB。传给本机的副本保存在 imports；副本和结果占用磁盘，首版不自动清理。下载只读取任务清单里的结果，不接受任意文件路径。

## 验证界限

B 自动检查媒体结构、编码、尺寸、预期时长和基本字幕数据；不能替代 CER 金标、语义断句、字幕与说话的人工对齐、嘴部遮挡检查或 30 次性能统计。未完成指标如实标未测。

## 本次验证结果

验证日期：2026年11月24日。

- 自动测试：66 项通过，包含主流程失败、无删段继续导出、缓存失效、任务去重、服务中断状态、本机会话、视频 Range、非 AAC 音轨转换、中文和空格及单引号路径、旋转信息。
- 页面脚本通过语法检查；浏览器人工操作因电脑控制工具访问限制中止，按钮和视觉排版没有计为人工验收通过。
- 使用仓库的 26.631125 秒合成演示片及其口播音轨，真实调用本地 FunASR。它不是一段新真人拍摄原片，不能据此证明所有真实场景可用。
- 默认不剪的本地 HTTP 全链运行：24.062 秒，原片未删段，输出 26.632 秒；MP4 为 H.264 与 AAC，SRT 实际可下载，音视频均可完整解码。
- 同一原片开启删停顿：识别缓存命中，2.313 秒，删除两处检测停顿，输出 22.764 秒。删段和映射结果已落盘。
- 上述为单次观测，不能宣称 P90 或 30 次成功率达标。未做字幕金标、真人误删率、嘴部遮挡或两位评审测试。

运行证据位于 results/b-validation/http_smoke.json；网页两次任务结果分别位于 .videocut-work/results/8cc26f95dc7741c582b193ef1750787c/ 和 .videocut-work/results/e1f17146f85041efb39cc7a3fa728410/。

以上为 11 月 24 日的历史验证。当前剩余依赖与后续接入结果见下节及 `B联调验收_2026-12-01.md`。

## A+B 合并验证（2026年11月26日）

- B 的快剪和进阶版均保留。A 的静态排版放入 `output/styled.py`，旧 `output/local.py` 的字幕生成和旧剪辑接口保留。
- 83 项自动测试通过，包含 A 的独立烧录、B 的两种模式和三项新增接口联调检查。已核对秒到毫秒的转换、字幕原文一致性、模板覆盖及排版失败时保留诊断并阻止导出。
- 安装包构建成功，已检查 wheel 同时包含网页、默认模板、A 的样式模块和 B 的输出模块。PyInstaller 配置也同时保留网页和模板；本次未重新构建 Windows 可执行文件。
- 26.631125 秒合成演示片复用已有本地转写，完成 A 排版和单次视频导出；成片 26.632 秒，8 条字幕排版检查通过，音视频完整解码。禁用 Python 网络连接的检查未记录到连接尝试。
- 本次未合并 D 分支，不代表正式动效、语义字幕或完整人工质量验收通过。

## B 接入验证（2026年12月1日）

C 已进入网页和命令共用主链，A/C 模板与唯一字幕时间轴完成接入。D 的字段映射、仅 ASS 调用、异常输出拦截和 B 看 D 的互检已完成；D 本身仍未通过验收。E 获得结构化字幕与报告的本机下载接口，但正式页面、自检、E 看 B 和新真人原片验收仍待相关角色完成。测试证据、复现方式与边界详见 `B联调验收_2026-12-01.md`。
