"""Verified Windows recycling. The caller must whitelist targets and avoid active work."""
import atexit
import ctypes as ct
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import threading
import time

_worker = None
_lock = threading.Lock()
_worker_code = r"""
$ErrorActionPreference='Stop'
[Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -Path (Join-Path $PWD 'Recycle.cs')
[Console]::WriteLine([Security.Principal.WindowsIdentity]::GetCurrent().User.Value)
while ($null -ne ($line=[Console]::ReadLine())) {
 try {
  $item=ConvertFrom-Json -InputObject $line
  [RecycleBin]::Move($item.path)
  [Console]::WriteLine('OK')
 } catch { [Console]::WriteLine(('ERROR '+$_.Exception.Message) -replace '[\r\n]+',' ') }
}
"""


@atexit.register
def _close():
    if _worker and _worker.poll() is None:
        _worker.stdin.close()
        _worker.wait()


def _shell():
    global _worker
    if not _worker or _worker.poll() is not None:
        exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        _worker = subprocess.Popen(
            [str(exe), "-NoProfile", "-NoLogo", "-NonInteractive", "-STA", "-Command", _worker_code],
            cwd=Path(__file__).resolve().parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf8", creationflags=subprocess.CREATE_NO_WINDOW)
        _worker.sid = _worker.stdout.readline().strip()
    if not re.fullmatch(r"S-1-(?:\d+-)+\d+", _worker.sid):
        raise RuntimeError("Recycle helper initialization failed")
    return _worker


def _check(p, info):
    if (re.search(r"download|下载|下載|\$recycle\.bin", p.name, re.I)
            or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or p.name.rstrip(" .") != p.name or ":" in p.name):
        raise ValueError(f"Excluded path: {p}")


def _inventory(p):
    st = p.lstat()
    if stat.S_ISREG(st.st_mode):
        return 1, st.st_size
    if not stat.S_ISDIR(st.st_mode):
        raise ValueError("Not a regular file or directory")
    count = size = 0
    stack = [p]
    while stack:
        with os.scandir(stack.pop()) as rows:
            for entry in rows:
                s = entry.stat(follow_symlinks=False)
                _check(Path(entry.path), s)
                if stat.S_ISDIR(s.st_mode):
                    stack.append(entry.path)
                elif stat.S_ISREG(s.st_mode):
                    count += 1
                    size += s.st_size
                else:
                    raise ValueError(f"Special file: {entry.path}")
    return count, size


def _capacity(root, size):
    import winreg
    guid = ct.create_unicode_buffer(100)
    if not ct.windll.kernel32.GetVolumeNameForVolumeMountPointW(root, guid, len(guid)):
        raise OSError("No local recycle volume")
    key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume" + "\\" + guid.value[10:].rstrip("\\")
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
        cap = winreg.QueryValueEx(k, "MaxCapacity")[0]
        if winreg.QueryValueEx(k, "NukeOnDelete")[0] or not 0 < cap < 0xffffffff:
            raise OSError("Recycle Bin is disabled or capacity unknown")

    class Info(ct.Structure):
        _fields_ = [("cbSize", ct.c_ulong), ("bytes", ct.c_int64), ("items", ct.c_int64)]
    info = Info(ct.sizeof(Info))
    if ct.windll.shell32.SHQueryRecycleBinW(root, ct.byref(info)) or info.bytes < 0:
        raise OSError("Cannot measure Recycle Bin")
    if info.bytes + size + 64 * 1024**2 > cap * 1024**2:
        raise OSError("Insufficient Recycle Bin capacity")


def _ids(folder):
    with os.scandir(folder) as entries:
        return {e.name for e in entries if e.name.startswith("$I")}


def recycle(path: Path) -> dict:
    """Recycle one verified absolute target; raise on refusal or unverified result."""
    p = Path(path)
    if (os.name != "nt" or not p.is_absolute() or not re.fullmatch("[a-zA-Z]:", p.drive)
            or p == p.parent or ".." in p.parts):
        raise ValueError("Expected an absolute, non-root local Windows path")
    with _lock:
        for part in (*reversed(p.parents), p):
            if part != part.parent:
                _check(part, part.lstat())
        if p.resolve(strict=True) != p:
            raise ValueError("Ambiguous path")
        st = p.stat()
        count, size = _inventory(p)
        worker = _shell()
        folder = Path(p.anchor) / "$Recycle.Bin" / worker.sid
        _capacity(p.anchor, size)
        old = _ids(folder)
        if p.stat().st_mtime_ns != st.st_mtime_ns or not os.path.samestat(st, p.stat()):
            raise RuntimeError("Target changed before recycling")
        worker.stdin.write(json.dumps({"path": str(p)}) + "\n")
        worker.stdin.flush()
        reply = worker.stdout.readline().strip()
        if reply != "OK" or os.path.lexists(p):
            raise OSError(reply or "Recycle operation did not complete")
        for delay in (0, 0.1, 0.4, 1.0):
            time.sleep(delay)
            for name in _ids(folder) - old:
                meta = folder / name
                raw = meta.read_bytes()
                version, recorded = struct.unpack_from("<QQ", raw)
                if version not in (1, 2):
                    continue
                origin = raw[28 if version == 2 else 24:].decode("utf-16-le").split("\0", 1)[0]
                if Path(origin) != p:
                    continue
                data = folder / ("$R" + name[2:])
                if recorded == size and data.exists() and _inventory(data) == (count, size):
                    return {"path": str(p), "metadata": str(meta), "payload": str(data),
                            "bytes": size, "files": count, "verified": True}
        raise RuntimeError(f"Could not verify recycled contents for {p}")
