#!/usr/bin/env python3
"""Regression tests for incremental engine log ingestion."""
import importlib.util
import json
from unittest.mock import patch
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

    def test_find_engine_ignores_bootstrap_script_mentions(self):
        proc = Path(self.tmp.name) / 'proc'
        proc.mkdir()
        for pid, comm, cmd, rss in [
            ('1', 'python', b'/usr/bin/python\0-c\0launch strata-poly\0', 100),
            ('2', 'strata-poly', b'/usr/local/bin/strata-poly\0--serve\0', 2097152),
        ]:
            p = proc / pid
            p.mkdir()
            (p / 'comm').write_text(comm + '\n')
            (p / 'cmdline').write_bytes(cmd)
            (p / 'status').write_text(f'VmLck:\t1048576 kB\nVmRSS:\t{rss} kB\nVmSwap:\t524288 kB\n')
        original = m.PROC_ROOT
        self.addCleanup(setattr, m, 'PROC_ROOT', original)
        m.PROC_ROOT = str(proc)
        snap = m.engine_snapshot()
        self.assertEqual((snap['vmlck_gib'], snap['vmrss_gib'], snap['vmswap_gib']), (1.0, 2.0, 0.5))
        (proc / '2' / 'comm').write_text('python\n')
        (proc / '2' / 'cmdline').write_bytes(b'/usr/bin/python\0strata-poly\0')
        self.assertIsNone(m.engine_snapshot()['vmlck_gib'])

    def test_split_lines_snapshot_and_repeated_reads(self):
        self.append("prompt 52 tokens = 0 reused + 52 read in 180.5 ms (288.1 tok/s), 44 generated in 1250.0 ms (35.1 tok/s)\n[strata] do")
        self.assertEqual(m.log_counters(), (0, 0))
        self.append("ne: 44 tokens in 1 s (35.1 tok/s) expert cache 95.0% hit\n")
        d = m.engine_snapshot()
        self.assertEqual((d['done_count'], d['decode_tps'], d['prefill_tps'], d['expert_hit_pct']), (1, 35.1, 288.1, 95.0))
        self.assertEqual(m.log_counters(), (1, 0))

    def test_model_switch_clears_previous_model_metrics(self):
        root = Path(self.tmp.name)
        m.WORK_DIR = m.DATA_DIR = str(root)
        first, second = root / 'first.log', root / 'second.log'
        first.write_text('[strata] done: 1 tokens in 1 s (42.0 tok/s)\n')
        second.write_text('ready\n')
        for name, log in [('first', first), ('second', second)]:
            (root / f'strata-{name}.json').write_text(json.dumps({'log': str(log)}))
        class Response:
            def __init__(self, data): self.data = data
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps(self.data).encode()
        def activate(name):
            with patch.object(m.urllib.request, 'urlopen', return_value=Response(
                    {'model': name, 'loaded': True, 'max_context': 8192})):
                self.assertTrue(m.refresh_active_model())
        activate('first')
        self.assertEqual(m.engine_snapshot()['decode_tps'], 42.0)
        activate('second')
        snapshot = m.engine_snapshot()
        self.assertEqual(snapshot['model'], 'second')
        self.assertEqual(snapshot['done_count'], 0)
        self.assertIsNone(snapshot['decode_tps'])
        with patch.object(m.urllib.request, 'urlopen', side_effect=OSError('offline')):
            self.assertFalse(m.refresh_active_model())
        self.assertEqual(m.MODEL, '')
        self.assertIsNone(m.engine_snapshot()['decode_tps'])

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
