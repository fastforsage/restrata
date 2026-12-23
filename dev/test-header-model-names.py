#!/usr/bin/env python3
"""Header labels are short without changing API model IDs."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
spec = importlib.util.spec_from_file_location('patch_native_web', ROOT / 'scripts/patch-native-web.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

with tempfile.TemporaryDirectory() as tmp:
    web = Path(tmp)
    app = web / 'app.js'
    app.write_text('''async function loadModels() {
  sel.innerHTML = models.map((m) =>
    `<option value="${esc(m.id)}">` +
    `${esc(m.display_name && m.display_name !== m.id ? `${m.display_name} (${m.id})` : m.id)}` +
    `</option>`).join("");
}''', encoding='utf-8')
    module.patch_app_js(web, [])
    patched = app.read_text(encoding='utf-8')
    assert '<option value="${esc(m.id)}">' in patched
    assert '${esc(restrataHeaderModelName(m))}' in patched
    module.patch_app_js(web, [])
    assert app.read_text(encoding='utf-8') == patched
    fn = patched[:patched.index('async function loadModels()')]
    checks = '''
const assert = require('assert');
for (const [m, expected] of [
  [{id:'medgemma-2-26b-a4b-it-q6_k'}, 'MedGemma 2'],
  [{id:'huihui-gemma-4-26b-a4b-it-abliterated-q4_k_m'}, 'Gemma 4'],
  [{id:'leanqwen-35b-a3b-q4_k_m'}, 'LeanQwen (Qwen4)'],
  [{id:'qwen38-27b-q4_k_m'}, 'PPLX'],
  [{id:'pplx-computer-qwen-3-8-27b'}, 'PPLX'],
  [{id:'flint-v1.1-q4_k_m'}, 'Flint 1.1'],
  [{id:'granite-4.0-h-small-q4_k_m'}, 'Granite 4'],
  [{id:'inkling-2-mini-iq4_nl'}, 'Inkling 2 Mini'],
  [{id:'ornith-1.5-35b'}, 'Ornith'],
  [{id:'other', display_name:'Custom model'}, 'Custom model'],
  [{id:'other'}, 'other']
]) assert.strictEqual(restrataHeaderModelName(m), expected);
'''
    subprocess.run(['node', '-e', fn + checks], check=True)
print('Header model labels: OK')
