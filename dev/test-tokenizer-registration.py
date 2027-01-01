#!/usr/bin/env python3
"""Tokenizer registration: --out contract, existing configs, retry and concurrency."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest

spec = importlib.util.spec_from_file_location('downloader', Path(__file__).resolve().parents[1] / 'scripts/downloader.py')
dl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dl)


class TokenizerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        dl.WORK_DIR = str(self.root / 'work')
        dl.PACKS_DIR = str(self.root / 'packs')
        Path(dl.WORK_DIR).mkdir()
        self.model = self.root / 'Inkling-2-Mini-IQ4_NL.gguf'
        self.model.write_bytes(b'GGUF')
        self.slug = dl._slug_of(str(self.model))
        self.cfg = Path(dl.WORK_DIR) / f'strata-{self.slug}.json'
        self.tool = self.root / 'tool.py'
        dl.TOKENIZER_TOOL = str(self.tool)
        dl._TOK_TRIED.clear()
        dl._TOK_RUNNING.clear()
        (Path(dl.WORK_DIR) / 'strata-template.json').write_text(json.dumps({
            'args': ['--model', 'old.gguf', '--expert-profile', '/data/old-profile.txt'],
            'tokenizer': '/old/tokenizer', 'custom': 42}))

    def wait(self):
        for _ in range(200):
            with dl.CONFIG_LOCK:
                if not dl._TOK_RUNNING:
                    return
            time.sleep(.01)
        self.fail('tokenizer thread did not finish')

    def fake_tool(self):
        self.tool.write_text('''import argparse, pathlib, time
p=argparse.ArgumentParser(); p.add_argument('--gguf'); p.add_argument('--out'); a=p.parse_args()
time.sleep(.05)
d=pathlib.Path(a.out)/'tokenizer'; d.mkdir(); (d/'merges.json').write_text('[]'); (d/'vocab.json').write_text('{}')
''')

    def test_new_config_and_no_duplicate_jobs(self):
        self.fake_tool()
        dl._ensure_model_config(str(self.model))
        dl._ensure_model_config(str(self.model))
        self.wait()
        cfg = json.loads(self.cfg.read_text())
        out = Path(cfg['tokenizer'])
        self.assertTrue((out / 'vocab.json').is_file())
        self.assertTrue((out / 'merges.json').is_file())
        self.assertFalse((out / 'tokenizer' / 'vocab.json').exists())
        self.assertEqual(cfg['args'][1], str(self.model))
        self.assertEqual(cfg['args'][3], str(Path(dl.PACKS_DIR) / self.slug / 'expert-profile.txt'))

    def test_inkling_codingagent_independent_config_and_existing_preserved(self):
        self.fake_tool()
        model = self.root / dl.PRESETS['inkling-codingagent-q4']['file']
        model.write_bytes(b'GGUF')
        cfg_path = Path(dl.WORK_DIR) / f"strata-{dl._slug_of(str(model))}.json"
        dl._ensure_model_config(str(model))
        self.wait()
        cfg = json.loads(cfg_path.read_text())
        self.assertEqual(cfg['exe'], '/usr/local/bin/strata-poly')
        self.assertEqual(cfg['args'][1], str(model))
        self.assertEqual(cfg['args'][cfg['args'].index('--max-context') + 1], '8192')
        self.assertEqual(cfg['args'][cfg['args'].index('--kv') + 1], 'q8_0')
        self.assertIn('--no-draft', cfg['args'])
        self.assertNotIn('custom', cfg)
        self.assertTrue((Path(cfg['tokenizer']) / 'vocab.json').is_file())
        cfg['args'][cfg['args'].index('--max-context') + 1] = '16384'
        cfg_path.write_text(json.dumps(cfg))
        dl._ensure_model_config(str(model))
        self.wait()
        self.assertEqual(json.loads(cfg_path.read_text())['args'], cfg['args'])

    def test_nemotron_registers_experimental_scoped_config(self):
        self.fake_tool()
        model = self.root / dl.PRESETS['nemotron']['file']
        model.write_bytes(b'GGUF')
        cfg_path = Path(dl.WORK_DIR) / f"strata-{dl._slug_of(str(model))}.json"
        dl._ensure_model_config(str(model))
        self.wait()
        cfg = json.loads(cfg_path.read_text())
        self.assertEqual(cfg['env']['RESTRATA_EXPERIMENTAL_NEMOTRON'], '1')
        self.assertEqual(cfg['args'][cfg['args'].index('--max-context') + 1], '8192')
        self.assertEqual(cfg['args'][cfg['args'].index('--kv') + 1], 'fp16')
        self.assertEqual(cfg['args'][cfg['args'].index('--prompt-batch') + 1], '1')
        self.assertIn('--no-graphs', cfg['args'])
        self.assertIn('--no-draft', cfg['args'])
        self.assertNotIn('custom', cfg)
        self.assertTrue((Path(cfg['tokenizer']) / 'vocab.json').is_file())

    def test_nemotron_cache_report_filters_non_counter_log_lines(self):
        log = self.root / 'engine.log'
        old = dl.NEMOTRON_CACHE_LOG
        self.addCleanup(setattr, dl, 'NEMOTRON_CACHE_LOG', old)
        dl.NEMOTRON_CACHE_LOG = str(log)
        self.assertFalse(dl.Handler._nemotron_cache_snapshot()['available'])
        log.write_text('[nemotron] cache_stats tokens=16 hits=2 misses=3 shared_hits=4 shared_misses=5 uploaded_bytes=6\n'
                       '[nemotron] cache_stats tokens=17 hits=2 misses=3 shared_hits=4 shared_misses=5 uploaded_bytes=6 private prompt\n')
        snap = dl.Handler._nemotron_cache_snapshot()
        self.assertTrue(snap['available'])
        self.assertEqual(snap['cumulative']['tokens'], 16)
        self.assertEqual(snap['cumulative']['uploaded_bytes'], 6)
        self.assertNotIn('private', str(snap))

    def test_nemotron_default_512_migrates_but_custom_settings_do_not(self):
        self.fake_tool()
        model = self.root / dl.PRESETS['nemotron']['file']
        model.write_bytes(b'GGUF')
        path = Path(dl.WORK_DIR) / f"strata-{dl._slug_of(str(model))}.json"
        dl._ensure_model_config(str(model)); self.wait()
        cfg = json.loads(path.read_text())
        cfg['args'][3] = '512'
        path.write_text(json.dumps(cfg))
        dl._ensure_model_config(str(model)); self.wait()
        self.assertEqual(json.loads(path.read_text())['args'][3], '8192')
        cfg['args'] += ['--custom-flag']
        path.write_text(json.dumps(cfg))
        dl._ensure_model_config(str(model)); self.wait()
        self.assertEqual(json.loads(path.read_text()), cfg)

    def test_medgemma_already_present_is_discovered_without_touching_other_config(self):
        dl.MODELS_DIR = str(self.root)
        self.addCleanup(setattr, dl, 'MODELS_DIR', '/models')
        model = Path(dl.MODELS_DIR) / dl.PRESETS['medgemma2']['file']
        model.write_bytes(b'GGUF')
        template = Path(dl.WORK_DIR) / 'strata-template.json'
        before = template.read_bytes()
        dl._ensure_present_configs()
        self.wait()
        config = Path(dl.WORK_DIR) / f"strata-{dl._slug_of(str(model))}.json"
        self.assertEqual(json.loads(config.read_text())['args'][1], str(model))
        self.assertEqual(before, template.read_bytes())

    def test_granite_registration_has_scoped_safe_config(self):
        self.fake_tool()
        granite = self.root / dl.PRESETS['granite4']['file']
        granite.write_bytes(b'GGUF')
        path = Path(dl.WORK_DIR) / f"strata-{dl._slug_of(str(granite))}.json"
        dl._ensure_model_config(str(granite))
        self.wait()
        cfg = json.loads(path.read_text())
        self.assertEqual(cfg['env']['RESTRATA_EXPERIMENTAL_GRANITE'], '1')
        self.assertEqual(cfg['env']['STRATA_ROUTE_TAIL_SKIP'], '0')
        self.assertEqual(cfg['args'][cfg['args'].index('--kv') + 1], 'fp16')
        self.assertEqual(cfg['args'][cfg['args'].index('--window') + 1], '1')
        self.assertEqual(cfg['args'][cfg['args'].index('--max-context') + 1], '8192')
        self.assertIn('--no-draft', cfg['args'])
        self.assertNotIn('custom', cfg)
        self.assertTrue((Path(cfg['tokenizer']) / 'vocab.json').is_file())
        cfg['custom'] = 'keep'
        path.write_text(json.dumps(cfg))
        dl._ensure_model_config(str(granite))
        self.assertEqual(json.loads(path.read_text())['custom'], 'keep')

    def test_flint_and_gemma_receive_separate_safe_configs(self):
        for preset, kv in [('flint', 'q8_0'), ('gemma4', 'fp16'), ('medgemma2', 'fp16'), ('pplx', 'fp16')]:
            model = self.root / dl.PRESETS[preset]['file']
            model.write_bytes(b'GGUF')
            dl._ensure_model_config(str(model))
            self.wait()
            cfg = json.loads((Path(dl.WORK_DIR) / f"strata-{dl._slug_of(str(model))}.json").read_text())
            args = cfg['args']
            self.assertEqual(args[args.index('--max-context') + 1], '131072' if preset == 'gemma4' else '8192')
            self.assertEqual(args[args.index('--kv') + 1], kv)
            self.assertEqual(args[args.index('--conversation-cache-mib') + 1], '0')
            self.assertEqual(cfg['env']['STRATA_ROUTE_TAIL_SKIP'], '0')
            self.assertNotIn('custom', cfg)

    def test_leanqwen_config_does_not_inherit_other_model(self):
        lean = self.root / dl.PRESETS['leanqwen']['file']
        lean.write_bytes(b'GGUF')
        dl._ensure_model_config(str(lean))
        self.wait()
        cfg = json.loads((Path(dl.WORK_DIR) / f"strata-{dl._slug_of(str(lean))}.json").read_text())
        args = cfg['args']
        self.assertEqual(args[args.index('--max-context') + 1], '8192')
        self.assertEqual(args[args.index('--conversation-cache-mib') + 1], '0')
        self.assertEqual(cfg['env']['STRATA_ROUTE_TAIL_SKIP'], '0')
        self.assertNotIn('--lock-experts', args)
        self.assertNotIn('custom', cfg)
        cfg['custom'] = 'keep'
        path = Path(dl.WORK_DIR) / f"strata-{dl._slug_of(str(lean))}.json"
        path.write_text(json.dumps(cfg))
        dl._ensure_model_config(str(lean))
        self.assertEqual(json.loads(path.read_text())['custom'], 'keep')

    def test_existing_config_missing_tokenizer_retries_without_overwriting(self):
        target = self.root / 'custom-tok'
        cfg = {'tokenizer': str(target), 'custom': 123, 'args': ['--model', str(self.model)]}
        self.cfg.write_text(json.dumps(cfg))
        dl._ensure_model_config(str(self.model))
        self.wait()
        self.assertFalse((target / 'vocab.json').exists())
        self.fake_tool()
        dl._ensure_model_config(str(self.model))  # throttled
        self.assertFalse((target / 'vocab.json').exists())
        dl._TOK_TRIED[str(target)] -= 61
        dl._ensure_model_config(str(self.model))
        self.wait()
        self.assertTrue((target / 'vocab.json').is_file())
        self.assertEqual(json.loads(self.cfg.read_text()), cfg)


if __name__ == '__main__':
    unittest.main()
