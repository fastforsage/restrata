#!/usr/bin/env python3
"""Exercise the patched tokenizer, split rules, BPE and pack round trip without a model."""
import ast
import importlib.util
import pathlib
import shutil
import subprocess
import sys
import tempfile
import types

root = pathlib.Path(__file__).resolve().parent.parent
source = pathlib.Path(sys.argv[1])
with tempfile.TemporaryDirectory() as tmp:
    tmp = pathlib.Path(tmp)
    target = tmp / 'terminal/tools/strata_tokenizer.py'
    target.parent.mkdir(parents=True)
    shutil.copy(source / 'terminal/tools/strata_tokenizer.py', target)
    server = tmp / 'terminal/serve/server.py'
    server.parent.mkdir(parents=True)
    shutil.copy(source / 'terminal/serve/server.py', server)
    shutil.copy(source / 'terminal/serve/frontend.py', tmp / 'terminal/serve/frontend.py')
    shutil.copy(source / 'terminal/serve/models.py', tmp / 'terminal/serve/models.py')
    subprocess.run(['git', 'apply', '--check', str(root / 'poly-granite-tokenizer.patch')], cwd=tmp, check=True)
    subprocess.run(['git', 'apply', str(root / 'poly-granite-tokenizer.patch')], cwd=tmp, check=True)
    # Execute the stop-ID selection block extracted from the patched server with
    # a competing single-token ChatML marker, reproducing the dangerous case.
    tree = ast.parse(server.read_text())
    cls = next(x for x in tree.body if isinstance(x, ast.ClassDef) and x.name == 'Service')
    method = next(x for x in cls.body if isinstance(x, ast.FunctionDef) and x.name == '_read_tokenizer')
    start = next(i for i, x in enumerate(method.body) if isinstance(x, ast.Assign) and
                 any(isinstance(t, ast.Name) and t.id == 'template_source' for t in x.targets))
    block = ast.Module(body=method.body[start:start+3], type_ignores=[])
    code = compile(ast.fix_missing_locations(block), str(server), 'exec')
    class TokenizerStub:
        def __init__(self, pre):
            self.pre = pre
            self.special_ids = {'tokenizer.ggml.eos_token_id': 44}
        def encode(self, text, **kwargs): return [88]
    for pre, template, expected in [('dbrx', '<|start_of_role|> x <|end_of_text|>', {44}),
                                    ('dbrx', 'other template', {12, 88}),
                                    ('qwen35', '<|start_of_role|> <|end_of_text|>', {12, 88})]:
        obj = types.SimpleNamespace(template=types.SimpleNamespace(source=template))
        exec(code, {'self': obj, 'tokenizer': TokenizerStub(pre), 'im_end': [12]})
        assert obj.stop_ids == expected, (pre, obj.stop_ids)
    # Run the exact thinking decision from prepare(), then the real output parser.
    # A normal Granite answer must be content, not silently hidden as reasoning.
    prepare = next(x for x in cls.body if isinstance(x, ast.FunctionDef) and x.name == 'prepare')
    decision = next(x for x in prepare.body if isinstance(x, ast.Assign) and
                    any(isinstance(t, ast.Name) and t.id == 'thinking_on' for t in x.targets))
    decision_code = compile(ast.fix_missing_locations(ast.Module(body=[decision], type_ignores=[])), str(server), 'exec')
    sys.path.insert(0, str(source / 'terminal'))
    from serve.frontend import OutputParser
    for is_granite, kwargs, expected in [(True, {}, False), (True, {'enable_thinking': True}, False),
                                         (False, {}, True), (False, {'enable_thinking': False}, False)]:
        env = {'self': types.SimpleNamespace(granite_dbrx=is_granite), 'kwargs': kwargs}
        exec(decision_code, env)
        assert env['thinking_on'] is expected
        parser = OutputParser(thinking=env['thinking_on'])
        events = parser.feed('391') + parser.finish('stop')
        if is_granite:
            assert ''.join(e.text or '' for e in events if e.kind == 'content') == '391', events
            assert not any(e.kind == 'reasoning' for e in events), events
    # Only the currently loaded model disproves the static unknown-backend warning.
    registry_method = next(x for x in cls.body if isinstance(x, ast.FunctionDef) and x.name == 'models')
    registry_code = compile(ast.fix_missing_locations(ast.Module(body=[registry_method], type_ignores=[])), str(server), 'exec')
    for loaded, problem, expected in [(True, "no engine here runs a 'granitehybrid' model", None),
                                      (False, "no engine here runs a 'granitehybrid' model", "no engine here runs a 'granitehybrid' model"),
                                      (True, 'tokenizer missing', 'tokenizer missing')]:
        entry = {'config': '/tmp/config', 'backend': 'granitehybrid', 'problem': problem}
        env = {'registry': types.SimpleNamespace(discover=lambda _: [entry]), 'Path': pathlib.Path,
               'config_key': lambda x: x}
        exec(registry_code, env)
        obj = types.SimpleNamespace(models_root='/tmp', config_path='/tmp/config', loaded=lambda: loaded,
                                    gate=types.SimpleNamespace(switching=None))
        result = env['models'](obj)[0]
        assert result['problem'] == expected and result['current']
    spec = importlib.util.spec_from_file_location('granite_tokenizer', target)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    byte_tokens = list(module.BYTE_TO_UNICODE.values())
    special = ['<|start_of_role|>', '<|end_of_role|>', '<|end_of_text|>']
    tokens = byte_tokens + ['ab'] + special
    types_ = [1] * (len(byte_tokens) + 1) + [3, 3, 3]
    tok = module.Tokenizer(tokens, [], types_, pre='dbrx')
    assert not tok.ignore_merges
    assert tok._pieces('1234 12345') == ['123', '4', ' ', '123', '45']
    assert len(tok.encode('ab')) == 2  # DBRX does not skip merges for a whole-vocabulary hit
    assert len(module.Tokenizer(tokens, [], types_, pre='glm4').encode('ab')) == 1
    for text in ('Привет, мир!', 'e\u0301 🐈', "I'm 12345\n  x", '日本語 العربية'):
        assert tok.decode(tok.encode(text)) == text
    for s in special:
        assert len(tok.encode(s, parse_special=True)) == 1
        assert len(tok.encode(s, parse_special=False)) > 1
    md = {'general.architecture': 'granitehybrid', 'tokenizer.ggml.model': 'gpt2', 'tokenizer.ggml.pre': 'dbrx',
          'tokenizer.ggml.tokens': tokens, 'tokenizer.ggml.merges': [],
          'tokenizer.ggml.token_type': types_, 'tokenizer.ggml.eos_token_id': len(tokens) - 1,
          'tokenizer.chat_template': '<|start_of_role|>user<|end_of_role|>{{ messages[0].content }}<|end_of_text|>'}
    fake = types.ModuleType('gguf_reader')
    fake.GGUFFile = lambda path: types.SimpleNamespace(metadata=md)
    sys.modules['gguf_reader'] = fake
    try:
        cfg = module.extract('model.gguf', tmp / 'pack')
        loaded = module.Tokenizer.from_dir(tmp / 'pack/tokenizer')
        assert cfg['pre'] == 'dbrx' and not cfg['ignore_merges'] and 'DBRX' in cfg['pre_pattern_source']
        assert loaded.special_ids == tok.special_ids or loaded.special_ids == {'tokenizer.ggml.eos_token_id': len(tokens)-1}
        for text in ('Привет 1234!', 'ab', '<|start_of_role|>user<|end_of_role|>Hi<|end_of_text|>'):
            assert loaded.encode(text, parse_special=True) == module.Tokenizer.from_gguf('model.gguf').encode(text, parse_special=True)
        assert (tmp / 'pack/tokenizer/chat_template.jinja').read_text() == md['tokenizer.chat_template']
        saved = md['tokenizer.chat_template']
        md['tokenizer.chat_template'] = ''
        try: module.extract('model.gguf', tmp / 'missing-template')
        except ValueError as exc: assert 'chat template' in str(exc)
        else: raise AssertionError('Granite without chat template was accepted')
        md['tokenizer.chat_template'] = saved
        md['tokenizer.ggml.eos_token_id'] = 5
        try: module.extract('model.gguf', tmp / 'bad-eos')
        except ValueError as exc: assert 'stop' in str(exc)
        else: raise AssertionError('Granite without declared end token was accepted')
    finally:
        sys.modules.pop('gguf_reader', None)
print('Granite DBRX tokenizer, BPE and pack tests passed')
