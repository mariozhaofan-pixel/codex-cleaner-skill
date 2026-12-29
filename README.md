# Codex Cleaner Skill

在 Windows 上清点 Codex 的会话媒体、旧日志和缓存，按选定范围回收。可以只清工具试听，或同时清工具返回的图片与视频预览。支持普通及归档的 `.jsonl`、`.jsonl.zst` 会话。

[English](README.en.md) · [使用规则](SKILL.md) · [更新记录](CHANGELOG.md) · [MIT](LICENSE)

## 安装

需要 Windows 10/11、Windows PowerShell 和 Python 3.12 x64。在 PowerShell 中运行以下命令。已安装同名 Skill 时请先检查旧版本，避免覆盖本地修改。

```powershell
$skill = Join-Path $HOME '.codex\skills\codex-cleaner-skill'
git clone https://github.com/mariozhaofan-pixel/codex-cleaner-skill.git $skill
Set-Location -LiteralPath $skill
py -3.12 -m pip install --user --only-binary=:all: -r requirements.txt
py -3.12 -B -X utf8 scripts/codex_clean.py --version
```

也可从 [Releases](https://github.com/mariozhaofan-pixel/codex-cleaner-skill/releases) 下载 ZIP，解压后把含有 `SKILL.md` 的目录命名为 `codex-cleaner-skill`，放到 `$HOME\.codex\skills`，再运行上面最后三行。压缩会话依赖 `zstandard`。重开 Codex 后，可以用下面这句话试跑。

> $codex-cleaner-skill 先检查会话中的工具试听、预览图和超过 7 天的日志。只列出候选，保留下载、原素材和输出，不改文件。

## 先看报告

以下命令均为只读。默认使用 `CODEX_HOME`，未设置时使用用户目录下的 `.codex`。会话扫描按文件大小从大到小进行。

```powershell
py -3.12 -B -X utf8 scripts/codex_clean.py --scan --age 7 --json
py -3.12 -B -X utf8 scripts/rollout_batch.py --tool-only --include-tool-audio --limit 20
py -3.12 -B -X utf8 scripts/rollout_batch.py --audio-only
```

| 需求 | 命令或选项 |
| --- | --- |
| 指定一份会话 | `scripts/imageclean.py --thread <UUID>` 或 `--path <rollout 文件>` |
| 只处理工具图片及视频预览 | `--tool-only` |
| 工具预览和试听一起处理 | `--tool-only --include-tool-audio` |
| 只清工具试听，保留图片和用户录音 | `--audio-only` |
| 只看过期的桌面日志 | `scripts/codex_clean.py --scan --only desktop-logs --age 7` |
| 盘点 Codex、Claude Code、Pi、OpenCode 和 Gemini CLI | `scripts/codex_clean.py --scan --target all` |

**只清工具媒体时请保留 `--tool-only`。** 普通图片模式的范围还包括会话中的用户上传图片、生成结果、截图和文字里的内嵌媒体。文件系统中的原片和独立输出不在会话清理范围内。工具输出本身也可能是唯一副本，操作前请确认重要内容另有保存。

## 确认范围后执行

单会话和批量命令加 `--apply --recycle` 后，原始会话进入 Windows 回收站，精简版留在原路径。只会改写能缩小的文件。单会话使用 `--apply` 而不加 `--recycle` 会生成单独的备份和还原脚本。批量模式必须同时指定两个参数。清理缓存或旧日志需明确使用 `--clean --only <名称>`。从报告里选择可执行的项目，保留扫描时的范围、天数和媒体选项。

- **恢复**。先关闭使用相关会话的程序，另存清理后新增的消息，再从回收站核对原路径并还原。回收站占用磁盘，系统或其他软件可能清空它，不能保证长期可恢复。
- **跳过条件**。跳过被锁定的会话、下载目录、链接、已变更或损坏的记录。回收站不可用、容量未知或不够时停止。已安装插件仅盘点。大文件重写需要额外工作空间。涉及运行中的应用时检查报告中的 `blocked_by_running_app`。
- **项目抽帧**。仅支持指定的 `video-reverse-storyboard` 清单。使用 `scripts/evidence_cache.py --manifest <analysis_manifest.json> --group frames` 检查。执行前要核实原片、独立成品和项目外部引用。新版审阅记录需要本地安装匹配版本的 `review_progress.py`，缺失或校验不符时保留。此仓库不附带其他 Skill。
- **数据库**。只在明确指定并关闭 Codex 后，对单个支持的数据库执行 `--clean --only <数据库名> --vacuum`。它会原地整理 SQLite，无法从回收站撤销。常规扫描和清理不会执行此操作。

## 验证与许可

```powershell
py -3.12 -B -X utf8 -m unittest discover -s tests -v
```

测试使用临时目录和合成数据。报告可能包含本地路径，请在分享前检查。本项目是独立社区工具，使用 [MIT 许可证](LICENSE)。目标清单、路径解析和筛选逻辑改编自 Merlin-Arthur05 的 codex-clean 1.8.0，保留其 [原始 MIT 许可](LICENSE.codex-clean)。压缩依赖 [python-zstandard](https://github.com/indygreg/python-zstandard) 单独安装，遵循其自身许可。
