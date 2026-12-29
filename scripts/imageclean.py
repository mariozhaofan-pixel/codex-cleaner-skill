#!/usr/bin/env python3
"""Inspect one Codex JSONL or JSONL.ZST rollout. Use --apply to edit it."""
from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import uuid
from collections import Counter

DATA = re.compile(r"data:(?:image|video)/[\w.+-]+(?:;[\w.-]+=[\w.-]+)*;base64,[A-Za-z0-9+/]{8,}={0,2}", re.I)
BARE = re.compile(r"(?:iVBORw0KGgo|/9j/|R0lGOD[lh]|UklGR|Qk[A-Za-z0-9]|SUkqAA|TU0AKg)[A-Za-z0-9+/]{32,}={0,2}")
PLACE = "[embedded image removed]"
AUDIO = re.compile(r"data:audio/[\w.+-]+;base64,[A-Za-z0-9+/]{64,}={0,2}", re.I)


def audio_preview(item):
    """Only typed playback items inside a tool's output. Never parse user audio or file paths."""
    url = item.get("audio_url")
    return (item.get("type") == "input_audio" and isinstance(url, str)
            and set(item) <= {"type", "audio_url", "detail"}
            and AUDIO.fullmatch(url) is not None)


def real_media(match):
    """Keep code examples and incidental prose, including short fake data URLs."""
    b64 = match[0].split(",", 1)[1]
    if len(b64) < 32 or len(b64) % 4 == 1:
        return False
    try:
        header = base64.b64decode(b64[:32], validate=True)
    except (ValueError, binascii.Error):
        return False
    return (header.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a",
                               b"BM", b"II*\x00", b"MM\x00*", b"\x1aE\xdf\xa3", b"\x00\x00\x01\x00"))
            or header[4:8] == b"ftyp" or (header[:4]==b"RIFF" and header[8:12] in (b"WEBP", b"AVI "))
            or header.lstrip().startswith((b"<svg", b"<?xml")))
ID = re.compile(r"[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}", re.I)
KEYS = ("function_outputs_textified", "removed_input_image", "removed_image_url",
        "removed_image_text_tags", "cleared_event_images", "inline_data_urls_textified",
        "image_generation_results_textified", "message_input_images", "screenshots",
        "dropped_malformed_json_lines", "repaired_non_strict_json_lines")


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).absolute()


def checked(path, *, exists=True):
    s = os.fspath(path)
    if s.startswith("\\\\?\\") and len(s) > 6 and s[5:7] == ":\\":
        s = s[4:]
    p = Path(s).expanduser().absolute()
    if ".." in p.parts or (os.name == "nt" and (p.drive.startswith("\\") or ":" in str(p)[2:])):
        raise ValueError("Non-local or ambiguous path")
    for q in (*reversed(p.parents), p):
        if re.search(r"download|下载|下載", q.name, re.I) or q.name.lower() == "$recycle.bin":
            raise ValueError(f"Protected directory: {q.name}")
        try:
            st = q.lstat()
        except FileNotFoundError:
            if not exists:
                continue
            raise
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 1024:
            raise ValueError(f"Link or reparse point: {q}")
    return p


def resolve_rollout(thread, path, state_db):
    tid = thread.removeprefix("codex://threads/").strip("/") if thread else None
    if tid and not ID.fullmatch(tid):
        raise ValueError("A thread UUID is required")
    if path:
        return tid, checked(path)
    if not tid:
        raise ValueError("Provide --thread or --path")
    db = checked(state_db or codex_home() / "state_5.sqlite")
    with contextlib.closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        row = con.execute("SELECT rollout_path FROM threads WHERE id=?", (tid,)).fetchone()
    if not row:
        raise ValueError("No such thread")
    p = checked(row[0], exists=False)
    if not p.exists() and p.name.endswith(".jsonl"):
        p = checked(str(p) + ".zst")
    if not any(p.is_relative_to(db.parent / d) for d in ("sessions", "archived_sessions")):
        raise ValueError("Thread points outside the session directories")
    return tid, checked(p)


def zstd_module():
    try:
        import zstandard
    except ImportError as err:
        raise RuntimeError("Install requirements.txt with the same Python interpreter to read .zst sessions") from err
    return zstandard


