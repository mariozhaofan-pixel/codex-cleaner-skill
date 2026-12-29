"""Verify a Codex video review manifest before recycling one selected evidence subtree."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import time

from codex_clean import allowed, entries
from recycle_win import recycle

ROLES = {
    "frames": {"regular_sample","candidate_current","candidate_post2","candidate_post",
               "candidate_pre2","candidate_pre","full_frame_visual_evidence"},
    "contacts": {"contact_sheet"},
    "audio": {"asr_only_16khz_mono_auxiliary_not_listening_master",
              "full_source_audio_native_channels_and_rate","audio_16khz_mono_pcm"},
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def ledger_complete(m):
    # Only call the known installed validator, never a script named in a project.
    helper = Path.home()/".codex/skills/video-reverse-storyboard/scripts/review_progress.py"
    state = m.with_name("review_state.json")
    if not (allowed(state) and state.is_file() and not os.path.lexists(str(state)+".lock")
            and allowed(helper) and helper.is_file()
            and digest(helper) == "dceb73a44d68d990227bff7a974bbe034431b099ee84ee05c2d114c5b2ea9bdc"):
        return False
    ledger = json.loads(state.read_text(encoding="utf-8-sig"))
    if Path(ledger.get("manifest_path","")) != m or not ledger.get("events"):
        return False
    if any(not allowed(Path(row["notes"]["path"])) for row in ledger["events"]):
        return False
    report = runpy.run_path(str(helper))["audit_review"](state, verify_source=True)
    return (report.get("complete") and report.get("source_sha256_verified")
            and report.get("frame_files_verified") == "all")


def _review(manifest, group, output=None, apply=False):
    check(group in ROLES, "Unknown evidence group")
    m = Path(manifest).absolute()
    base = m.parent
    check(m.name == "analysis_manifest.json" and allowed(m) and m.is_file(), "Unsafe manifest")
    info = json.loads(m.read_text(encoding="utf-8-sig"))
    check(info["tool"] == "video-reverse-storyboard.prepare_video_evidence", "Unrecognized tool")
    argv = info["command"]["argv"]
    check(isinstance(argv,list) and len(argv) >= 4 and
          argv[1].replace("\\","/").lower().endswith("/.codex/skills/video-reverse-storyboard/scripts/prepare_video_evidence.py")
          and Path(argv[3]) == base, "Manifest is not for this Codex evidence folder")
    source = Path(info["input"]["path"])
    root = base / group
    check(allowed(root) and root.is_dir() and allowed(source) and source.is_file()
          and not source.is_relative_to(root) and Path(argv[2]) == source
          and source.stat().st_size == info["input"]["size_bytes"], "Original or evidence missing/changed")
    rows = {entry["path"].replace("\\","/"):entry for entry in info["files"]}
    total = count = indexed_frames = 0
    modern = info.get("status") == "prepared_review_pending" or bool(info.get("semantic_review",{}).get("progress_state"))
    verified = ledger_complete(m) if modern else info.get("status") == "completed"
    cutoff = time.time() - 86400
    stamp = m.stat().st_mtime
    for f, s in entries(root):
        check(s is not None and stat.S_ISREG(s.st_mode) and s.st_nlink == 1, "Excluded or linked file")
        meta = rows.get(f.relative_to(base).as_posix())
        suffixes = {".mp3",".wav",".flac"} if group=="audio" else {".jpg",".png",".webp",".jpeg"}
        check(f.suffix.lower() in suffixes and meta and meta.get("role") in ROLES[group]
              and meta.get("size_bytes")==s.st_size and s.st_size>0,
              "File not accounted for in the evidence manifest")
        if (modern and meta["role"] == "full_frame_visual_evidence" and meta.get("sha256") is None
                and re.fullmatch(r"frames/full/frame_\d{9}\.png",f.relative_to(base).as_posix())):
            check(s.st_mtime_ns <= m.stat().st_mtime_ns, "Frame changed after preparation")
            indexed_frames += 1
        else:
            check(re.fullmatch("[0-9a-fA-F]{64}",meta.get("sha256") or ""), "No evidence hash")
            if apply:
                check(digest(f) == meta["sha256"].lower(), "Evidence changed; original kept")
        total += s.st_size
        count += 1
        stamp = max(stamp, s.st_mtime)
    check(count > 0, "No evidence files")
    if indexed_frames:
        index = base/"frame_index.csv"
        check(count == indexed_frames == info["full_frame_export"]["exported_frame_count"]
              and allowed(index) and digest(index) == rows["frame_index.csv"]["sha256"],
              "Full frame index does not match")
        import csv
        with index.open(encoding="utf-8-sig",newline="") as stream:
            names = [row["file"] for row in csv.DictReader(stream)]
        check(names == [f"frames/full/frame_{n:09d}.png" for n in range(count)], "Frame sequence mismatch")
    result = dict(group=group, files=count, bytes=total, status=info.get("status"),
                  review_complete=bool(verified), indexed_frames=indexed_frames, recycled=False)
    if apply:
        check(output, "Specify the verified separate final output using --result")
        out = Path(output).absolute()
        check(allowed(out) and out.is_file() and out.stat().st_size > 0 and not out.is_relative_to(root)
              and out not in (source, m) and out.stat().st_nlink==1, "Separate final output required")
        check(stamp < cutoff and verified, "Review pending or data too recent")
        if modern:
            state=m.with_name("review_state.json")
            check(state.stat().st_mtime < cutoff and not os.path.lexists(str(state)+".lock")
                  and info.get("status") in ("prepared_review_pending","completed"),"Active or incomplete review")
        elif info["input"].get("sha256"):
            check(digest(source)==info["input"]["sha256"].lower(), "Source changed")
    return result


def review(manifest, group, output=None, apply=False):
    groups = ["frames","audio"] if group=="frames+audio" else [group]
    plans = [_review(manifest, g, output, apply) for g in groups]
    if apply:
        for plan in plans:
            root=Path(manifest).absolute().parent/plan["group"]
            check(allowed(root) and not os.path.lexists(str(root.parent/"review_state.json.lock")),
                  "Review changed or in use")
            plan["recycle"] = recycle(root)
            plan["recycled"] = True
    return plans[0] if len(plans)==1 else plans


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--manifest",required=True)
    parser.add_argument("--group",choices=[*ROLES,"frames+audio"],required=True)
    parser.add_argument("--result")
    parser.add_argument("--apply",action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(review(args.manifest,args.group,args.result,args.apply),ensure_ascii=False))
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, AttributeError) as exc:
        print(json.dumps({"error":str(exc)},ensure_ascii=False))
        raise SystemExit(4)
