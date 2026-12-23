#!/usr/bin/env python3
"""Compare two CPU drivers on a full-geometry, entirely synthetic GGUF.

Requires a sparse-file filesystem. This fixture has a logical size of about
18 GiB, but only synthetic headers and a few nonzero rows are written.
No real model, GPU or serving backend is tested.
"""
import importlib.util
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
if len(sys.argv)!=4:
    raise SystemExit('usage: test-nemotron-llama-synthetic.py <llama oracle> <scalar oracle> <PolyStrata checkout>')
llama,scalar=(str(Path(x).resolve()) for x in sys.argv[1:3])
sys.path.insert(0,str(Path(sys.argv[3])/'terminal/tools'))
from gguf_reader import GGUFFile
spec=importlib.util.spec_from_file_location('fixture_cli',root/'dev/test-nemotron-layout-cli.py')
f=importlib.util.module_from_spec(spec); spec.loader.exec_module(f)


def create(path):
    metadata=dict(f.metadata)
    metadata['general.name']='Synthetic Nemotron reference fixture'
    metadata['tokenizer.ggml.tokens']=[f'token{i}' for i in range(131072)]
    metadata['tokenizer.ggml.token_type']=[1]*131072
    metadata['tokenizer.ggml.merges']=[]
    def meta(key,value):
        if key=='tokenizer.ggml.token_type':
            return f.u32(9)+f.u32(5)+f.u64(len(value))+b''.join(struct.pack('<i',v) for v in value)
        if key in ('tokenizer.ggml.tokens','tokenizer.ggml.merges'):
            return f.u32(9)+f.u32(8)+f.u64(len(value))+b''.join(f.string(v) for v in value)
        return f.meta(value)
    header=bytearray(struct.pack('<IIQQ',0x46554747,3,len(f.tensors),len(metadata)))
    for key,value in metadata.items(): header+=f.string(key)+meta(key,value)
    offset=0
    for t in f.tensors:
        offset=f.align(offset)
        header+=f.string(t.name)+f.u32(len(t.shape))+b''.join(f.u64(x) for x in t.shape)+f.u32(f.ids[t.type_name])+f.u64(offset)
        n,size=f.blocks[t.type_name]; count=t.shape[0]//n
        for dim in t.shape[1:]: count*=dim
        offset+=count*size
    start=f.align(len(header))
    with path.open('wb') as dst: dst.write(header); dst.truncate(start+offset)
    ts={t.name:t for t in GGUFFile(path).tensors}
    with path.open('r+b') as dst:
        def write(name,at,data): dst.seek(start+ts[name].offset+at); dst.write(data)
        unit=struct.pack('<2688f',*[1]*2688)
        write('output_norm.weight',0,unit)
        for i in range(52):
            write(f'blk.{i}.attn_norm.weight',0,unit)
            name=f'blk.{i}.exp_probs_b.bias'
            if name in ts: write(name,0,struct.pack('<128f',*range(128)))
        stride=2688//32*34
        q8_first=b'\x00\x3c\x01'+b'\x00'*31
        write('token_embd.weight',0,b'\x00\x3c\x01\x01'+b'\x00'*30)
        write('token_embd.weight',stride,b'\x00\x3c\x02\x01'+b'\x00'*30)
        write('output.weight',7*stride,q8_first)
        write('output.weight',8*stride,b'\x00\x3c\x00\x01'+b'\x00'*30)
        # Nonzero Mamba, routed + shared MoE and attention; all other weights are zero.
        write('blk.0.ssm_in.weight',0,q8_first)
        write('blk.0.ssm_in.weight',4096*stride,q8_first)
        for row in (8192,9216): write('blk.0.ssm_in.weight',row*stride,q8_first)
        write('blk.0.ssm_out.weight',0,q8_first)
        write('blk.0.ssm_conv1d.weight',0,struct.pack('<4f',0,0,1,1))
        for channel in (4096,5120): write('blk.0.ssm_conv1d.weight',channel*16,struct.pack('<4f',0,0,0,1))
        write('blk.0.ssm_a',0,struct.pack('<f',-1))
        write('blk.0.ssm_d',0,struct.pack('<f',1))
        write('blk.0.ssm_norm.weight',0,struct.pack('<4096f',*[1]*4096))
        write('blk.1.ffn_up_shexp.weight',0,q8_first)
        write('blk.1.ffn_down_shexp.weight',0,q8_first)
        q4_first=b'\x00\x3c\x89'+b'\x88'*15
        write('blk.1.ffn_up_exps.weight',127*1856*(2688//32*18),q4_first)
        write('blk.1.ffn_down_exps.weight',127*2688*(1856//32*18),q4_first)
        write('blk.5.attn_v.weight',0,q8_first)
        write('blk.5.attn_output.weight',0,q8_first)

with tempfile.TemporaryDirectory() as tmp:
    tmp=Path(tmp); model=tmp/'synthetic.gguf'; create(model)
    output=[]
    for binary,name in ((llama,'llama'),(scalar,'scalar')):
        r=subprocess.run([binary,str(model),'0,1','7,8'],capture_output=True,text=True,timeout=180)
        if r.returncode:
            raise RuntimeError(f'{name} failed ({r.returncode}):\n{r.stderr[-4000:]}')
        path=tmp/(name+'.txt'); path.write_text(r.stdout); output.append(path)
        print(name, r.stdout.strip())
    # This threshold accounts for observed CPU activation quantization, not an
    # acceptance threshold for real weights. Print differences even when below it.
    subprocess.run([sys.executable,str(root/'scripts/compare-nemotron-logits.py'),
                    str(output[0]),str(output[1]),'--atol','0.03','--rtol','0.001'],check=True)
print('Synthetic selected-logit comparison only; real model and GPU NOT tested')
