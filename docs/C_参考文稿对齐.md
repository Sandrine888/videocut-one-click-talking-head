# 参考文稿对齐（Word/PDF/图片/文本，语音优先）

## 1. 用户怎么用

- 网页工作台“参考文稿”一行可上传 Word（`.docx`，以及本机 Word/LibreOffice 可转换的旧版
  `.doc`）、PDF、图片（`png/jpg/jpeg/bmp/tif/tiff/webp`）、RTF、ODT、PPTX、XLSX、HTML
  和常见文本（`.txt/.md/.srt/.vtt` 等）；文件上传后显示名称、识别格式和字数，可更换或
  移除。批量生成时同一批视频共用当前参考文稿。
- 命令行：

  ```bash
  python -m videocut.cli generate 原片.mp4 --reference-text-file 参考文稿.docx
  ```

- 限制：原始文件 ≤ 20 MB、清洗后 ≤ 50,000 字。文本支持 UTF-8（含 BOM）、UTF-16、
  GB18030；SRT/VTT 的时间码、序号、`WEBVTT/NOTE/STYLE` 和 HTML 标签会在读取时剥离。
- Word 读取正文、表格和文本框（文本框不会因 Word 的兼容性标记重复）；PPTX 读取幻灯片
  文本、表格和演讲者备注；XLSX 读取各工作表单元格；RTF/ODT/HTML 按各自格式提取。
  页眉、页脚和批注不在正文提取范围内。
- PDF 先读文字层；扫描版 PDF 的页面和图片文件使用本地 RapidOCR 识别，离线模型已随
  `rapidocr_onnxruntime` 安装，不需要 Word 或联网。OCR 未识别到内容时给出明确提示。
- 旧版 `.doc/.wps/.xls/.ppt` 等需要本机 Word 或 LibreOffice；没有转换器时请另存为
  docx/pdf/图片/txt。
- 网页不按扩展名硬拦截：服务端按文件内容和扩展名识别，未知二进制会拒绝，避免把乱码
  当文稿。扩展名写错但内容是可识别文档/图片时仍可读取。
- 依赖：新增 `python-docx`、`pypdf`、`python-pptx`、`openpyxl`、`striprtf`、
  `rapidocr_onnxruntime`、`pypdfium2`，已写入 `pyproject.toml`；已有环境需重新执行
  `pip install -e .`（或 `scripts/setup_runtime.ps1`）。旧版 Word 转换仍可选依赖
  Word/LibreOffice；扫描/图片 OCR 使用自带模型的 RapidOCR。
- 生成完成后，“检查与提醒”里可下载：
  - `reference_text.txt`：清洗后的参考文稿；
  - `reference_alignment.json`：同音校写、文稿独有、语音独有、不同音片段；
  - `display_edits.json` 同时保留 `reference_alignment` 审计。

## 2. 识别与文稿的关系

实现刻意不把整篇文稿塞进声学模型，避免“文本把没说出的字强塞进字幕”。流程是：

1. 先用选定本地后端（默认 Paraformer；SenseVoice 也可）按**人声**得到逐字时间戳；
   用户热词照旧参与识别和显示层热词纠写。
2. 把参考文稿与人声识别结果按“可发音单元”对齐：
   - 中文按无声调拼音；`的/地/得` 由 jieba 词性判断是否作助词，作助词时统一按
     `de` 对齐，避免“认真地”被拼音库读成 `di`；
   - 拉丁字母/数字按大小写不敏感的字面值；
   - 标点和空白不参与对齐，也不用于改写字幕时间轴。
3. 连续 **至少两个音节** 的同音对齐片段采用文稿写法（例如 `实验/食盐 → 拾言`、
   `的 → 地`）。这样能修正 ASR 的同音错字，也能保留文稿里的专名写法。
4. 其余全部以人声为准，不改：
   - 发音不同：`苹果` vs `香蕉`；
   - 语音多字：`社区 → 社务区` 中的人声多出的 `务`；
   - 语音少字：文稿有 `第一个项目` 而 ASR 只识别 `第个项目`，不会补 `一`；
   - 同一音节的孤立孤例（对齐块不足 2 个音节）不自动改，避免把正常词改坏。
