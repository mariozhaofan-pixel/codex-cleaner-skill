#!/usr/bin/env python3
"""Inspect Codex rollouts, largest first. Only --apply --recycle can change files."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

sys.dont_write_bytecode = True
from imageclean import clean_rollout, report_rollout


UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
EXCLUDED = re.compile(r"download|下载|下載|\$recycle\.bin", re.I)


def check_path(path):
    """Check each component before descending. Junctions are not always symlinks."""
    if not path.is_absolute() or (os.name == "nt" and not re.fullmatch("[A-Za-z]:", path.drive)):
        raise ValueError("Expected an absolute local path")
    for part in (*reversed(path.parents), path):
        if EXCLUDED.search(part.name) or part.name.rstrip(" .") != part.name or ":" in part.name:
            raise ValueError("Excluded path")
        s = part.lstat()
        if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400:
            raise ValueError("Link or reparse point")
    return s


def fingerprint(path):
    s = check_path(path)
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
        raise ValueError("Not a single regular file")
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def active(home, ids):
    if os.getenv("CODEX_THREAD_ID", "").lower() in ids:
        return True
    locks = home / "thread-writer-locks"
    try:
        if not stat.S_ISDIR(check_path(locks).st_mode):
            raise ValueError("Unexpected lock directory")
    except FileNotFoundError:
        return False
    for thread in ids:
        try:
            (locks / (thread + ".lock")).lstat()
            return True
        except FileNotFoundError:
            pass
    return False


def inventory(home, minimum, counts):
    files = []
    for name in ("sessions", "archived_sessions"):
        root = home / name
        stack = [root]
        while stack:
            folder = stack.pop()
            try:
                if not stat.S_ISDIR(check_path(folder).st_mode):
                    raise ValueError("Not a directory")
                with os.scandir(folder) as entries:
                    for entry in entries:
                        try:
                            if EXCLUDED.search(entry.name) or entry.is_symlink():
                                counts["excluded"] += 1
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                stack.append(Path(entry.path))
                            elif entry.name.startswith("rollout-") and entry.name.endswith((".jsonl", ".jsonl.zst")):
                                path = Path(entry.path)
                                identity = fingerprint(path)
                                counts["found"] += 1
                                if identity[2] < minimum:
                                    counts["below_minimum"] += 1
                                    continue
                                files.append((path, identity))
                        except ValueError:
                            counts["excluded"] += 1
                        except OSError:
                            counts["read_errors"] += 1
            except FileNotFoundError:
                if folder != root:
                    counts["changed_during_scan"] += 1
            except ValueError:
                counts["excluded"] += 1
            except OSError:
                counts["read_errors"] += 1
    return sorted(files, key=lambda row: (-row[1][2], str(row[0])))


def run(home, minimum=0, limit=0, apply=False, include_audio=False, audio_only=False, tool_only=False):
    counts = Counter(dict.fromkeys((
        "found", "inspected", "inspected_bytes", "image_rollouts", "image_related_lines",
        "candidate_bytes", "changed", "recycled_bytes", "new_bytes", "saved_bytes",
        "active", "changed_during_scan", "malformed", "below_minimum", "excluded",
        "read_errors", "apply_errors", "not_smaller", "limited","tool_audio_items",
        "tool_audio_encoded_bytes","media_candidates","audio_related_lines","media_related_lines"), 0))
    errors = Counter()
    for path, identity in inventory(home, minimum, counts):
        if limit and counts["inspected"] >= limit:
            counts["limited"] += 1
            continue
        ids = UUID.findall(path.name.lower())
        try:
            if active(home, ids):
                counts["active"] += 1
                continue
            if fingerprint(path) != identity:
                counts["changed_during_scan"] += 1
                continue
            counts["inspected"] += 1
            info = report_rollout(path, include_audio=include_audio, audio_only=audio_only, tool_only=tool_only)
            if fingerprint(path) != identity or info["size"] != identity[2]:
                counts["changed_during_scan"] += 1
                continue
            counts["inspected_bytes"] += info["size"]
            if info["malformed_json_lines"] or not info["line_count"]:
                counts["malformed"] += 1
                continue
            counts["tool_audio_items"] += info.get("tool_audio_items",0)
            counts["tool_audio_encoded_bytes"] += info.get("tool_audio_encoded_bytes",0)
            if not info["media_related_lines"]:
                continue
            if active(home, ids):
                counts["active"] += 1
                continue
            counts["media_candidates"] += 1
            counts["image_rollouts"] += int(any(info["marker_counts"].values()))
            for key in ("image_related_lines","audio_related_lines","media_related_lines"):
                counts[key] += info[key]
            counts["candidate_bytes"] += info["size"]
        except Exception as exc:
            # Includes damaged Zstandard streams. Never print paths or record contents.
            errors[type(exc).__name__] += 1
            counts["read_errors"] += 1
            continue
        if not apply:
            continue
        try:
            if fingerprint(path) != identity:
                counts["changed_during_scan"] += 1
                continue
            result = clean_rollout(path, None, ids[-1] if ids else None, recycle=True, include_audio=include_audio, audio_only=audio_only, tool_only=tool_only)
            if not result["changed"]:
                counts["not_smaller"] += 1
                continue
            counts["changed"] += 1
            counts["recycled_bytes"] += result["old_size"]
            counts["new_bytes"] += result["new_size"]
            counts["saved_bytes"] += result["saved_bytes"]
        except Exception as exc:
            errors[type(exc).__name__] += 1
            counts["apply_errors"] += 1
            # A recycle or post-write verification failure must halt further edits.
            break
    ok = not (counts["read_errors"] or counts["apply_errors"] or counts["malformed"])
    return {"mode": "apply" if apply else "report", "ok": ok, "include_tool_audio":include_audio, "audio_only":audio_only, "tool_only":tool_only, **counts, "errors": dict(errors)}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--min-mb", type=float, default=0, help="Minimum on-disk size in MiB")
    parser.add_argument("--limit", type=int, default=0, help="Inspect at most N inactive files (0 = all)")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--recycle", action="store_true")
    media = parser.add_mutually_exclusive_group()
    media.add_argument("--include-tool-audio", action="store_true",help="Include typed audio previews in tool results")
    parser.add_argument("--tool-only", action="store_true", help="Limit cleanup to embedded previews in typed tool outputs")
    media.add_argument("--audio-only", action="store_true",help="Remove only typed audio previews in tool results")
    parser.add_argument("--json", action="store_true", help="Print JSON (the default)")
    args = parser.parse_args()
    if args.apply != args.recycle:
        parser.error("Only --apply --recycle together allow changes")
    if args.limit < 0 or args.min_mb < 0 or not math.isfinite(args.min_mb):
        parser.error("Expected non-negative, finite limits")
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    try:
        if not stat.S_ISDIR(check_path(home).st_mode) or home == home.parent:
            raise ValueError("Invalid Codex home")
        result = run(home, args.min_mb * 1024**2, args.limit, args.apply, args.include_tool_audio, args.audio_only, args.tool_only)
    except (OSError, ValueError) as exc:
        result = {"ok": False, "error": type(exc).__name__}
    print(json.dumps(result, separators=(",", ":")))
    return 0 if result["ok"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
