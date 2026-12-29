# Codex Cleaner Skill

Inspect Codex media in active and archived session folders on Windows. Recycle selected tool previews, old desktop logs and supported caches. Both plain JSONL and Zstandard-compressed sessions are supported. Scans are read-only by default.

[中文](README.md) · [Skill instructions](SKILL.md) · [MIT](LICENSE)

## Install

Use Windows 10 or 11 with Windows PowerShell and Python 3.12 x64. Run the following in PowerShell from a new install location.

```powershell
$skill = Join-Path $HOME '.codex\skills\codex-cleaner-skill'
git clone https://github.com/mariozhaofan-pixel/codex-cleaner-skill.git $skill
Set-Location -LiteralPath $skill
py -3.12 -m pip install --user --only-binary=:all: -r requirements.txt
py -3.12 -B -X utf8 scripts/codex_clean.py --version
```

Alternatively, unpack a [release archive](https://github.com/mariozhaofan-pixel/codex-cleaner-skill/releases) into the same skill directory and install the dependency. Restart Codex and try this request.

> $codex-cleaner-skill Report old logs and tool previews. Keep my uploads and generated files. Do not change any files.

## Read-only examples

```powershell
py -3.12 -B -X utf8 scripts/codex_clean.py --scan --age 7 --json
py -3.12 -B -X utf8 scripts/rollout_batch.py --tool-only --include-tool-audio --limit 20
py -3.12 -B -X utf8 scripts/rollout_batch.py --audio-only
```

Use `scripts/imageclean.py --thread <UUID>` or `--path <file>` to inspect a single rollout. Both session commands accept the same media options. The session root defaults to `$HOME\.codex` and respects `CODEX_HOME`.

| Scope | Flags |
| --- | --- |
| Only typed image and video previews from tools | `--tool-only` |
| Include tool audio playback | `--tool-only --include-tool-audio` |
| Tool audio only | `--audio-only` |

**Without `--tool-only` the image mode also targets embedded user images, generated results, screenshots and inline media in text.** Check that important content exists separately. Even tool responses may contain unique files.

## Applying changes

Keep the scope and filters from the scan. Append `--apply --recycle` to a session command to recycle the original and place a smaller file at the same path. Single-thread `--apply` alone creates a separate backup and a restore script. Batch edits require both flags. Locked and malformed sessions are skipped. Rewriting requires additional working space.

- To recycle selected caches use `--clean --only <item>` with the same age cutoff. Check for active applications. Installed plugins are inventory-only. Use `--scan --target all` to include Claude Code, Pi, OpenCode and Gemini CLI in the report.
- For video review files, inspect a supported manifest with `scripts/evidence_cache.py --manifest <analysis_manifest.json> --group frames`. Check project dependencies before applying. Modern ledgers require a matching local validator from the separate video-reverse-storyboard skill. Unverified ledgers block cleanup.
- SQLite maintenance requires a single supported database, the app closed, and explicit `--clean --only <database> --vacuum`. This operation modifies the database in place and cannot be undone through the Recycle Bin.
- The Recycle Bin consumes space and can be emptied by the OS or other software. Unknown or insufficient capacity stops recycling. To restore a session, close the app, preserve any newer messages, check the original path and restore the previous file.

Run `py -3.12 -B -X utf8 -m unittest discover -s tests -v` for synthetic tests. Reports may contain private paths. Review them before sharing.

This independent project is [MIT licensed](LICENSE). The registry, lookup and filter helpers derive from codex-clean 1.8.0 by Merlin-Arthur05 under its [original MIT license](LICENSE.codex-clean). The separately installed [python-zstandard](https://github.com/indygreg/python-zstandard) package has its own license.
