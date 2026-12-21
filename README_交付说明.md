# 可读字幕功能 · 交付说明

> 基线：`Sandrine888/videocut-one-click-talking-head` main（`afbf07e`）
> 本次提交：`6a76224`
> 日期：2026-12-08
> 范围：把语音识别结果分成容易阅读的字幕；不改变 A 的样式、不改变视频时长。
> 最新返修（2026-12-19）：见第 9 节和 `docs/C_第四轮返修_2026-12-19.md`。
> 最新功能（2026-12-19）：参考文稿支持 Word/PDF/图片/常见文档；见第 10 节和 `docs/C_参考文稿对齐.md`。
> 最新界面调整（2026-12-21）：字幕起止点可手动输入（时间修改幅度不限制），拆分按光标位置，支持自动贴合上下句；底部播放时长按 0.1 秒显示并显示总秒数；见第 11 节和 `docs/C_字幕时间手动调整.md`。
> 最新字幕长度规则（2026-12-19）：AI 生成中文竖屏每行 12–16 字、横屏 18–24 字，最多 2 行，单条约 ≤30/≤45 字；英文每行 35–45 字符，最多 2 行；人工修改不限字数/行数，重烧按原样输出。见第 12 节。
> 最新精修功能（2026-12-21）：字幕精修新增“一键去句号”；“更多出片设置”新增 AI 字幕长度偏好（短/标准/长）；见第 13 节。
> C 核验清单代码修补（2026-12-21）：进阶语义删减增加置信度与置信说明；内容候选增加自动标题；见第 14 节。
> 最新界面调整（2026-12-21）：底部大的实时时间改为以秒显示；总时长字号减小。

## 1. 这次补了什么

仓库 main 已有 C 的语义断句模块和主流程接入。本次补齐两个缺口：

1. **旧 `cut` 入口也走可读断句**
   - `videocut/output/local.py` 的 `generate_srt` 默认调用 C；
   - `videocut/commands/cut_cmd.py` 把成片宽高传进去，竖屏/横屏分别按
     12–16 / 18–24 字每行处理；
   - 需要旧「满 15 字 / 3 秒」行为时显式传 `readable=False`。

2. **只有 `transcript.json` 时的独立入口**
   - 新增 `videocut/readable.py`：
     `transcript JSON → TranscriptResult → C 断句 → SRT + 校验报告`；
   - 新增 `videocut subtitles` 命令：

     ```bash
     python -m videocut.cli subtitles mapped_transcript.json \
       --out readable.srt \
       --report readable_report.json \
       --width 720 --height 1280
     ```

   - 不重新识别、不转码，剪辑后的 `mapped_transcript.json` 可直接传入。

## 2. 可读字幕规则

| 规则 | 取值 |
| --- | --- |
| 按意思断句 | 标点、停顿、连接词、句末语气词共同打分 |
| 标点 | 每条句末必须有；长停顿补逗号，转折/话题转换补句号 |
| 术语 | 188 个规范词条 / 195 个匹配面，最长优先 |
| 数字 | 数字+单位、百分比、日期、第 N 整体保护 |
| 英文 | 缩写、型号、英文词组整体保护 |
| 竖屏 | 每行 12–16 字，最多 2 行，单条约 ≤30 字 |
| 横屏 | 每行 18–24 字，最多 2 行，单条约 ≤45 字 |
| 英文 | 每行 35–45 字符，最多 2 行 |
| 阅读速度 | ≤9 字/秒 |
| 同步 | 提前 50 ms、延后 100 ms，总预算 150 ms |

样式（字体、字号、颜色、描边、位置、淡入）仍由 `subtitle_style.py` 负责；
本模块只产出文本、分行和时间。

## 3. 改动文件

| 文件 | 改动 |
| --- | --- |
| `videocut/readable.py` | 新增：转录 JSON → 可读 SRT + 报告 |
| `videocut/cli.py` | 新增 `subtitles` 命令 |
| `videocut/output/local.py` | `generate_srt` 默认走 C，支持 `readable=False` 回退 |
| `videocut/commands/cut_cmd.py` | 旧 cut 生成 SRT 时传入画幅宽高 |
| `tests/test_readable_subtitles.py` | 新增 5 项回归测试 |
| `docs/C_可读字幕.md` | 新增功能、接口、规则、验收说明 |
| `docs/B主流程接口与运行方式.md` | 补 `subtitles` 命令和旧 cut 说明 |
| `README.md` | 补独立转录转 SRT 的用法 |

主流程 `videocut/pipeline.py` 与 `videocut/team_adapters.py` 已经是 C 接入状态，
本次不改动它们的契约。