5. 仅替换字，不增删字符：显示字符数、逐字时间、音频和视频时长都不变。

由此，“依据文本”体现为对**与声音同音的片段采用文稿写法**；“文本和人声不一样”
则保留人声识别结果。不是把文稿当作强制台词覆盖声音。

## 3. 产物和差异字段

`reference_alignment.json` 的主要字段：

- `homophone_corrections`：实际应用的同音改写
  `{before, after, char_from, char_to, start, end}`；
- `voice_differences`：未应用的差异，按操作分条：
  - `kind="different"`：文稿与语音发音/拼写不同，保留语音；
  - `kind="voice_only"`：语音有、文稿没有的片段，保留语音；
  - `kind="text_only"`：文稿有、语音没有的片段，不插入；
- `skipped_single_character_matches` / `counts`：因不足连续两音节而未改的孤立
  同音字；
- `matched_asr_chars` / `matched_ratio`：人声识别字中能与文稿对齐的比例；
- `counts`：上述各类数量；
- `source_format`：本次读取的格式（`text/docx/pdf/pdf-ocr/rtf/odt/pptx/xlsx/html/image-ocr/word/libreoffice/antiword`）；
- `reference_name`、`aligner`（`rapidfuzz`/`difflib`）和算法说明。

## 4. 网页接口与存储

- `POST /api/reference`（原始字节，头 `X-Filename`）→ 返回
  `{reference_id, name, chars, digest, bytes, format}`。
- 参考文稿保存在 `imports/<reference_id>/reference.txt`，元数据在
  `reference.json`。任务参数只携带 `reference_id`，不把正文重复传给每个任务。
- `POST /api/jobs` 的 `reference_id` 会解析为任务 `GenerateOptions` 的
  `reference_file/reference_name/reference_id`；同一内容用 digest 进入请求去重键。
- `GET /files/{task_id}/reference_text` 和 `reference_alignment` 提供下载。
- `cleanup_storage` 会保留仍被任务引用的参考文稿，删除无任务引用的孤儿文件。
- 网页清理按钮在有待提交视频或参考文稿时拒绝清理，避免误删刚上传的文稿。

## 5. 实测（非人工听感）

TTS 合成音 `欢迎使用拾言剪辑，这里是香蕉。` + 参考文稿
`欢迎使用拾言剪辑，这里是苹果，今天测试。`，本地 Paraformer 端到端：

| 阶段 | 结果 |
| --- | --- |
| ASR 原始转写 | `欢迎使用食盐剪辑这里是香蕉` |
| 参考对齐后的显示文字 | `欢迎使用拾言剪辑这里是香蕉` |
| 最终 SRT | `欢迎使用拾言剪辑。` / `这里是香蕉。` |

