"""Windows cache inventory and reversible cleanup, adapted from codex-clean 1.8.0."""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import time
from contextlib import closing

from clean_registry import AGENTS, VERSION, agent_home, resolve_item_path, resolve_targets, filter_items
from recycle_win import recycle

SKILL_VERSION = (Path(__file__).resolve().parents[1] / "VERSION").read_text(encoding="utf-8").strip()

DENY = re.compile(r"download|下载|下載|\$recycle\.bin", re.I)
STAGING = re.compile(r"git-[a-zA-Z0-9]{6}\Z")
RESERVED = {"skills", "plugins", "sessions", "archived_sessions", "projects", "auth.json",
            "config.toml", "skill.md", "credentials", "backups", "generated_images",
            "attachments", "arg0", "arg0-windows", "runtimes", ".git", "node_modules"}
DB_NAMES = dict((name, rel) for name, rel, _ in AGENTS["codex"]["dbs"])


def allowed(p):
    if not p.is_absolute() or p.parent == p or ".." in p.parts or p.drive.startswith("\\\\"):
        return False
    for part in (*reversed(p.parents), p):
        if part == part.parent:
            continue
        if DENY.search(part.name) or ":" in part.name or part.name.rstrip(". ") != part.name:
            return False
        try:
            s = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 1024:
            return False
    return True


def entries(root):
    """Yield ordinary files plus non-traversable entries as None. Never descend through a junction."""
    stack = [root]
    while stack:
        p = stack.pop()
        try:
            s = p.lstat()
            if DENY.search(p.name) or stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 1024:
                yield p, None
            elif stat.S_ISDIR(s.st_mode):
                with os.scandir(p) as it:
                    stack.extend(Path(e.path) for e in it)
            else:
                yield p, s if stat.S_ISREG(s.st_mode) else None
        except OSError:
            yield p, None


def desktop_locations():
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
    yield "desktop-logs", local / "Codex/Logs"
    package = local / "Packages/OpenAI.Codex_2p2nqsd0c76g0/LocalCache"
    for suffix, base in (("classic", roaming), ("store", package / "Roaming")):
        web = base / "Codex/web/Codex"
        for tag, part in (("http", "Default/Cache/Cache_Data"), ("gpu", "Default/GPUCache"),
                          ("code", "Default/Code Cache"), ("shader", "ShaderCache"),
                          ("grshader", "GrShaderCache"), ("dawn", "Default/DawnGraphiteCache"),
                          ("webgpu", "Default/DawnWebGPUCache")):
            yield f"{suffix}-{tag}", web / part
    for name, rel in (("npm-http","npm-cache/_cacache"), ("npm-prebuilds","npm-cache/_prebuilds"),
                      ("electron-cache","electron/Cache")):
        yield name, package / "Local" / rel


