# 基于 VideoCut 的二次开发，一键剪辑口播视频

> 目标：导入一段口播原片 → 一键生成 → 预览 → 下载，产出可直接发布的成片（规范字幕 + 基础动效 + 可选轻剪）。

本仓库在 VideoCut 现有代码上做二次开发，按《一键口播字幕与动效需求报告》整改，不做模型选型评测。当前五个整改方向：

1. **一键流程**：把 `cut` 的三次人工确认收敛为一次调用，串起导入 → 转录 → 轻剪 → 字幕 → 动效 → 导出。
2. **字幕可读**：替掉「满 15 字硬切」，按意思断句、恢复标点、术语专名不跨条，剪辑后时间轴对齐。
3. **基础动效**：字幕淡入、重点词强调、章节角标、横竖屏安全区，做成默认模板而非每次靠模型发挥。
4. **交付闭环**：预览、下载 MP4 / SRT、每次跑完自动核验。
5. **参考文稿**：可选上传 Word、PDF、图片、RTF、ODT、PPTX、XLSX、HTML 或文本，按同音对齐辅助校写；文本和人声不同处始终依据人声。

## B 主流程当前可试用

Windows 下准备好项目依赖、FFmpeg 和模型后，双击根目录的 **打开口播工具.bat**。网页接受 MP4 / MOV，可预览成片、保存 MP4 和 SRT。

- **快剪**是默认模式。本地识别语音、添加字幕，保留全部发言。可以选择删除长停顿。识别直接读取本机 FunASR 模型。新电脑可将准备好的完整 `speech_seaco_paraformer_large_asr_nat-zh-cn-16k-common-vocab8404-pytorch` 模型目录复制为 `models/paraformer-zh/`，已有的默认模型缓存也可使用。
- **进阶版**使用同一套本地识别和导出流程。首次进入时，选择服务商、填写模型与自己的 API Key，兼容服务另填地址，再点“测试并保存”。分析只发送片段编号和转写文字。默认生成重说、重复和冗余的删减建议，显示原话、原片时间和理由。勾选后点击“应用所选建议并导出”，也可在生成前开启“自动应用精简”。服务失败时点击“用快剪继续”，可复用已有转写。

网页使用 `python -m videocut.cli serve` 启动。命令行 `python -m videocut.cli generate 原片.mp4` 默认快剪。进阶模式使用 `--mode advanced`，需要先在本机网页配置，选加 `--auto-apply` 执行自动精简。

### 使用参考文稿（可选）

网页工作台“参考文稿”一行可上传 Word（`.docx`，以及本机 Word 可转换的旧版 `.doc`）、
PDF、图片（`png/jpg/jpeg/bmp/tif/tiff/webp`）、RTF、ODT、PPTX、XLSX、HTML 和常见文本
（`.txt/.md/.srt/.vtt` 等，≤20 MB、清洗后 ≤5 万字），显示名称、识别格式和字数，支持
更换/移除；批量任务共用当前文稿。Word 读取正文、表格和文本框，PDF 读取文字层；扫描版
PDF 和图片使用本地 RapidOCR 识别。旧版 `.doc/.wps/.xls/.ppt` 需要本机 Word 或
LibreOffice 转换。命令行对应：

```bash
python -m videocut.cli generate 原片.mp4 --reference-text-file 参考文稿.txt
```

识别仍以人声 ASR 逐字结果为准；参考文稿只在**连续两个及以上音节同音**的对齐
片段采用文稿写法（如 `实验 → 拾言`、`的 → 地`）。发音不同、人声多字或少字、
文稿独有的内容都保留人声，不增删字符、不改变时间轴；文稿不会直接喂给声学模型。
任务完成后可下载 `reference_text.txt`、`reference_alignment.json`，查看同音校正
和 `different / voice_only / text_only` 差异。详见
[参考文稿对齐](docs/C_参考文稿对齐.md)。

### 切换字幕字体

