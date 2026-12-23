#!/usr/bin/env python3
"""Exercise offline comparator with two fully synthetic 131072-entry vocabularies."""
import importlib.util
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
from tokenizers import AddedToken, Regex, Tokenizer, decoders, models, pre_tokenizers
root=pathlib.Path(__file__).resolve().parents[1]
if len(sys.argv)!=2: raise SystemExit('usage: test-nemotron-tokenizer-compare-integration.py <PolyStrata checkout>')
source=pathlib.Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as d:
    tmp=pathlib.Path(d)
    for name in ('terminal/tools/strata_tokenizer.py','terminal/tools/gguf_reader.py',
                 'terminal/serve/frontend.py','terminal/serve/models.py','terminal/serve/server.py'):
        target=tmp/name; target.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(source/name,target)
    for patch in ('poly-granite-tokenizer.patch','poly-nemotron-tokenizer.patch'):
        subprocess.run(['git','apply',str(root/patch)],cwd=tmp,check=True)
    sys.path.insert(0,str(tmp/'terminal/tools'))
    spec=importlib.util.spec_from_file_location('candidate',tmp/'terminal/tools/strata_tokenizer.py')
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    markers=['<|im_start|>','<|im_end|>','<think>','</think>','<tool_call>','</tool_call>']
    tokens=list(mod.BYTE_TO_UNICODE.values())+markers+['123','hello']
    tokens+=['synthetic_'+str(i) for i in range(131072-len(tokens))]
    for text,index in (('<|im_start|>',10),('<|im_end|>',11)):
        j=tokens.index(text); tokens[index],tokens[j]=tokens[j],tokens[index]
    types=[1]*len(tokens)
    for marker in markers: types[tokens.index(marker)]=3 if marker.startswith('<|') else 4
    hf=Tokenizer(models.BPE(vocab={t:i for i,t in enumerate(tokens)},merges=[],ignore_merges=True))
    hf.pre_tokenizer=pre_tokenizers.Sequence([pre_tokenizers.Split(Regex(mod.NEMOTRON35_PATTERN),behavior='isolated'),
                                              pre_tokenizers.ByteLevel(add_prefix_space=False,use_regex=False)])
    hf.decoder=decoders.ByteLevel()
    hf.add_special_tokens([AddedToken(t,special=True,normalized=False) for t in markers[:2]])
    hf.add_tokens([AddedToken(t,special=False,normalized=False) for t in markers[2:]])
    hf.save(str(tmp/'tokenizer.json'))
    u32=lambda n:struct.pack('<I',n); u64=lambda n:struct.pack('<Q',n)
    def string(v):
        b=v.encode('utf-8'); return u64(len(b))+b
    def st(v): return u32(8)+string(v)
    def number(v): return u32(4)+u32(v)
    def array_strings(v): return u32(9)+u32(8)+u64(len(v))+b''.join(string(x) for x in v)
    def array_ints(v): return u32(9)+u32(5)+u64(len(v))+b''.join(struct.pack('<i',x) for x in v)
    md={'general.architecture':st('nemotron_h_moe'),'nemotron_h_moe.block_count':number(52),
        'nemotron_h_moe.embedding_length':number(2688),'nemotron_h_moe.expert_count':number(128),
        'nemotron_h_moe.expert_used_count':number(6),'tokenizer.ggml.model':st('gpt2'),
        'tokenizer.ggml.pre':st('pixtral'),'tokenizer.ggml.tokens':array_strings(tokens),
        'tokenizer.ggml.merges':array_strings([]),'tokenizer.ggml.token_type':array_ints(types),
        'tokenizer.ggml.bos_token_id':number(1),'tokenizer.ggml.eos_token_id':number(11)}
    header=struct.pack('<IIQQ',0x46554747,3,0,len(md))+b''.join(string(k)+v for k,v in md.items())
    model=tmp/'synthetic.gguf'; model.write_bytes(header+b'\0'*((-len(header))%32))
    command=[sys.executable,str(root/'scripts/compare-nemotron-tokenizers.py'),str(model),str(tmp/'tokenizer.json'),
             '--tools-dir',str(tmp/'terminal/tools')]
    result=subprocess.run(command,capture_output=True,text=True)
    assert result.returncode==0,(result.returncode,result.stdout,result.stderr)
    # Negative control: a wrong GGUF EOS must fail, not silently pass.
    md['tokenizer.ggml.eos_token_id']=number(12)
    header=struct.pack('<IIQQ',0x46554747,3,0,len(md))+b''.join(string(k)+v for k,v in md.items())
    model.write_bytes(header+b'\0'*((-len(header))%32))
    bad=subprocess.run(command,capture_output=True,text=True)
    assert bad.returncode==1 and '"eos"' in bad.stdout,(bad.returncode,bad.stdout,bad.stderr)
print('Offline tokenizer comparator end-to-end synthetic fixtures: OK; no real GGUF or NVIDIA vocab')