def inventory(target, age, *, desktop=True):
    now = time.time()
    cutoff = now - age * 86400
    root = agent_home(target)
    if not allowed(root):
        raise ValueError(f"Excluded agent home: {root}")
    spec = AGENTS[target]
    loc = [(key, resolve_item_path(target, root, rel)) for key, rel, _ in spec["deletable"]]
    # Never infer real desktop cache targets from a test or custom CODEX_HOME.
    if desktop and target == "codex" and root == Path.home() / ".codex":
        loc.extend(desktop_locations())
    out = []
    for name, p in loc:
        whole = name.startswith(("classic-", "store-", "npm-")) or name == "electron-cache"
        read_only = not whole and name not in ("tmp","tmp2","desktop-logs","claude-debug",
                                               "pi-logs","pi-debug-log","opencode-log")
        item = dict(agent=target, name=name, path=str(p), total_bytes=0, files=0,
                    excluded=0, eligible_bytes=0, eligible_items=0,
                    action="report_only" if read_only else "no_candidates", _plans=[])
        out.append(item)
        if not allowed(p):
            item["excluded"] += 1
            continue
        if not p.exists():
            item["missing"] = True
            continue
        if not p.is_dir() and name != "pi-debug-log":
            item["excluded"] += 1
            continue
        group = {}
        for f, s in entries(p):
            if s is None:
                item["excluded"] += 1
                continue
            item["total_bytes"] += s.st_size
            item["files"] += 1
            rel = f.relative_to(p)
            if any(x.lower() in RESERVED for x in rel.parts) or f.name.lower().endswith(
                    (".lock", ".sqlite", ".sqlite-wal", ".sqlite-shm", ".db", ".exe", ".dll", ".ps1")):
                item["excluded"] += 1
                continue
            candidate = None
            if name == "desktop-logs" and re.fullmatch(
                    r"\d{4}/\d{2}/\d{2}/codex-desktop-[a-zA-Z0-9-]+\.log", rel.as_posix()):
                candidate = f
            elif name in ("tmp", "tmp2"):
                if len(rel.parts) == 1 and f.suffix.lower() in (".tmp", ".partial"):
                    candidate = f
                elif (name == "tmp" and len(rel.parts) == 2 and STAGING.fullmatch(rel.parts[0])
                      and rel.name == "HEAD" and s.st_size < 128):
                    sub = f.parent
                    if all(x.name in ("HEAD", "refs", "objects") and allowed(x) and
                           (x.name == "HEAD" or (x.is_dir() and not any(x.iterdir()))) for x in sub.iterdir()):
                        candidate = sub
            elif name in ("claude-debug", "pi-logs", "pi-debug-log", "opencode-log") and f.suffix.lower() == ".log":
                candidate = f
            if whole:
                candidate = p
            if candidate is not None:
                rec = group.setdefault(candidate, [0, 0, 0])
                rec[0] += 1
                rec[1] += s.st_size
                rec[2] = max(rec[2], s.st_mtime_ns)
        for candidate, (count, size, stamp) in group.items():
            if item["excluded"] and whole:
                continue
            st = candidate.lstat()
            if stamp >= cutoff * 1e9 or st.st_mtime >= cutoff:
                continue
            item["_plans"].append((str(candidate), count, size, stamp, st.st_mtime_ns, st.st_ino))
            item["eligible_bytes"] += size
            item["eligible_items"] += 1
        if item["_plans"]:
            item["action"] = "recycle"
    for name, rel, _ in spec["dbs"]:
        p = root / rel
        members = [p, Path(str(p) + "-wal"), Path(str(p) + "-shm")]
        if not all(allowed(f) for f in members):
            out.append(dict(agent=target, name=name, action="excluded", path=str(p), excluded=1, _plans=[]))
            continue
        sizes = [f.stat().st_size if f.is_file() else 0 for f in members]
        out.append(dict(agent=target, name=name, path=str(p), total_bytes=sum(sizes),
                        db_main=sizes[0], db_wal=sizes[1], db_shm=sizes[2], eligible_bytes=0,
                        action="offline-vacuum" if target == "codex" and sizes[0] else "report_only", _plans=[]))
    return out


def active(target):
    if os.name != "nt":
        raise RuntimeError("Apply is only available on this Windows installation")
    cmd = str(Path(os.environ["SystemRoot"]) / "System32/tasklist.exe")
    rows = subprocess.run([cmd, "/FO", "CSV", "/NH"], check=True, capture_output=True, timeout=20)
    procs = {Path(r[0]).stem.lower() for r in csv.reader(rows.stdout.decode("mbcs", "replace").splitlines()) if len(r) >= 2}
    if not procs:
        raise RuntimeError("Process check unavailable")
    return sorted(procs.intersection(AGENTS[target]["procs"]))


def vacuum(name):
    """Explicit offline DB upkeep. No log rebuild and no deletion of WAL files."""
    root = agent_home("codex")
    if name not in DB_NAMES or not allowed(root) or root != Path.home() / ".codex" or active("codex"):
        raise RuntimeError("Only a named, closed, local Codex database can be maintained")
    p = root / DB_NAMES[name]
    members = [p, Path(str(p) + "-wal"), Path(str(p) + "-shm"), Path(str(p) + "-journal")]
    if not all(allowed(f) and (not f.exists() or (f.is_file() and f.stat().st_nlink == 1)) for f in members):
        raise ValueError("Unsafe database path")
    if not p.is_file() or shutil.disk_usage(root).free < 2 * p.stat().st_size + 268435456:
        raise RuntimeError("Missing database or insufficient working space")
    before = sum(f.stat().st_size for f in members if f.exists())
    with closing(sqlite3.connect(p.as_uri()+"?mode=rw", uri=True, timeout=1, isolation_level=None)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA locking_mode=EXCLUSIVE")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Database check failed")
        if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
            raise RuntimeError("Busy database")
        db.execute("VACUUM")
        if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] or db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Post-maintenance check failed")
    return {"name": name, "before": before, "after": sum(f.stat().st_size for f in members if f.exists())}