网页“可选设置 → 字幕字体”可填写本机已安装的字体名称，例如 `Microsoft YaHei`（微软雅黑）、`SimHei`（黑体）、`KaiTi`（楷体）、`SimSun`（宋体）或 `Source Han Sans SC`（思源黑体）。留空使用模板默认字体；字体缺失时由系统回退。命令行对应：

```bash
python -m videocut.cli generate 原片.mp4 --font "KaiTi"
```

字体只改变字幕样式，不触发重新识别；已有任务可在结果页修改字幕后重新烧录。

#### 商用字体素材包

设置里的“导入商用字体包”会把 `商用字体素材包2026.zip` 安全解压到代码自动创建的
`D:\一键口播\字体素材库`（也可用环境变量 `VIDEOCUT_FONT_LIBRARY` 指定），
生成 `font_manifest.json` 后，字体下拉框会按字体家族列出，选中即以
`pack:<family-id>` 重新生成成片。当前素材包已导入 80 个家族、287 个字体文件。
命令行可执行 `python -m videocut.fonts import`；字体文件和素材包不随仓库提交。
更多本轮改动见 [C 第三轮交付与验收](docs/C_第三轮交付与验收_2026-12-18.md)。

### 只有转录 JSON 时：直接生成可读 SRT

```bash
python -m videocut.cli subtitles mapped_transcript.json \
  --out readable.srt \
  --report readable_report.json \
  --width 720 --height 1280
```

断句、标点、术语/数字/英文缩写保护、每行字数与 9 字/秒上限都由 C 模块负责，
不重新识别、不转码。`--width/--height` 决定竖屏 12–16 字或横屏 18–24 字策略
（单条约 ≤30/≤45 字；英文每行 35–45 字符、最多 2 行）；人工修改的字幕不受此限制。
详细规则见 [C 可读字幕](docs/C_可读字幕.md)。

**当前为 A+B+C+D+E 集成试用版：** 快剪和进阶版默认使用 C 的语义断句、A 的模板与排版、D 的基础动效（支持横竖屏缩放/裁切）和 E 的六类自检，JSON、SRT、ASS 共用最终字幕与分行；旧 `cut` 的 `generate_srt` 也已默认切到 C（需要旧行为时传 `readable=False`）。默认启动无需填写适配器参数。自动检查通过不能代替字幕听辨、音画同步和视觉人工验收。Windows 便携包包含运行环境、FFmpeg 与本地模型，解压后双击启动；步骤见 [快剪试用步骤](docs/快剪试用步骤.md)，源码接口见 [B 主流程接口与运行方式](docs/B主流程接口与运行方式.md)，跨模块改动见 [跨模块改动确认清单](docs/跨模块改动确认清单_2026-12-14.md)。

## 环境与约定

- Python 3.11 + FFmpeg（含 libass / libx264）；转写默认用本地 FunASR，离线、免费、自带逐字时间戳。
- 新机器首次运行：

  ```powershell
  powershell -ExecutionPolicy Bypass -File .\scripts\setup_runtime.ps1
  ```

  脚本会创建 `venv_build`、安装 `pyproject.toml` 依赖，并把 `paraformer-zh` 下载到
  `models/paraformer-zh/`（约 1 GB）。完成后双击 `打开口播工具.bat`。
- 旧 `cut` 命令保留原有交互，`--skip-ai` 仅适用于该命令；`generate_srt` 默认已使用 C 的可读断句，需要旧「满 15 字 / 3 秒」行为时传 `readable=False`。
- 旧命令的 API 与模型在 `llm_profiles.json` 中按方案名配置，用 `vc.bat -p 方案名` 切换；Key 用 `vc.bat --set-key 方案名` 加密保存，不要写进仓库。
- 构建环境 `venv/`、`venv_build/`、`installer/`、`dist/`、`build/`，以及 `output/`、`results/`、演示视频和字幕产物均不入库。

---

## 上游 README（VideoCut 原版）

> 智能口播视频剪辑工具 - 自动识别口误，一键生成精剪视频