- `食盐 → 拾言` 被应用；
- 文稿中的 `苹果` 没有覆盖人声 `香蕉`；
- 文稿中的 `今天测试` 没有插入字幕；
- 原始 `transcript.json` 仍为 `食盐`；
- 本证据保存在
  `D:\一键口播\口播视频与体验文件等\C验收_2026-12-19\参考文稿端到端\`。

文档格式提取实测（同一套读取→清洗→对齐入口）：

| 输入 | 识别格式 | 实际提取（节选） |
| --- | --- | --- |
| Word 正文+表格+标题 `word_sample.docx` | `docx` | `参考文稿…欢迎使用拾言剪辑，这里是香蕉。…原文 苹果 改成 香蕉草莓` |
| Word 文本框 `word_textbox.docx` | `docx` | `正文里的文稿。 / 文本框里的文稿。`（文本框只出现一次） |
| Word 导出 PDF `word_sample.pdf` | `pdf` | 中文文字层可读，`拾言/香蕉` 与原文一致 |
| 扫描版 PDF `scanned_sample.pdf` | `pdf-ocr` | RapidOCR：`欢迎使用拾言剪辑，这里是香蕉` |
| 扫描图片 `scanned_sample.png` | `image-ocr` | RapidOCR：`欢迎使用拾言剪辑，这里是香蕉` |
| 旧版 Word `word_sample.doc` | `word` | 本机 Word 转 UTF-16/GB18030 文本后读取 |
| PPTX/XLSX/RTF/ODT/HTML | 对应格式 | 幻灯片正文与备注、单元格、RTF 文本、ODT 段落、HTML 正文 |

格式夹具在 `tests/fixtures/`，自动化用例覆盖 Word/PDF/扫描 PDF/图片/PPTX/XLSX/RTF/ODT/HTML
和内容识别；旧版 Word 的真实 Word 转换另以本机手工实测验证。同一 TTS 视频分别以
Word、PDF、扫描 PDF、图片作为参考文稿的四次端到端运行，保存在
`D:\一键口播\口播视频与体验文件等\C验收_2026-12-19\文档格式提取\`（含 `说明.md`、
`格式样例/` 和 `word_run/`、`pdf_run/`、`scanned_run/`、`image_run/`）。

## 6. 已知边界

- 不是强制对齐/二次声学重识别：不会补回 ASR 漏掉的字，也不会删除 ASR 多出的字；
  这是“声音优先”的直接结果。
- 非汉语/英文以外的文字没有拼音对齐，只会保留/报告差异。
- 连续同音块里的单字改动会被应用（例如文稿 `拾言` 对 ASR `拾验` 只改 `验→言`）；
  完全孤立的单音节同音错字不自动改。
- 规则不替代人工听辨：自动测试和 TTS 证据只能证明对齐/取舍逻辑，不能代替真人
  录音听感、字幕语义和画面验收。
- 扫描版 PDF/图片的 OCR 依赖本地 RapidOCR 及其模型；识别不到文字时给出明确提示。
  旧版 doc/wps/xls/ppt 依赖 Word 或 LibreOffice。
- Word 读取正文、表格和文本框；正文和文本框同时存在时，文本框文本会追加在正文之后。
  页眉、页脚和批注不参与提取；格式解析结果仍只用于与 ASR 对齐，不会覆盖人声。

## 7. 自动测试

```bash
python -m pytest -q tests/test_reference_text.py tests/test_text_review.py \
  tests/test_slip_detect.py tests/test_c_phase2.py tests/test_readable_subtitles.py
python -m pytest -q
```

- 本轮指定四个 C 验收文件（不含新增的 `test_reference_text.py`）：`75 passed`
- `tests/test_reference_text.py`：`15 passed`
- 全量：`367 passed, 4 subtests passed`
- 新增覆盖：编码/字幕文件清洗、Word 正文/表格/文本框、PDF 文字层、扫描 PDF 和图片的
  RapidOCR、旧版 Word 转换、PPTX/XLSX/RTF/ODT/HTML、内容识别和未知二进制拒绝、
  同音校写、文稿/语音多字少字、不同音、单音节跳过、`的/地/得` 助词对齐、拉丁大小写、
  显示层联动、主流程产物/警告、网页上传 Word/PDF、任务参数、参考文件下载/清理保留。

## 8. 代码位置

- `videocut/reference_text.py`：文档识别/提取（Word、PDF、图片、RTF、ODT、PPTX、XLSX、HTML、文本）、清洗、对齐和差异报告
- `videocut/speech_tools.py`：显示层接入与审计
- `videocut/pipeline.py`：参考文件校验、产物、结果路径和警告
- `videocut/web.py`：文本上传、任务解析、文件下载
- `videocut/jobs.py`：清理时保留被任务引用的参考文稿
- `videocut/webui/index.html`、`videocut/webui/studio.js`：上传/更换/移除和报告入口
- `videocut/cli.py`、`videocut/commands/generate_cmd.py`：`--reference-text-file`
- `pyproject.toml`：`python-docx`、`pypdf`、`python-pptx`、`openpyxl`、`striprtf`、
  `rapidocr_onnxruntime`、`pypdfium2`
- 测试：`tests/test_reference_text.py`、`tests/test_c_phase2.py`、`tests/test_web.py`、
  `tests/test_workspace_ui.py`；夹具在 `tests/fixtures/`（Word 文本框、中文 PDF）