def records(path):
    """Reject truncated zstd frames, including truncation at a JSON line boundary."""
    with path.open("rb") as f:
        if not path.name.endswith(".zst"):
            yield from f
            return
        zstd = zstd_module()
        pending = bytearray()
        decoder = None
        while chunk := f.read(64 * 1024):
            while chunk:
                if decoder is None or decoder.eof:
                    decoder = zstd.ZstdDecompressor().decompressobj()
                data = decoder.decompress(chunk)
                chunk = decoder.unused_data
                start = 0
                while (end := data.find(b"\n", start)) >= 0:
                    pending.extend(data[start:end + 1])
                    yield bytes(pending)
                    pending.clear()
                    start = end + 1
                pending.extend(data[start:])
        if decoder is None or not decoder.eof:
            raise ValueError("Empty or truncated Zstandard frame")
        if pending:
            yield bytes(pending)


def embedded(value):
    if isinstance(value, str):
        return any(real_media(match) for match in DATA.finditer(value))
    if isinstance(value, dict):
        return any(embedded(v) for v in value.values())
    if isinstance(value, list):
        return any(embedded(v) for v in value)
    return False


def clean(value, c, field="", *, include_audio=False, tool_output=False, audio_only=False):
    if isinstance(value, str):
        if audio_only or "data:" not in value.lower():
            return value
        def replace(match):
            if not real_media(match):
                return match[0]
            c["inline_data_urls_textified"] += 1
            return PLACE
        return DATA.sub(replace, value)
    if isinstance(value, list):
        out = []
        for i, item in enumerate(value):
            if isinstance(item, dict):
                t = item.get("type")
                if tool_output and audio_preview(item):
                    c["tool_audio_items"] += 1
                    c["tool_audio_encoded_bytes"] += len(item["audio_url"])
                    if include_audio:
                        c["removed_audio_items"] += 1
                        out.append({"type":"input_text","text":"[tool audio preview removed]"})
                    else:
                        out.append(item)
                    continue
                url = item.get("image_url", item.get("video_url", item.get("url")))
                image = not audio_only and t in ("input_image", "image_url", "image", "input_video") and embedded(url)
                if image:
                    c["removed_image_url" if t == "image_url" else "removed_input_image"] += 1
                    if field == "content" and t == "input_image":
                        c["message_input_images"] += 1
                    if t == "image":
                        out.append({"type": "text", "text": PLACE, "text_elements": []})
                    else:
                        out.append({"type": "input_text", "text": PLACE})
                    continue
                if not audio_only and t == "input_text" and item.get("text") in ("<image>", "</image>"):
                    j = i + (1 if item["text"] == "<image>" else -1)
                    if 0 <= j < len(value) and isinstance(value[j], dict) and embedded(value[j].get("image_url")):
                        c["removed_image_text_tags"] += 1
                        continue
            out.append(clean(item, c, field, include_audio=include_audio, tool_output=tool_output, audio_only=audio_only))
        return out
    if isinstance(value, dict):
        t = value.get("type")
        for key, item in list(value.items()):
            if not audio_only and key == "images" and t == "user_message" and isinstance(item, list):
                keep = [v for v in item if not embedded(v)]
                c["cleared_event_images"] += len(item) - len(keep)
                value[key] = keep
            elif not audio_only and key == "result" and t == "image_generation_end" and isinstance(item, str) and (DATA.fullmatch(item) or BARE.fullmatch(item)):
                value[key] = PLACE
                c["image_generation_results_textified"] += 1
            elif not audio_only and key == "screenshot" and isinstance(item, dict) and embedded(item.get("url")):
                del value[key]
                c["screenshots"] += 1
            else:
                is_tool = key == "output" and t in ("function_call_output","custom_tool_call_output")
                before = image_changes(c)
                value[key] = clean(item, c, key, include_audio=include_audio, tool_output=is_tool, audio_only=audio_only)
                if is_tool and image_changes(c) > before:
                    c["function_outputs_textified"] += 1
    return value


