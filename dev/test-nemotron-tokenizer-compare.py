#!/usr/bin/env python3
"""Test comparison bookkeeping with dummy objects, not an actual vocabulary."""
import importlib.util
from pathlib import Path
root=Path(__file__).resolve().parents[1]
s=importlib.util.spec_from_file_location('comp',root/'scripts/compare-nemotron-tokenizers.py')
m=importlib.util.module_from_spec(s); s.loader.exec_module(m)
class HF:
    def get_vocab_size(self): return 131072
    def token_to_id(self,t): return 11
    def encode(self,t,add_special_tokens=False): return type('Encoded',(),{'ids': [len(t)]})()
    def decode(self,ids,skip_special_tokens=False): return str(ids[0])
class Candidate:
    pre='nemotron35'; tokens=range(131072)
    special_ids={'tokenizer.ggml.bos_token_id':1,'tokenizer.ggml.eos_token_id':11}
    def encode(self,t,parse_special=False): return [len(t)]
    def decode(self,ids): return str(ids[0])
hf=HF(); c=Candidate(); assert not m.compare(hf,c)
c.pre='pixtral'; assert m.compare(hf,c)[0][0]=='pre'
c.pre='nemotron35'; c.special_ids={}; assert any(x[0]=='eos' for x in m.compare(hf,c))
print('Nemotron tokenizer comparator bookkeeping: OK; no real vocabularies tested')
