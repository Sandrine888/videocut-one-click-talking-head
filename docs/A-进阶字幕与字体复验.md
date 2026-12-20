# 拾言剪辑 · A-1 与进阶字幕交接

分支 `role-a/advanced-layouts-fonts` 基于团队 `494f379`，包含上一轮 A 的基础版修复。合并时请以整个分支为准，避免仅摘取最后一个提交漏掉基础版。进阶样式在原精修面板可选，快剪默认值不变。E 的团队真人验收仍然独立进行。

## B 和 E 复验

1. 在更多出片设置或精修面板选字幕字体。用黑底模板、100% 字号、15% 底边距及同一句“实践队走访了 12 个社区”，仅切换字体。依次是思源黑体、宋体、幼圆、微软雅黑、黑体、楷体、仿宋、隶书、华文行楷、华文新魏。查看 1.00 秒的“实、践、访”和数字。浏览器实际使用的字体与 FFmpeg 输出的字体名在本机十组逐一匹配。发布包只内置 OFL 思源黑体，其他字体依赖本机安装。缺失时显示未安装及实际替代字体，缺字见导出警告和 processing.json。
2. 在精修中选同一字体，将正文与高亮设为白色，关闭字幕动效。依次切换三种布局，改字后保存草稿，在同一浏览器和端口重新打开并重烧。复查 1.00 秒的横竖屏预览与 MP4。金句合为一行，短条在上，超长时提示拆句。教程可单独修改编号和标题，选择字幕靠上或靠下避开演示区。访谈可在当前字幕上手动更正姓名与左右侧，未确认身份不猜人名。长标签只在画面中缩略。
3. 访谈轮换样例在 0.33、1.00、1.65 秒依次显示林老师靠右、陈同学靠左、说话人靠左。测试台词与姓名用于排版，不代表画面中人物身份或原话。自动分人需要 B 的本地说话人模型，当前验证使用手动标签和模拟聚类输入。
4. 分别打开七个旧 ID 和无 subtitle_style 的旧任务，核对样式、保存和恢复。检查 35% 边距下长姓名的避脸效果。编辑预览是近似效果，重新导出后复用避脸偏移。切换文本、字号或位置后以最新成片为准。

## 联调

- `/api/presets?studio=1` 对应 `list_presets(studio=True)`。原七个 ID 不变，追加 quote、steps、interview，另返回 font_aliases、font_ratios、fonts。普通接口仍返回原四套。对接位置为 videocut/web.py、subtitle_style.py 和 presets 下三个同名 JSON。
- 精修控件在 videocut/webui/index.html、studio.js、studio.css。复用 readSubtitlePanel、writeSubtitlePanel、paint。逐条设置见下面的 JSON。键为从 1 开始的字幕序号。拆分继承当前标签，合并保留前条。手动值优先于聚类标签。标签与编号不写入 SRT 正文。
- videocut/pipeline.py、team_adapters.py 和 framing.py 负责传递分人结果、保留 D 高亮和整组避脸。D 可读取 layout.json 的 cues[].layout。anchor 为 left、center、right，bounds 为保守占用范围，顺序为左上右下，原点在输出画面左上角。bottom、tag_bottom 是正文和标签底边的纵坐标。shift_up 为避脸纵向位移，上移为正。ASS 使用 RoleA、RoleAShadow、RoleATag 三层。
- 旧基础版的模板、自选配色、字重、字号、位置和字幕动效开关继续有效。仅选人物访谈不会自动开启分人模型。

```json
{"preset":"interview","subtitle_style":{"effects":false,"layout_rows":{"1":{"speaker":"林老师","side":"right"},"2":{"speaker":"陈同学","side":"left"}}}}
```

```json
{"preset":"steps","subtitle_style":{"layout_rows":{"1":{"number":"02","title":"走访社区","zone":"upper"}}}}
```

## 验证记录

- `python -m pytest -q -rs tests` 通过 361 项和 4 个子测试，无跳过。新增测试在 tests/test_role_a_presets.py、tests/test_style_integration.py。
- `python -m pytest -q tests/test_role_a_presets.py tests/test_subtitle_style.py tests/test_style_integration.py` 可单独复验 A。
- 本机 Edge 面板、草稿、字体记录与 FFmpeg 烧录对照，1280×720 和 720×1280 各三套布局及长姓名，共 8 条真实短片重烧并解码，YuNet 每段取 6 帧，未报告未解决的避脸冲突。测试用固定字幕，浏览器与烧录字缘存在抗锯齿差异。
- B 清单中的 2 分 15 秒原素材未随本次附件提供，未复现原验收机的安装环境。本次用本机已有短片验证 A-1，不推断原机故障的唯一原因。样片与截图仅在本地验收包中。
