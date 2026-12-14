#!/usr/bin/env python3
"""Regression tests for incremental engine log ingestion."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("metrics_writer", Path(__file__).resolve().parents[1] / "scripts/metrics-writer.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class LogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        m.LOG = str(Path(self.tmp.name) / "strata.log")
        m._LOG_ID, m._LOG_POS, m._LOG_PENDING = None, 0, b""
        m._LOG_DONE, m._LOG_EVICT = 0, 0
        m._LOG_TPS = m._LOG_HIT = m._LOG_REQ = m._LOG_GIB_PER = None

    def append(self, text):
        with open(m.LOG, "ab") as f:
            f.write(text.encode())

    def test_split_lines_snapshot_and_repeated_reads(self):
        self.append("prompt 52 tokens = 0 reused + 52 read in 180.5 ms (288.1 tok/s), 44 generated in 1250.0 ms (35.1 tok/s)\n[strata] do")
        self.assertEqual(m.log_counters(), (0, 0))
        self.append("ne: 44 tokens in 1 s (35.1 tok/s) expert cache 95.0% hit\n")
        d = m.engine_snapshot()
        self.assertEqual((d['done_count'], d['decode_tps'], d['prefill_tps'], d['expert_hit_pct']), (1, 35.1, 288.1, 95.0))
        self.assertEqual(m.log_counters(), (1, 0))

    def test_rotation_to_larger_file_and_truncation(self):
        self.append("[strata] done: 1 tokens in 1 s (42.0 tok/s)\n")
        self.assertEqual(m.engine_snapshot()['decode_tps'], 42.0)
        os.rename(m.LOG, m.LOG + '.old')
        self.append("new log " * 20 + "\n")
        d = m.engine_snapshot()
        self.assertEqual(d['done_count'], 0)
        self.assertIsNone(d['decode_tps'])
        self.append("[strata] done: 2 tokens in 1 s (33.0 tok/s)\n")
        self.assertEqual(m.engine_snapshot()['decode_tps'], 33.0)
        Path(m.LOG).write_text("short\n")
        d = m.engine_snapshot()
        self.assertEqual(d['done_count'], 0)
        self.assertIsNone(d['decode_tps'])


if __name__ == '__main__':
    unittest.main()