def clean_tool_previews(value, c, *, include_audio, audio_only):
    """Walk the event envelope. Leave user, generated and free-text payloads intact."""
    if isinstance(value, list):
        for entry in value:
            clean_tool_previews(entry, c, include_audio=include_audio, audio_only=audio_only)
        return
    if not isinstance(value, dict):
        return
    kind = value.get("type")
    if kind in ("user_message", "image_generation_end") or value.get("role") == "user":
        return
    if kind not in ("function_call_output", "custom_tool_call_output"):
        for child in value.values():
            if isinstance(child, (dict, list)):
                clean_tool_previews(child, c, include_audio=include_audio, audio_only=audio_only)
        return
    output = value.get("output")
    if not isinstance(output, list):
        return
    changed = False
    for index, item in enumerate(output):
        if not isinstance(item, dict):
            continue
        if audio_preview(item):
            c["tool_audio_items"] += 1
            c["tool_audio_encoded_bytes"] += len(item["audio_url"])
            if include_audio:
                c["removed_audio_items"] += 1
                output[index] = {"type": "input_text", "text": "[tool audio preview removed]"}
            continue
        t = item.get("type")
        if audio_only or t not in ("input_image", "image_url", "image", "input_video"):
            continue
        key = next((k for k in ("image_url", "video_url", "url") if k in item), None)
        if not key or set(item) - {"type", key, "detail", "size", "mime_type", "metadata"} or item.get("metadata"):
            continue
        url = item[key]
        if isinstance(url, dict) and set(url) <= {"url", "detail"}:
            url = url.get("url")
        match = DATA.fullmatch(url) if isinstance(url, str) else None
        if not match or not real_media(match):
            continue
        c["removed_image_url" if t == "image_url" else "removed_input_image"] += 1
        output[index] = ({"type": "text", "text": PLACE, "text_elements": []}
                         if t == "image" else {"type": "input_text", "text": PLACE})
        changed = True
    if changed:
        c["function_outputs_textified"] += 1


def changes(c):
    return c.total() - c["tool_audio_items"] - c["tool_audio_encoded_bytes"]


def image_changes(c):
    return changes(c) - c["removed_audio_items"]