## 功能特点

- **智能转录** - 自动将视频语音转为文字，带精确时间戳
- **AI 文案重组** - 分析转录内容，生成精简方案（可选）
- **口误识别** - 自动识别口误、语气词、长静音
- **一键剪辑** - 确认后自动剪辑，输出成品视频
- **多种输出** - 支持本地烧录字幕或推送剪映草稿箱

## 安装

```bash
pip install videocut
```

### 系统要求

- Python 3.10+
- FFmpeg（视频处理）
- 约 2GB 磁盘空间（语音识别模型）

### 安装 FFmpeg

```bash
# macOS
brew install ffmpeg

# Windows (使用 Chocolatey)
choco install ffmpeg

# Ubuntu/Debian
sudo apt install ffmpeg
```

## 快速开始

### 1. 首次配置

```bash
videocut init
```

按提示完成：
1. 输入 License Key
2. 配置 AI 服务（OpenAI/Claude/兼容服务）
3. 选择默认输出方式（本地/剪映）

### 2. 剪辑视频

```bash
videocut cut 口播视频.mp4
```

工具会自动：
1. 转录视频内容（首次运行会下载模型）
2. AI 分析生成重组方案（可选）
3. 识别口误、语气词、静音
4. 显示删除任务，等待确认
5. 执行剪辑，输出成品

### 3. 查看状态

```bash
videocut status
```

显示 License 有效期和当前配置。

## 命令参考

### videocut cut

剪辑视频的主命令。

```bash
videocut cut <video> [OPTIONS]

Options:
  -o, --output [local|jianying]  输出方式
                                 local: 本地输出（可烧录字幕）
                                 jianying: 推送到剪映草稿箱
  --skip-ai                      跳过 AI 文案重组
  --help                         显示帮助
```

示例：

```bash
# 基础用法
videocut cut video.mp4

# 跳过 AI 分析（更快）
videocut cut video.mp4 --skip-ai

# 输出到剪映
videocut cut video.mp4 -o jianying
```

### videocut init

首次配置向导。

### videocut status

查看 License 和配置状态。

### videocut config

修改现有配置。

## 识别能力

| 类型 | 说明 | 示例 |
|------|------|------|
| 重复型口误 | 连续重复的短语 | "这是这是一个" |
| 卡顿型口误 | 连续重复的字 | "我是是测试" |
| 语气词 | 无意义的填充词 | "嗯"、"啊"、"呃" |
| 长静音 | 超过1秒的停顿 | 句间超长停顿 |

## 输出文件

本地输出时，会生成以下文件：

```
原视频.mp4
├── 原视频_cut.mp4      # 剪辑后的视频
├── 原视频_cut.srt      # SRT 字幕文件
└── 原视频_final.mp4    # 烧录字幕后的最终视频
```

## 配置文件

配置存储在 `~/.videocut/config.json`：

```json
{
  "license_key": "VC-XXXX-XXXX-XXXX",
  "output_mode": "local",
  "llm": {
    "provider": "openai",
    "model": "gpt-4o"
  }
}
```

## 常见问题

### Q: 首次运行很慢？

A: 首次运行会下载语音识别模型（约1GB），后续会使用缓存。

### Q: 如何跳过 AI 分析？

A: 使用 `--skip-ai` 参数：`videocut cut video.mp4 --skip-ai`

### Q: 支持哪些视频格式？

A: 支持 FFmpeg 能处理的所有格式，包括 MP4、MOV、AVI、MKV 等。

### Q: 剪映输出失败？

A: 确保剪映已安装并至少打开过一次，让它创建草稿目录。

### Q: API Key 安全吗？

A: API Key 使用设备特定密钥加密存储，不会明文保存。

## 效率数据

- **手动剪辑**: 约 30-60 分钟/视频
- **使用 Videocut**: 约 3-5 分钟/视频
- **时间节省**: 约 90%

## License

MIT License

---

Made with Claude Code
