# 可读字幕功能 · 交付说明

> 基线：`Sandrine888/videocut-one-click-talking-head` main（`36eb153`）
> 日期：2026-12-08
> 范围：把语音识别结果分成容易阅读的字幕；不改变 A 的样式、不改变视频时长。

## 1. 这次补了什么

仓库 main 已有 C 的语义断句模块和主流程接入。本次补齐两个缺口：

1. **旧 `cut` 入口也走可读断句**
   - `videocut/output/local.py` 的 `generate_srt` 默认调用 C；
   - `videocut/commands/cut_cmd.py` 把成片宽高传进去，竖屏/横屏分别按
     12–16 / 16–22 字每行处理；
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
| 竖屏 | 每行 12–16 字，最多 2 行 |
| 横屏 | 每行 16–22 字，最多 2 行 |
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
- 每条句末有标点、每行 ≤16 字、最多 2 行；
- 旧 `generate_srt` 默认 C，`readable=False` 可回退；
- 横屏 22 字/行；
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
- 如果只想在现有 main 上打补丁，使用根目录的 `可读字幕功能.patch`：

  ```bash
  git apply --check 可读字幕功能.patch
  git apply 可读字幕功能.patch
  python -m pytest -q
  ```

  补丁基线为 `36eb153`（main，2026-12-08 拉取）。
- 目录内已带 `README.md`、`docs/C_可读字幕.md` 和使用示例，不需要额外生成文档。