def _strict(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def _read(raw):
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_strict,
                     parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Non-finite JSON value")))
    if not isinstance(obj, dict):
        raise ValueError("Expected a JSON object")
    return obj


def _process(path, dest=None, *, include_audio=False, audio_only=False, tool_only=False):
    counts = Counter(dict.fromkeys(KEYS, 0))
    types = Counter()
    before = hashlib.sha256()
    after = hashlib.sha256()
    bad = n = raw_size = out_size = affected = image_lines = audio_lines = 0
    for n, raw in enumerate(records(path), 1):
        before.update(raw)
        raw_size += len(raw)
        try:
            obj = _read(raw)
        except ValueError as exc:
            if dest is not None:
                raise ValueError(f"Invalid record at line {n}, entire original preserved") from exc
            bad += 1
            continue
        types[str(obj.get("type", "?"))] += 1
        previous = changes(counts)
        old_audio = counts["removed_audio_items"]
        if b"data:" in raw or b"image_generation_end" in raw or b"\\u" in raw or b"DATA:" in raw:
            transform = clean_tool_previews if tool_only else clean
            transform(obj, counts, include_audio=include_audio or audio_only, audio_only=audio_only)
        if previous != changes(counts):
            affected += 1
            image_lines += int(previous - old_audio != image_changes(counts))
            audio_lines += int(old_audio != counts["removed_audio_items"])
            raw = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8") + b"\n"
        after.update(raw)
        out_size += len(raw)
        if dest is not None:
            dest.write(raw)
    counts["lines"] = n
    return {"path": str(path), "exists": True, "size": path.stat().st_size, "line_count": n,
            "type_counts": dict(types), "image_related_lines": image_lines,
            "audio_related_lines": audio_lines, "media_related_lines": affected,
            "function_image_outputs": counts["function_outputs_textified"],
            "message_input_images": counts["message_input_images"],
            "tool_audio_items": counts["tool_audio_items"],
            "tool_audio_encoded_bytes": counts["tool_audio_encoded_bytes"],
            "include_tool_audio": include_audio,
            "audio_only": audio_only, "tool_only": tool_only,
            "event_images": counts["cleared_event_images"],
            "image_generation_results": counts["image_generation_results_textified"],
            "marker_counts": {"data:image/": counts["inline_data_urls_textified"] + counts["cleared_event_images"] + counts["screenshots"] + counts["removed_input_image"] + counts["removed_image_url"],
                              "input_image": counts["removed_input_image"], "image_url": counts["removed_image_url"],
                              "image_generation_result": counts["image_generation_results_textified"]},
            "malformed_json_lines": bad, "non_strict_json_lines": 0, "stats": dict(counts),
            "uncompressed_bytes": raw_size, "clean_uncompressed_bytes": None if bad else out_size,
            "estimated_size_without_image_strings": None if bad or path.name.endswith(".zst") else out_size,
            "source_digest": before.hexdigest(), "clean_digest": after.hexdigest()}


def report_rollout(path, *, include_audio=False, audio_only=False, tool_only=False):
    return _process(checked(path), include_audio=include_audio, audio_only=audio_only, tool_only=tool_only)


def validate_no_image_markers(path, expected=None):
    info = report_rollout(path, include_audio=bool(expected and expected.get("include_tool_audio")),
                          audio_only=bool(expected and expected.get("audio_only")),
                          tool_only=bool(expected and expected.get("tool_only")))
    if info["malformed_json_lines"] or info["media_related_lines"] or not info["line_count"]:
        raise ValueError("Validation failed: invalid JSONL, empty history, or residual media")
    if expected and (expected["line_count"] != info["line_count"] or expected["clean_digest"] != info["source_digest"]):
        raise ValueError("History length or content changed")
    return info["marker_counts"]


def _identity(p):
    st = checked(p).stat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError("Expected a single regular file")
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _idle(p, thread_id):
    ids = {i.lower() for i in ID.findall(p.name)}
    if thread_id:
        if not ID.fullmatch(thread_id):
            raise ValueError("Invalid thread id")
        ids.add(thread_id.lower())
    homes = {codex_home(), *(parent.parent for parent in p.parents if parent.name.lower() in ("sessions", "archived_sessions"))}
    if os.getenv("CODEX_THREAD_ID", "").lower() in ids or any(
        (base / "thread-writer-locks" / (i + ".lock")).exists() for i in ids for base in homes
    ):
        raise RuntimeError("Thread currently has a writer lock")


@contextlib.contextmanager
def _deny_writes(p):
    if os.name != "nt":
        raise RuntimeError("Applying session cleanup requires Windows")
    import ctypes
    from ctypes import wintypes
    dll = ctypes.WinDLL("kernel32", use_last_error=True)
    create = dll.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    dll.CloseHandle.argtypes = (wintypes.HANDLE,)
    # Allow reading and recycling, refuse a competing writer.
    h = create(str(p), 0x80000000, 1 | 4, None, 3, 0x00200000, None)
    if h == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        dll.CloseHandle(h)


def _backup(path, root, manifest):
    bdir = checked(root, exists=False) / ("rollout-session-imageclean-" +
            dt.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:10])
    bdir.mkdir(parents=True, exist_ok=False)
    checked(bdir)
    backup = bdir / path.name
    shutil.copy2(path, backup)
    if backup.stat().st_size != manifest["old_size"]:
        raise RuntimeError("Backup size mismatch")
    restore = bdir / "restore.ps1"
    restore.write_text("$ErrorActionPreference = 'Stop'\nCopy-Item -LiteralPath '" +
                       str(backup).replace("'", "''") + "' -Destination '" +
                       str(path).replace("'", "''") + "' -Force\n", encoding="utf-8-sig")
    manifest.update(backup=str(backup), restore_script=str(restore))
    (bdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")


def clean_rollout(path, backup_root, thread_id, *, recycle=False, include_audio=False, audio_only=False, tool_only=False):
    p = checked(path)
    if not p.name.endswith((".jsonl", ".jsonl.zst")):
        raise ValueError("Only rollout JSONL and JSONL.ZST files are supported")
    if not p.name.startswith("rollout-"):
        raise ValueError("Expected a rollout-*.jsonl or rollout-*.jsonl.zst file")
    _idle(p, thread_id)
    identity = _identity(p)
    if recycle:
        from recycle_win import recycle as send_to_bin
    zst = p.name.endswith(".zst")
    temp = p.with_name("." + uuid.uuid4().hex + (".jsonl.zst" if zst else ".jsonl"))
    preserve = False
    created = False
    try:
        with temp.open("xb") as dst:
            created = True
            if zst:
                with tempfile.TemporaryFile(dir=p.parent) as raw:
                    info = _process(p, raw, include_audio=include_audio, audio_only=audio_only, tool_only=tool_only)
                    for level in (3, 9):
                        raw.seek(0)
                        dst.seek(0)
                        dst.truncate()
                        zstd_module().ZstdCompressor(level=level).copy_stream(
                            raw, dst, size=info["clean_uncompressed_bytes"])
                        if dst.tell() < identity[2] or not info["media_related_lines"]:
                            break
            else:
                info = _process(p, dst, include_audio=include_audio, audio_only=audio_only, tool_only=tool_only)
            dst.flush()
            os.fsync(dst.fileno())
        if not info["line_count"]:
            raise ValueError("Empty rollout")
        mark = validate_no_image_markers(temp, info)
        manifest = {"thread_id": thread_id, "target": str(p), "backup": None, "restore_script": None,
                    "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                    "old_size": identity[2], "new_size": temp.stat().st_size, "saved_bytes": identity[2] - temp.stat().st_size,
                    "stats": info["stats"], "final_markers": mark, "changed": False}
        if not info["media_related_lines"] or manifest["saved_bytes"] <= 0:
            manifest.update(new_size=identity[2], saved_bytes=0, final_markers=info["marker_counts"],
                            skipped="no embedded media" if not info["media_related_lines"] else "would not shrink")
            return manifest
        with _deny_writes(p):
            if _identity(p) != identity:
                raise RuntimeError("Rollout changed during cleanup")
            _idle(p, thread_id)
            os.utime(temp, ns=(p.stat().st_atime_ns, identity[3]))
            if recycle:
                try:
                    manifest["recycle"] = send_to_bin(p)
                finally:
                    if not os.path.lexists(p):
                        preserve = True
                        temp.rename(p)
                if temp.exists():
                    raise RuntimeError("Recycle operation left the original in place")
            else:
                _backup(p, backup_root, manifest)
                _idle(p, thread_id)
                if _identity(p) != identity:
                    raise RuntimeError("Rollout changed while backing up")
        if not recycle:
            # MoveFileEx cannot overwrite a file with even our checked handle open.
            _idle(p, thread_id)
            if _identity(p) != identity:
                raise RuntimeError("Rollout changed before replacement")
            temp.replace(p)
        validate_no_image_markers(p, info)
        manifest["changed"] = True
        if manifest["backup"]:
            (Path(manifest["backup"]).parent / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")
        return manifest
    finally:
        # Only the unique working file is disposable. Never remove a user's original.
        if created and not preserve and temp.exists() and p.exists():
            temp.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--thread", help="Thread UUID or codex://threads/<uuid>")
    mode.add_argument("--path", help="Explicit rollout path")
    parser.add_argument("--state-db", help="Path to state_5.sqlite for thread lookup")
    parser.add_argument("--backup-root", default=str(Path.home() / "Documents" / "Codex" / "codex-backups"))
    parser.add_argument("--apply", action="store_true", help="Clean and preserve the original. Default: report only.")
    parser.add_argument("--recycle", action="store_true", help="With --apply, send the old rollout to the Windows Recycle Bin instead of making a backup")
    media = parser.add_mutually_exclusive_group()
    media.add_argument("--include-tool-audio", action="store_true", help="Also remove typed tool audio previews; off by default")
    parser.add_argument("--tool-only", action="store_true", help="Limit cleanup to embedded previews in typed tool outputs")
    media.add_argument("--audio-only", action="store_true", help="Remove only tool audio previews; retain images and video")
    args = parser.parse_args()
    if args.recycle and not args.apply:
        parser.error("--recycle requires --apply")
    try:
        tid, p = resolve_rollout(args.thread, args.path, args.state_db)
        result = {"mode": "apply" if args.apply else "report", "thread_id": tid}
        if args.apply:
            result["result"] = clean_rollout(p, Path(args.backup_root), tid, recycle=args.recycle, include_audio=args.include_tool_audio, audio_only=args.audio_only, tool_only=args.tool_only)
        else:
            result["report"] = report_rollout(p, include_audio=args.include_tool_audio, audio_only=args.audio_only, tool_only=args.tool_only)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as err:
        print(json.dumps({"error": str(err)}, ensure_ascii=False), file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