## 4. 验证

```bash
python -m pytest -q
```

结果：**193 passed**（原 188 项 + 新增 5 项）。

新增测试覆盖：

- `transcript.json` → 竖屏可读 SRT；
- 术语、数字+单位、英文缩写不跨条；
- 每条句末有标点；中文竖屏每行 ≤16 字、横屏 ≤24 字，最多 2 行；英文每行 ≤45 字符；
- 旧 `generate_srt` 默认 C，`readable=False` 可回退；
- 横屏 24 字/行；
- 非法 transcript 输入拒绝。

## 5. 运行环境（不随代码上传）

新机器首次运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup_runtime.ps1
```

脚本会创建 `venv_build`、安装 `pyproject.toml` 依赖，并把模型下载到
`models/paraformer-zh/`。`venv_build/`、`models/`、`.videocut-work/`、
`results/` 已在 `.gitignore` 中，不应提交。

## 6. 不包含

- 不提交 API Key、模型权重、虚拟环境、运行结果。
- 不改 A 的 `subtitle_style.py` 样式。
- 不改视频时长、不重编码音频。
- D 的动效和 E 的正式自检仍是独立模块，不在本次交付范围。

## 7. 上传方式

- 整个目录可直接上传到 GitHub；`venv_build/`、`models/`、`.videocut-work/`、
  `results/`、`__pycache__/` 已被 `.gitignore` 排除。
- 当前 main 已包含本文件描述的全部改动，正常使用不需要再打补丁。
- 根目录的 `可读字幕功能.patch` 是相对 `36eb153` 的历史对照补丁；不要在已包含改动的 main 上重复应用，否则 `git apply --check` 会失败。
- 目录内已带 `README.md`、`docs/C_可读字幕.md` 和使用示例，不需要额外生成文档。

## 8. 2026-12-18 第三轮（分块边界 / 拖音 / 本地校对 / 字体包）

- 本轮基线为上游 `main@755255b`，工作分支 `codex/c-quick-edit-20261218`。
- 新增：分块边界 guard 与缓存失效、拖音/重复保护、的/地/得本地校对与
  接受/拒绝/撤销、术语建议、语气词隐藏与逐条恢复、单行模式、重点/章节候选、
  进阶校对证据、说话人待确认、字体素材包导入/切换。
- 原始转写与显示文字分层；隐藏文字不删音频；结构化产物和网页下载入口见
  `docs/C_第三轮交付与验收_2026-12-18.md`。
- 字体素材包解压到代码创建的新目录 `D:\一键口播\字体素材库`。
- 自动测试：`335 passed, 1 skipped, 4 subtests passed`（唯一 skip 为缺少
  OpenCV `cv2` 的可选像素检查）；指定的四个 C 验收测试文件为 `64 passed`。
  真人常速/快读、拖音和说话人听感验收仍需 E 完成，进度报告里已单独列明，
  不冒充人工验收通过。
- 返修：`Glossary.default()` 改为读取随仓库发布的 `subtitle_glossary.json`，
  `team_adapters.build_subtitles` 的默认词表现在包含“实践队”；补充正常字级时间下
  “真真切切”“宣传部部长”不被删、以及“就是就是”仍可提示的回归测试。

## 9. 2026-12-19 第四轮（C-1 ~ C-5 返修）

- C-1：连续拖音语气词（`呃——`）逐条成为可删候选，跨标点重说 `分成了` 生成
  `重说` 建议；真实词语内的 `额度/呃逆` 不误报。
- C-2：状语“的”+动词（`认认真真的开展工作`、`真真切切的感受到变化`、
  `认真的解释`）给出 `的→地` 本地建议；原有正确的“地/得”和歧义词保持保守。
- C-3：ct-punc 标点后的碎片 cue 合并、句末强标点收口；jieba 词边界防止
  `草稿/废话/苹果/保存/香蕉/草面` 等跨条或换行拆词。四个反馈样例在竖/横屏均
  合并为 1 条并通过 `validate_plan`。
- C-4：显示层把多字中文数量词规范为阿拉伯数字（`十二个社区 → 12个社区`），
  原始转写不变；D 的数字高亮元数据能看到 `12`。
- C-5：分块重复改为按来源去重，保留同一块内真实的 `好，好`；SenseVoice 相同
  时间戳 token 不再因零时长被丢；显式热词对显示层做整窗同音纠错，常见词
  近写（`实验/食盐/拾验 → 拾言`）也可纠正，原始转写仍可查。SenseVoice/ct-punc
  模型本轮网络下载超时，模型级残留问题与建议见第四轮报告，未冒充真人验收。
- 自动测试：指定四个 C 验收文件 `72 passed`；全量
  `344 passed, 1 skipped, 4 subtests passed`（skip 仍为缺少 OpenCV 的可选像素检查）。
- 详细逐项说明：`docs/C_第四轮返修_2026-12-19.md`。

## 10. 2026-12-19 参考文稿（Word/PDF/图片/文本，语音优先）

- 网页工作台新增“参考文稿”行，可上传 Word（docx，及本机 Word 可转换的旧版 doc）、
  PDF、图片（png/jpg/jpeg/bmp/tif/tiff/webp）、RTF、ODT、PPTX、XLSX、HTML 和常见
  文本（≤20 MB、清洗后 ≤5 万字），显示名称、识别格式和字数，可更换/移除；批量任务
  共用当前文稿。
- Word 读取正文、表格和文本框；PDF 读取文字层；扫描版 PDF 和图片使用本地 RapidOCR
  识别。旧版 doc/wps/xls/ppt 需要本机 Word 或 LibreOffice。
- 文本文件仍支持 UTF-8/UTF-16/GB18030；SRT/VTT 的时间码、序号和标签会被剥离。
  非文本格式按文件内容和扩展名识别，未知二进制会明确拒绝，不把乱码当文稿。
- 命令行新增 `--reference-text-file`。任务完成后可下载清洗后的参考文稿和
  `reference_alignment.json`；报告会记录 `source_format`（含 `pdf-ocr`、`image-ocr`）。
- 识别顺序：先按人声识别；参考文稿只对“连续两个及以上音节同音”的对齐片段采用
  文稿写法（如 `实验/食盐 → 拾言`、`的 → 地`）。发音不同、语音多字/少字、
  文稿独有内容一律保留人声，不增删字，不改时间轴；文稿不会直接喂给声学模型。
- 网页接口：`POST /api/reference` 上传，任务携带 `reference_id`；清理缓存时
  保留仍被任务引用的参考文稿。
- 新增依赖 `python-docx`、`pypdf`、`python-pptx`、`openpyxl`、`striprtf`、
  `rapidocr_onnxruntime`、`pypdfium2`（见 `pyproject.toml`）；已有环境需重新执行
  `pip install -e .` 或 `scripts/setup_runtime.ps1`。
- 端到端实测（TTS 音频，非真人验收）：ASR `欢迎使用食盐剪辑这里是香蕉`；
  参考文稿含 `拾言`、`苹果`、`今天测试`；最终 SRT 为
  `欢迎使用拾言剪辑。` / `这里是香蕉。`。即 `食盐→拾言` 被采用，
  `苹果/香蕉` 按人声保留，`今天测试` 不插入。
- 自动测试：指定四个 C 验收文件 `75 passed`；`test_reference_text.py` `15 passed`；全量
  `377 passed, 4 subtests passed`。
- 功能说明和差异字段：`docs/C_参考文稿对齐.md`；本地端到端证据在
  `D:\一键口播\口播视频与体验文件等\C验收_2026-12-19\参考文稿端到端\`。
  Word/PDF/扫描 PDF/图片参考文稿同音频端到端实测（`source_format=docx/pdf/pdf-ocr/image-ocr`）
  在 `D:\一键口播\口播视频与体验文件等\C验收_2026-12-19\文档格式提取\`。

## 11. 2026-12-19 字幕时间手动输入与 0.1 秒播放时长

- “字幕精修”的“调整当前字幕时间与分段”新增起点、终点输入框和“应用时间”按钮；
  支持秒数和 `00:01.25` 时间码。单次修改幅度不再限制，可一次改动任意秒数；
  仍保留 `±0.1 秒`、拆分本句、合并下一句。
- 手动时间仍遵守相邻字幕不重叠、至少 0.2 秒、不能超出视频范围等边界。
- “拆分本句”按当前字幕文字中最后的光标位置切分，时间按前后文字长度比例分配；
  “起点贴上句/终点接下句”自动对齐上一句终点或下一句起点（首句/末句对齐视频两端），
  自动动作可能移动多秒，手动输入同样不限制跨度；两者仍受相邻字幕、最短 0.2 秒和
  视频范围约束。面板内和按钮悬停均有说明。
- 时间轴底部大的当前时间改为以秒显示（如 `12.3 秒`，0.1 秒精度）；总时长仍按
  `mm:ss.d`（正确分钟进位）但字号减小（总时长 15px、总秒数 13px），总时长后继续显示
  总秒数（如 `（总 267.0 秒）`）。
- 新增 `videocut/webui/cue_time.js` 纯函数；`studio.js` 负责输入框同步和调用。
- 新增 `tests/test_cue_time_js.py`（Node；无 Node 时跳过）和页面/资源静态检查。
- 全量：`377 passed, 4 subtests passed`；新增 JS 辅助测试 `1 passed`。
- 详细说明：`docs/C_字幕时间手动调整.md`。

## 12. 2026-12-19 字幕长度规则

- AI 生成的中文字幕：竖屏每行 12–16 字，横屏 18–24 字，最多 2 行；单条总字数
  竖屏约 ≤30 字、横屏约 ≤45 字。英文每行 35–45 字符，最多 2 行（单条约 ≤90 字符）。
- 人工在“字幕精修”中修改的字幕不再受字数/行数限制；A/C 的字数、行数检查只约束
  AI 生成。人工结果在重烧时保留原文与分行，D 不再重新折行或按 2 行拦截；空字幕仍会
  提示。
- 实现位置：`template_defaults.json`、`subtitle_segmentation.py`、`subtitle_style.py`、
  `output/styled.py`、`render/effects.py`、`team_adapters.py`、`pipeline.py`、
  `webui/studio.js`。新增/更新的测试覆盖中文竖横屏、英文、单条总字数、人工长文本
  重烧和人工长文本完整成片路径。
- 全量：`377 passed, 4 subtests passed`。
- 详细说明：`docs/C_可读字幕.md`。

## 13. 2026-12-21 一键去句号与 AI 字幕长度偏好

- “字幕精修”底部新增“一键去句号”按钮：一次处理当前任务的全部字幕，去掉中文句号
  `。`、全角句点 `．`/`｡`，以及每行末尾的英文句点；每行独立处理，保留数字小数点、
  问号和感叹号，不改变时间轴。处理后在编辑器里标记“修改待生成”，可继续保存草稿/重烧。
- “更多出片设置”新增“AI 字幕长度偏好”：`短字幕` / `标准` / `长字幕`，默认标准。
  该选项随任务保存，并参与请求缓存键；只影响后续 AI 生成的分条粒度，不会自动重排已有字幕。
- C 模块读取 `length_preference`：短偏好目标靠近每行下限并避免把两条合并成双行；
  长偏好目标靠近每行上限、降低双行惩罚；标准保持约 82% 行的目标。
- 实现位置：`webui/cue_time.js`（去句号纯函数）、`webui/index.html`（按钮与下拉框）、
  `webui/studio.js`（批量处理与选项传递）、`web.py`/`pipeline.py`（任务参数与缓存键）、
  `team_adapters.py`/`subtitle_segmentation.py`（C 策略）、`template_defaults.json`
  （默认偏好）。
- 全量：`377 passed, 4 subtests passed`。
- 新增/更新测试：去句号纯函数（中文句号、全角句点、行尾英文句点、小数点、多行）、
  页面按钮/下拉框静态检查、短/长偏好输出粒度差异、偏好参数从主流程传到 C 的报告检查。

## 14. 2026-12-21 C 人工核验清单代码修补

- **C07 删减置信说明**：`advanced.analyze` 为每条进阶语义删除建议增加
  `confidence`（high/medium/low）和 `confidence_reason`；模型未返回时按 kind 生成
  保守默认值。网页“查看精简建议/查看精简记录”同时显示置信级别、原因和置信说明；
  本地删除建议已有的置信度也一并显示。原话、起止时间、理由、证据字段保持不变。
- **C09 自动标题候选**：`content_candidates` 新增 `title`，取首句完整原话，
  带 `char_from/char_to`、原话证据、`end_time` 与 `earliest_display_time`，
  默认 `requires_review`；不提前展示、不补造标题。网页下载入口改为
  “标题、重点与章节原话候选”。重点和章节候选仍保留原话、置信度、结束时间与证据。
- **C06 人工长字幕不再被截断**：沿用上一节的重烧不限制人工长度修复。
- 本清单中 C01/C02/C03/C04/C05/C08/C11 仍属于真人口播/长片/API 服务的听审和记录项，
  本次代码不能替代这些人工结论；真实缺字、拖音、合法重复和断句听感需按清单回传证据。
- 实现位置：`videocut/advanced.py`、`videocut/text_review.py`、`videocut/webui/studio.js`、
  `videocut/webui/index.html`；测试见 `tests/test_advanced.py`、`tests/test_workspace_ui.py`。
- 全量：`377 passed, 4 subtests passed`（本轮未增加测试函数，扩展原有断言）。

