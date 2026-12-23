#!/usr/bin/env python3
"""Compare two CPU drivers on a full-geometry, entirely synthetic GGUF.

Requires a sparse-file filesystem. This fixture has a logical size of about
18 GiB, but only synthetic headers and a few nonzero rows are written.
No real model, GPU or serving backend is tested.
"""
import importlib.util
import os
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parents[1]
if len(sys.argv) not in (4,5) or (len(sys.argv)==5 and sys.argv[4] not in ("--rich","--rich-full")):
    raise SystemExit('usage: test-nemotron-llama-synthetic.py <llama oracle> <scalar oracle> <PolyStrata checkout> [--rich|--rich-full]')
llama,scalar=(str(Path(x).resolve()) for x in sys.argv[1:3])
sys.path.insert(0,str(Path(sys.argv[3])/'terminal/tools'))
from gguf_reader import GGUFFile
spec=importlib.util.spec_from_file_location('fixture_cli',root/'dev/test-nemotron-layout-cli.py')
f=importlib.util.module_from_spec(spec); spec.loader.exec_module(f)


def create(path, rich=False):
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
        if rich:
            # Every block contributes. Sparse two-coordinate matrices keep this
            # fixture affordable, but exercise 23 recurrent, 23 routed/shared
            # and six attention branches over more than one position.
            scale=struct.pack('<e',0.125)
            q8a=scale+bytes([2,1])+bytes(30)
            q8b=scale+bytes([1,2])+bytes(30)
            q4=scale+bytes([0x99])+bytes([0x88])*15
            q4_up_stride=2688//32*18
            q4_down_stride=1856//32*18
            for i in range(52):
                prefix=f'blk.{i}.'
                if prefix+'ssm_in.weight' in ts:
                    for row in (0,1,4096,4097,8192,9216):
                        write(prefix+'ssm_in.weight',row*stride,q8a if row%2==0 else q8b)
                    for row in (0,1): write(prefix+'ssm_out.weight',row*(4096//32*34),q8a if row==0 else q8b)
                    for channel in (0,1,4096,5120):
                        write(prefix+'ssm_conv1d.weight',channel*16,struct.pack('<4f',0,0.25,0.5,1))
                    write(prefix+'ssm_a',0,struct.pack('<64f',*([-0.5]*64)))
                    write(prefix+'ssm_d',0,struct.pack('<64f',*([0.5]*64)))
                    write(prefix+'ssm_norm.weight',0,struct.pack('<4096f',*([1]*4096)))
                elif prefix+'ffn_up_exps.weight' in ts:
                    for row in (0,1):
                        write(prefix+'ffn_gate_inp.weight',row*(2688*4),struct.pack('<2688f',*([0.1,0.2]+[0]*2686)))
                        write(prefix+'ffn_up_shexp.weight',row*stride,q8a if row==0 else q8b)
                        write(prefix+'ffn_down_shexp.weight',row*(3712//32*34),q8a if row==0 else q8b)
                    for expert in range(122,128):
                        for row in (0,1):
                            write(prefix+'ffn_up_exps.weight',(expert*1856+row)*q4_up_stride,q4)
                            write(prefix+'ffn_down_exps.weight',(expert*2688+row)*q4_down_stride,q4)
                else:
                    for suffix in ('attn_q.weight','attn_k.weight','attn_v.weight'):
                        for row in (0,1): write(prefix+suffix,row*stride,q8a if row==0 else q8b)
                    for row in (0,1):
                        write(prefix+'attn_output.weight',row*(4096//32*34),q8a if row==0 else q8b)
            write('output.weight',9*stride,q8a)
            write('output.weight',10*stride,q8b)

full='--rich-full' in sys.argv[4:]
rich=full or '--rich' in sys.argv[4:]
with tempfile.TemporaryDirectory() as tmp:
    tmp=Path(tmp); model=tmp/'synthetic.gguf'; create(model, rich=rich)
    tokens='0' if full else '0,1,0' if rich else '0,1'
    rows='all' if full else '7,8,9,10' if rich else '7,8'
    output=[]; traces={}
    for binary,name in ((llama,'llama'),(scalar,'scalar')):
        r=subprocess.run([binary,str(model),tokens, rows],capture_output=True,text=True,timeout=180,
                         env={**os.environ, **({"NEMOTRON_OUTPUT_Q8":"1"} if rich else {}),
                              **({"NEMOTRON_TRACE":"1"} if rich and not full else {})})
        if r.returncode:
            raise RuntimeError(f'{name} failed ({r.returncode}):\n{r.stderr[-4000:]}')
        if rich and not full:
            traces[name]={}
            for line in r.stderr.splitlines():
                parts=line.split()
                if len(parts)==6 and parts[0]=='TRACE':
                    key=tuple(map(int,parts[1:4]))
                    if key in traces[name]: raise RuntimeError(f'duplicate trace {name} {key}')
                    traces[name][key]=tuple(map(float,parts[4:6]))
        path=tmp/(name+'.txt'); path.write_text(r.stdout); output.append(path)
        print(name, f'{len(r.stdout.splitlines())} full-vocabulary logits' if full else r.stdout.strip(),flush=True)
        if full and len(r.stdout.splitlines())!=2*131072: raise RuntimeError(f'{name}: missing full logits')
    if rich and not full:
        if set(traces['llama'])!=set(traces['scalar']) or len(traces['scalar'])!=52*3*2:
            raise RuntimeError(f"trace shape mismatch: {len(traces['llama'])}, {len(traces['scalar'])}")
        for name, values in traces.items():
            for key, v in values.items():
                if not all(math.isfinite(x) for x in v): raise RuntimeError(f'nonfinite {name} trace {key}')
                if key[0]==0 and v!=values[(1,key[1],key[2])]:
                    raise RuntimeError(f'reset changed {name} trace {key}')
        # Synthetic-only guard; the two paths use different activation precision.
        for key, ref in traces['llama'].items():
            for a,b in zip(ref,traces['scalar'][key]):
                if abs(a-b)>0.01+0.01*abs(a):
                    raise RuntimeError(f'synthetic block trace mismatch {key}: {a} vs {b}')
        for pos in range(3):
            print(f'position {pos}: layer trace deltas (first two coordinates)')
            for layer in range(52):
                key=(0,pos,layer)
                ref=traces['llama'][key]; got=traces['scalar'][key]
                delta=max(abs(a-b) for a,b in zip(ref,got))
                if layer<3 or layer in (5,12,19,26,33,42,51):
                    print(layer, f'{delta:.8g}', ref, got)
    if rich and not full:
        # Batched prefill is a separate llama.cpp execution path; do not trace
        # per-token block outputs there, as a graph tensor contains many rows.
        env={k:v for k,v in os.environ.items() if k not in ('NEMOTRON_TRACE','NEMOTRON_OUTPUT_Q8')}
        batch=subprocess.run([llama,str(model),tokens,rows,'--batch'],capture_output=True,text=True,
                             timeout=180,env=env)
        if batch.returncode: raise RuntimeError(f'llama batch failed: {batch.stderr[-4000:]}')
        batch_path=tmp/'llama-batch.txt'; batch_path.write_text(batch.stdout)
        print('Comparing llama.cpp batched prefill with token-by-token decode:',flush=True)
        subprocess.run([sys.executable,str(root/'scripts/compare-nemotron-logits.py'),
                        str(output[0]),str(batch_path),'--atol','0.03','--rtol','0.001'],check=True)
    # This threshold accounts for observed CPU activation quantization, not an
    # acceptance threshold for real weights. Print differences even when below it.
    subprocess.run([sys.executable,str(root/'scripts/compare-nemotron-logits.py'),
                    str(output[0]),str(output[1]),'--atol','0.03','--rtol','0.001'],check=True)
print('Synthetic sparse fixture only; real model and GPU NOT tested')
