# FrameTrace

面向漫画、短剧和操作教程的视频分析 Skill 项目。目标是让分析结果可按时间回查，在关键内容完整的前提下减少模型用量。

## 在 Codex 中试用

安装后用 `$frame-trace` 调用，或直接引用仓库中的 [FrameTrace](skills/frame-trace/SKILL.md)。附上本地文件路径、BV 号、完整标题或框选的离线缓存截图。实际内容判断由读图和听音的会话完成。

> $frame-trace 看我框选的两条缓存。分别按时间整理主要事件。第一条里哪一处是最早能确认的告白？标出说话人不确定的地方。

> 只看这个录屏第 3 秒至第 6 秒。列出输入过的数值、最终状态、哪一秒有报错，说明能否确认保存成功。

入口会要求可用的本地素材和独立分析库。运行脚本需要 Python 3.10 或更新版本、FFmpeg 和 ffprobe。用 PowerShell 的 `Get-Command python,ffmpeg,ffprobe` 核对路径。基础功能不需要购买 API 或自动下载模型。语音转写需要本机已有的 faster-whisper、NumPy 和离线模型，无法识别时保留缺口。接收音频的会话须实际核听。

用户级安装时，将 `skills/frame-trace` 完整复制到 `~/.codex/skills/frame-trace`，打开新会话核对。Windows 下若 PATH 缺少 FFmpeg 或 ffprobe，Skill 会在 `~/.codex/tools/frame-trace/` 查找对应的可执行文件。仓库不附带二进制文件。运行仓库测试时仍需将两项工具加入测试进程的 PATH。

## 复查结果

每次任务单独建档。先看 `report.md` 的结论、允许范围和缺口，再点开 `timeline.md` 中的原片时间回看证据。精确秒数保留在 `timeline.json`。提取数量、实际阅读和核实范围见 `coverage.json`。归档可能包含私人信息，请保存在仓库外。

| 情况 | 应看到的结果 |
|---|---|
| 仅核对最后一段 | 结论限定在这一段，未排查更早事件 |
| 字幕与原声冲突 | 同时保留文字、听到的内容和时间依据 |
| 讲解提到某个参数 | 目标和实际选中分开，缺少导出证据时明确未知 |
| 要求只在本机处理 | 不把素材或衍生内容交给云端会话或插件，离线能力不足时记录受阻 |

## 验证与开发

- 在本机检查视频与音轨，建立可复用的时间线。
- 按问题核对画面文字、动作、原声和操作结果，保留来源时间与不确定项。
- 当证据不足时补看局部，区分已确认的事实、推断和无法确认的内容。

运行 `python -B -m unittest discover -s tests -v` 检查合成输入、失败分支和证据绑定。[评测说明](evaluation/README.md)介绍匿名复核、重判和按周期统计模型用量。演示、历史重放和正式验收分开记录。开发约定见 [AGENTS.md](AGENTS.md)，术语见 [GLOSSARY.md](GLOSSARY.md)。

同片追问先按[复用与换版](skills/frame-trace/references/reuse.md)核对版本。[八组同题对照](evaluation/comparison.md)提供同一合成片的实测记录，供开发和验收复查。

请勿在公开工单或提交中附带私人素材、账号信息或凭据。