def apply_plan(row, plan):
    path, count, size, stamp, mtime, ino = plan
    p = Path(path)
    if not allowed(p) or not p.is_relative_to(Path(row["path"])):
        raise ValueError("Unsafe cache target")
    s = p.lstat()
    if (s.st_mtime_ns, s.st_ino) != (mtime, ino):
        raise RuntimeError("Changed cache target")
    actual = [st for _, st in entries(p)]
    if not actual or None in actual or (len(actual), sum(x.st_size for x in actual),
            max(x.st_mtime_ns for x in actual)) != (count, size, stamp):
        raise RuntimeError("Cache changed, rescan required")
    if row["name"] != "desktop-logs" and active(row["agent"]):
        raise RuntimeError("Application is running; keeping its runtime files")
    if p.is_file():
        from imageclean import _deny_writes
        with _deny_writes(p):
            return recycle(p)
    return recycle(p)


def main():
    parser = argparse.ArgumentParser(description="Read-only inventory unless --clean and --only are both specified.",allow_abbrev=False)
    parser.add_argument("--version", action="version", version=f"codex-cleaner-skill {SKILL_VERSION} (codex-clean registry {VERSION})")
    parser.add_argument("--target", choices=(*AGENTS, "all"), default="codex")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--scan", action="store_true")
    mode.add_argument("--clean", action="store_true")
    mode.add_argument("--list-targets", action="store_true")
    parser.add_argument("--age", type=int, default=7, help="Minimum age of cache files in days")
    parser.add_argument("--only", default="")
    parser.add_argument("--exclude", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--vacuum", action="store_true", help="Only with --clean --only <one Codex DB>")
    parser.add_argument("--json", action="store_true", help="Output is always JSON")
    parser.add_argument("--check", type=int, help="Exit 3 if eligible caches reach this many MiB")
    args = parser.parse_args()
    do = args.clean and not args.dry_run
    only = {x.strip() for x in args.only.split(",") if x.strip()}
    if args.age < 0 or (do and (not only or args.target=="all" or args.age<1 or args.target in only)):
        parser.error("Apply requires one target, --only item names and age >= 1 day")
    if args.vacuum and (args.target!="codex" or not args.clean or len(only)!=1 or not only.issubset(DB_NAMES)):
        parser.error("Use --target codex --clean --vacuum --only <one database name>")
    if args.check is not None and (do or args.check < 1):
        parser.error("--check requires a positive number and a scan")
    if args.list_targets:
        print(json.dumps({k:str(agent_home(k)) for k in AGENTS}, ensure_ascii=False))
        return 0
    targets=resolve_targets(args.target)
    rows=filter_items([it for t in targets for it in inventory(t,args.age)],args.exclude,args.only)
    if only and (not rows or only - {v for r in rows for v in (r["name"],r["agent"]+":"+r["name"],r["agent"])}):
        parser.error("Unknown or excluded item. Use a name from --scan.")
    running = {t:active(t) for t in targets} if os.name=="nt" else {}
    for row in rows:
        if running.get(row["agent"]) and row["name"] != "desktop-logs" and row["action"] in ("recycle","offline-vacuum"):
            row["blocked_by_running_app"] = True
    report = {"mode":"apply" if do else "scan","age_days":args.age,"running":running,
              "eligible_bytes":sum(r.get("eligible_bytes",0) for r in rows),
              "available_now_bytes":sum(r.get("eligible_bytes",0) for r in rows if not r.get("blocked_by_running_app")),
              "items":[], "recycled_bytes":0, "verified_items":0,"failures":[]}
    if do and not args.vacuum and any(r["action"] in ("offline-vacuum","excluded","report_only") or r["name"] in DB_NAMES for r in rows):
        parser.error("Protected item or database without --vacuum; nothing was executed")
    for row in rows:
        plans = row.pop("_plans")
        report["items"].append(row)
        if not do:
            continue
        try:
            if args.vacuum:
                report["database"]=vacuum(row["name"])
            else:
                for plan in plans:
                    result=apply_plan(row, plan)
                    report["recycled_bytes"]+=result["bytes"]
                    report["verified_items"]+=1
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, sqlite3.Error) as exc:
            report["failures"].append({"item":row["name"],"error":str(exc)})
            break
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if report["failures"]:return 4
    return 3 if args.check and report["available_now_bytes"]>=args.check*1048576 else 0


if __name__=="__main__":
    raise SystemExit(main())
