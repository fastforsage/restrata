#!/usr/bin/env python3
"""Projector isolation, attachment, integrity and reuse without a real network/GPU."""
import hashlib
import importlib.util
import json
import io
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('downloader_vision', ROOT / 'scripts/downloader.py')
dl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dl)

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    dl.MODELS_DIR = str(root / 'models'); Path(dl.MODELS_DIR).mkdir()
    dl.WORK_DIR = str(root / 'work'); Path(dl.WORK_DIR).mkdir()
    dl.PACKS_DIR = str(root / 'packs')
    dl.STATE_PATH = str(root / 'state.json')
    model = Path(dl.MODELS_DIR) / dl.PRESETS['inkling']['file']
    model.write_bytes(b'fake GGUF')
    cfgpath = Path(dl.WORK_DIR) / 'strata-original.json'
    cfg = {'args': ['--model', str(model)], 'exe': '/usr/local/bin/strata-poly', 'custom': 5}
    cfgpath.write_text(json.dumps(cfg))
    proj = Path(dl._vision_path('inkling'))
    content = b'known projector'
    test_spec = {'projector': 'inkling', 'repo': 'test/repo', 'file': 'mmproj-F16.gguf',
                 'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest(), 'min_disk_gb': 0}
    dl.JOB = {'job_id': 1, 'state': 'downloading'}
    with patch.object(dl, '_ensure_model_config'), patch.object(dl.threading, 'Timer'):
        class Response(io.BytesIO):
            status = 200
            headers = {'Content-Length': str(len(content))}
        with patch.object(dl.urllib.request, 'urlopen', return_value=Response(content)):
            dl.download_job(test_spec)
        assert proj.read_bytes() == content
        assert dl.JOB['state'] == 'finished', dl.JOB
        dl.JOB = {'job_id': 4, 'state': 'downloading'}
        with patch.object(dl.urllib.request, 'urlopen', side_effect=AssertionError('must reuse')):
            dl.download_job(test_spec)
        assert dl.JOB['state'] == 'finished', dl.JOB
        found = json.loads(cfgpath.read_text())
        assert found['custom'] == 5
        assert found['vision']['mmproj'] == str(proj)
        assert found['vision']['model'] == str(model)
        assert found['vision']['gpu'] is False
        # A mismatching projector is rejected and leaves the original model config unchanged.
        cfgpath.write_text(json.dumps(cfg))
        proj.write_bytes(b'bad projector')
        dl.JOB = {'job_id': 2, 'state': 'downloading'}
        dl.download_job(test_spec)
        assert dl.JOB['state'] == 'error'
        assert json.loads(cfgpath.read_text()) == cfg
        # A custom reader is never overwritten.
        proj.write_bytes(content)
        cfg['vision'] = {'exe': '/custom/reader', 'mmproj': '/custom/file'}
        cfgpath.write_text(json.dumps(cfg))
        dl.JOB = {'job_id': 3, 'state': 'downloading'}
        dl.download_job(test_spec)
        assert dl.JOB['state'] == 'error'
        assert json.loads(cfgpath.read_text()) == cfg
    assert dl.VISION_PROJECTORS['leanqwen'] == ('unsloth/Qwen4-35B-A3B-GGUF', 'mmproj-BF16.gguf', 902822144, 'db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e')
    assert dl._vision_path('leanqwen') not in (dl._vision_path('qwen36'), dl._vision_path('tiel'))
    lean = Path(dl.MODELS_DIR) / dl.PRESETS['leanqwen']['file']
    lean.write_bytes(b'fake lean GGUF')
    lean_cfg = Path(dl.WORK_DIR) / 'strata-lean.json'
    lean_cfg.write_text(json.dumps({'args': ['--model', str(lean)]}))
    old_cfg = cfgpath.read_bytes()
    with patch.object(dl, '_ensure_model_config'):
        dl._attach_vision('leanqwen', dl._vision_path('leanqwen'))
    lean_vision = json.loads(lean_cfg.read_text())['vision']
    assert lean_vision['model'] == str(lean) and lean_vision['mmproj'] == dl._vision_path('leanqwen')
    assert lean_vision['gpu'] is False and cfgpath.read_bytes() == old_cfg
    assert dl._vision_path('inkling') != dl._vision_path('gemma4')
    assert dl._vision_path('ornith') == dl._vision_path('ornith-mini')
    assert 'granite4' not in dl.VISION_PROJECTORS and 'flint' not in dl.VISION_PROJECTORS
    assert dl.VISION_PROJECTORS['medgemma2'] == ('ggml-org/medgemma-2-26B-A4B-it-GGUF', 'mmproj-medgemma-2-26B-A4B-it-BF16.gguf', 1194828000, 'f773d51c2cfb97e63503b08d4d4854eb0391c46f393ef9bff2faa35b56ffbe8b')
    assert dl._vision_path('medgemma2') != dl._vision_path('gemma4')
    assert dl.VISION_PROJECTORS['gemma4'] == ('andyjack/Huihui-gemma-4-26B-A4B-it-abliterated-GGUF', 'mmproj-BF16.gguf', 1194828320, 'e8c4e3fff73b2ecd5435e327a2d9a915cb3ab0c27dc8f100daae5ff6b36a8563')
    assert 'qwen36' not in dl.PRESETS and 'ornith-mini' not in dl.PRESETS
    # The Huihui projector must attach only to the exact Huihui GGUF config.
    gemma = Path(dl.MODELS_DIR) / dl.PRESETS['gemma4']['file']
    gemma.write_bytes(b'fake gemma GGUF')
    gemma_cfg = Path(dl.WORK_DIR) / 'strata-gemma.json'
    gemma_cfg.write_text(json.dumps({'args': ['--model', str(gemma)]}))
    other_cfg = Path(dl.WORK_DIR) / 'strata-unrelated.json'
    other_cfg.write_text(json.dumps({'args': ['--model', str(Path(dl.MODELS_DIR) / 'other.gguf')]}))
    with patch.object(dl, '_ensure_model_config'):
        dl._attach_vision('gemma4', dl._vision_path('gemma4'))
    saved = json.loads(gemma_cfg.read_text())
    assert saved['vision']['model'] == str(gemma)
    assert saved['vision']['mmproj'] == dl._vision_path('gemma4')
    assert 'vision' not in json.loads(other_cfg.read_text())
    med = Path(dl.MODELS_DIR) / dl.PRESETS['medgemma2']['file']
    med.write_bytes(b'fake medgemma GGUF')
    med_cfg = Path(dl.WORK_DIR) / 'strata-medgemma.json'
    med_cfg.write_text(json.dumps({'args': ['--model', str(med)]}))
    before = gemma_cfg.read_bytes()
    with patch.object(dl, '_ensure_model_config'):
        dl._attach_vision('medgemma2', dl._vision_path('medgemma2'))
    assert json.loads(med_cfg.read_text())['vision']['mmproj'] == dl._vision_path('medgemma2')
    assert gemma_cfg.read_bytes() == before

print('Vision projector isolation, verification and configuration tests passed')
