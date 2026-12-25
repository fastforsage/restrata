#!/usr/bin/env python3
"""Candidate stop-token guard tested with synthetic tokenizer, no real GGUF."""
import collections
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
root=pathlib.Path(__file__).resolve().parents[1]
if len(sys.argv)!=2: raise SystemExit('usage: test-nemotron-stops.py <PolyStrata checkout>')
source=pathlib.Path(sys.argv[1])
with tempfile.TemporaryDirectory() as t:
    tmp=pathlib.Path(t); shutil.copytree(source/'terminal/serve',tmp/'terminal/serve')
    shutil.copytree(source/'terminal/tools',tmp/'terminal/tools')
    shutil.copytree(source/'terminal/strata_control',tmp/'terminal/strata_control')
    shutil.copytree(source/'terminal/strata_cli',tmp/'terminal/strata_cli')
    for patch in ('poly-granite-tokenizer.patch','poly-nemotron-stop.patch'):
        subprocess.run(['git','apply','--check',str(root/patch)],cwd=tmp,check=True)
        subprocess.run(['git','apply',str(root/patch)],cwd=tmp,check=True)
    sys.path[:0]=[str(tmp/'terminal'),str(tmp/'terminal/tools')]
    from serve.server import Service
    class Tok:
        control_tokens=[]; special_ids={}
        def __init__(self,end,pre,declared):
            self.end=end; self.pre=pre
            self.special_tokens={} if declared is None else {'<|endoftext|>':declared}
        def encode(self,s,parse_special=False):
            if s=='<|im_end|>': return [11]
            if s=='<|endoftext|>': return self.end
            return [20,21]
    def get(end,pre='nemotron35',declared=None):
        s=Service.__new__(Service); s.engine=SimpleNamespace(); s.template=SimpleNamespace(source='')
        s._prompt_cache_lock=threading.Lock(); s._exact_prompt_cache=collections.OrderedDict()
        s._render_inc_cache=collections.OrderedDict(); s._tpl_const_cache={}
        s._sync_tail_effort_ids=lambda:None
        s._read_tokenizer(Tok(end,pre,declared)); return s
    assert get([123,124,125]).stop_ids=={11}
    assert get([]).stop_ids=={11}
    assert get([1]).stop_ids=={11}  # one ordinary vocabulary ID is not proof of special-token status
    assert get([1],declared=2).stop_ids=={11}
    assert get([1],declared=1).stop_ids=={1,11}
    assert get([1],declared=1).engine.eos_ids==frozenset((1,11))
    # No behavior change to other tokenizer families, even for fragments.
    assert get([123,124,125],pre='qwen35').stop_ids=={11,123,124,125}
    assert get([1],pre='qwen35').stop_ids=={1,11}
print('Candidate stop guard: Nemotron requires a registered special end token; other families unchanged; real GGUF untested')
