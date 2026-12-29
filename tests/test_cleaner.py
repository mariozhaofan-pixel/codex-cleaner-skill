"""Synthetic session tests. Run with python -B -m unittest discover -s tests."""
import base64
import io
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import imageclean
import codex_clean
import time
import rollout_batch


class CleanerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / ".codex"
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home), CODEX_THREAD_ID=""))
        self.thread = str(uuid4())
        self.path = self.home / "sessions" / f"rollout-{self.thread}.jsonl"
        self.path.parent.mkdir(parents=True)
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + bytes(range(64))).decode()
        audio = {"type": "input_audio", "audio_url": "data:audio/wav;base64," + "A" * 128}
        image = {"type": "input_image", "image_url": "data:image/png;base64," + png}
        text = {"type": "input_text", "text": "Keep this caption."}
        self.tool = {"type": "function_call_output", "output": [image, audio, text]}
        self.user = {"type": "message", "role": "user", "content": [text.copy(), audio.copy(), image.copy()]}
        self.raw = b"".join((json.dumps(row) + "\n").encode() for row in (self.tool, self.user))
        self.path.write_bytes(self.raw)

    def test_batch_defaults_to_read_only(self):
        report = rollout_batch.run(self.home)
        self.assertEqual(report["mode"], "report")
        self.assertEqual(report["changed"], 0)
        self.assertEqual(report["tool_audio_items"], 1)
        self.assertEqual(report["audio_related_lines"], 0)
        self.assertEqual(self.path.read_bytes(), self.raw)

    def test_audio_only_preserves_user_input_and_mixed_tool_content(self):
        sink = io.BytesIO()
        report = imageclean._process(self.path, sink, audio_only=True)
        tool, user = map(json.loads, sink.getvalue().splitlines())
        self.assertEqual(user, self.user)
        self.assertEqual(tool["output"][::2], self.tool["output"][::2])
        self.assertEqual(tool["output"][1]["type"], "input_text")
        self.assertNotIn(b"data:audio", json.dumps(tool).encode())
        self.assertEqual(report["audio_related_lines"], 1)
        self.assertEqual(report["image_related_lines"], 0)

    def test_tool_only_preserves_source_generated_and_inline_content(self):
        url = self.tool["output"][0]["image_url"]
        extra = [
            {"type": "image_generation_end", "result": url},
            {"type": "user_message", "images": [url]},
            {"type": "function_call_output", "output": "caption " + url},
            {"type": "custom_tool_call_output", "output": [
                {"type": "input_image", "image_url": url, "caption": "keep"}]},
        ]
        self.path.write_bytes(self.raw + b"".join((json.dumps(x) + "\n").encode() for x in extra))
        sink = io.BytesIO()
        info = imageclean._process(self.path, sink, tool_only=True, include_audio=True)
        tool, *rest = map(json.loads, sink.getvalue().splitlines())
        self.assertEqual(rest, [self.user, *extra])
        self.assertEqual(info["audio_related_lines"], 1)
        self.assertEqual(info["image_related_lines"], 1)
        self.assertEqual(info["media_related_lines"], 1)
        self.assertEqual(tool["output"][2], self.tool["output"][2])
        self.assertNotIn("data:", json.dumps(tool))
        self.path.write_bytes(sink.getvalue())
        imageclean.validate_no_image_markers(self.path, info)
        self.assertEqual(rollout_batch.run(self.home, tool_only=True)["media_candidates"], 0)

    def test_expired_cache_selection_is_scoped(self):
        root = self.home / ".tmp"
        for folder in (root, root / "Downloads", self.home / "plugins/cache"):
            folder.mkdir(parents=True, exist_ok=True)
            f = folder / "old.tmp"
            f.write_bytes(b"old")
            cutoff = time.time() - 10 * 86400
            os.utime(f, (cutoff, cutoff))
        (root / "new.tmp").write_bytes(b"new")
        report = codex_clean.inventory("codex", 7, desktop=False)
        self.assertEqual(sum(row.get("eligible_bytes", 0) for row in report), 3)
        self.assertTrue((root / "old.tmp").is_file())
        self.assertTrue((root / "Downloads/old.tmp").is_file())

    @unittest.skipUnless(os.name == "nt", "Windows file sharing required")
    def test_recycle_refusal_keeps_original(self):
        with patch("recycle_win.recycle", side_effect=OSError("declined")):
            with self.assertRaises(OSError):
                imageclean.clean_rollout(self.path, None, self.thread, recycle=True,
                                         include_audio=True, tool_only=True)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    @unittest.skipUnless(os.name == "nt", "Windows file sharing required")
    def test_compressed_tool_cleanup_keeps_backup_and_validates(self):
        self.tool["output"][1]["audio_url"] = (
            "data:audio/wav;base64," + base64.b64encode(os.urandom(8192)).decode())
        original = (json.dumps(self.tool) + "\n" + json.dumps(self.user) + "\n").encode()
        p = self.path.with_suffix(".jsonl.zst")
        packed = imageclean.zstd_module().ZstdCompressor().compress(original)
        p.write_bytes(packed)
        result = imageclean.clean_rollout(p, self.home / "backups", self.thread,
                                          include_audio=True, tool_only=True)
        self.assertTrue(result["changed"])
        self.assertEqual(Path(result["backup"]).read_bytes(), packed)
        tool, user = map(json.loads, imageclean.records(p))
        self.assertEqual(user, self.user)
        self.assertEqual(tool["output"][-1], self.tool["output"][-1])
        self.assertNotIn("data:", json.dumps(tool))

    def test_archived_zstd_and_truncation(self):
        path = self.home / "archived_sessions" / (self.path.name + ".zst")
        path.parent.mkdir()
        encoded = imageclean.zstd_module().ZstdCompressor().compress(self.raw)
        path.write_bytes(encoded)
        self.assertEqual(rollout_batch.run(self.home, audio_only=True)["media_candidates"], 2)
        self.assertEqual(b"".join(imageclean.records(path)), self.raw)
        self.assertEqual(path.read_bytes(), encoded)
        path.write_bytes(encoded[:-1])
        self.assertEqual(rollout_batch.run(self.home)["read_errors"], 1)

    def test_active_thread_is_skipped(self):
        lock = self.home / "thread-writer-locks" / (self.thread + ".lock")
        lock.parent.mkdir()
        lock.touch()
        report = rollout_batch.run(self.home, include_audio=True)
        self.assertEqual(report["active"], 1)
        self.assertEqual(report["inspected"], 0)

    def test_download_folders_are_excluded(self):
        for name in ("Download", "Downloads", "下载", "下載"):
            with self.subTest(name=name):
                path = self.path.parent / name / self.path.name
                path.parent.mkdir()
                path.write_bytes(self.raw)
                with self.assertRaises(ValueError):
                    imageclean.report_rollout(path)
        report = rollout_batch.run(self.home)
        self.assertEqual(report["excluded"], 4)
        self.assertEqual(report["inspected"], 1)

    def test_incomplete_json_is_never_silently_dropped(self):
        damaged = self.raw + b'{"type":'
        self.path.write_bytes(damaged)
        self.assertEqual(rollout_batch.run(self.home)["malformed"], 1)
        with self.assertRaises(ValueError):
            imageclean._process(self.path, io.BytesIO(), audio_only=True)
        self.assertEqual(self.path.read_bytes(), damaged)


if __name__ == "__main__":
    unittest.main()
