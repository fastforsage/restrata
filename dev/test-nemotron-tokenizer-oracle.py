#!/usr/bin/env python3
"""Compare NVIDIA-pattern candidate against pinned llama.cpp with SYNTHETIC vocabulary.

This is not parity against Nemotron's actual vocabulary, chat template or GGUF.
"""
import pathlib,sys,subprocess,tempfile,shutil,struct
root=pathlib.Path(__file__).resolve().parents[1]
if len(sys.argv)!=3:
 raise SystemExit('usage: test-nemotron-tokenizer-oracle.py <llama-text binary> <PolyStrata checkout>')
oracle=str(pathlib.Path(sys.argv[1]).resolve()); upstream=pathlib.Path(sys.argv[2]).resolve()
with tempfile.TemporaryDirectory() as d:
 d=pathlib.Path(d)
 for name in ('terminal/tools/strata_tokenizer.py','terminal/tools/gguf_reader.py','terminal/serve/frontend.py','terminal/serve/models.py','terminal/serve/server.py'):
  dst=d/name; dst.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(upstream/name,dst)
 for patch in ('poly-granite-tokenizer.patch','poly-nemotron-tokenizer.patch'):
  subprocess.run(['git','apply',str(root/patch)],cwd=d,check=True)
 sys.path.insert(0,str(d/'terminal/tools'))
 from strata_tokenizer import Tokenizer,BYTE_TO_UNICODE,UnknownPreTokenizer
 toks=list(BYTE_TO_UNICODE.values())+['hello','<|im_start|>','<|im_end|>','<think>','Ġhello','123']
 toks += ['zz_synthetic_'+str(i) for i in range(131072-len(toks))]
 types=[1]*131072;types[257]=3;types[258]=3;types[259]=4
 u32=lambda x:struct.pack('<I',x);u64=lambda x:struct.pack('<Q',x)
 def string(v):b=v.encode();return u64(len(b))+b
 def st(v):return u32(8)+string(v)
 def arrstr(v):return u32(9)+u32(8)+u64(len(v))+b''.join(string(x) for x in v)
 def arrint(v):return u32(9)+u32(5)+u64(len(v))+b''.join(struct.pack('<i',x) for x in v)
 md={'general.architecture':st('nemotron_h_moe'),'nemotron_h_moe.block_count':u32(4)+u32(52),'nemotron_h_moe.embedding_length':u32(4)+u32(2688),'nemotron_h_moe.expert_count':u32(4)+u32(128),'nemotron_h_moe.expert_used_count':u32(4)+u32(6),'tokenizer.ggml.model':st('gpt2'),'tokenizer.ggml.pre':st('pixtral'), 'tokenizer.ggml.tokens':arrstr(toks),'tokenizer.ggml.token_type':arrint(types),'tokenizer.ggml.merges':arrstr([]), 'tokenizer.ggml.bos_token_id':u32(4)+u32(257),'tokenizer.ggml.eos_token_id':u32(4)+u32(258),'tokenizer.ggml.add_bos_token':u32(7)+b'\x00','tokenizer.ggml.add_eos_token':u32(7)+b'\x00'}
 data=struct.pack('<IIQQ',0x46554747,3,0,len(md))+b''.join(string(k)+v for k,v in md.items()); path=d/'vocab.gguf';path.write_bytes(data+b'\x00'*((-len(data))%32))
 tk=Tokenizer.from_gguf(path)
 assert tk.pre=='nemotron35'
 bad=dict(md); bad['nemotron_h_moe.block_count']=u32(4)+u32(51)
 raw=struct.pack('<IIQQ',0x46554747,3,0,len(bad))+b''.join(string(k)+v for k,v in bad.items())
 badpath=d/'other.gguf'; badpath.write_bytes(raw+b'\x00'*((-len(raw))%32))
 try: Tokenizer.from_gguf(badpath)
 except UnknownPreTokenizer: pass
 else: raise AssertionError('unrecognized pixtral model must fail closed')
 cases=['hello',' hello','Hello, world!','Привет, мир! 1234','日本語','emoji 🌍','e\u0301\r\n\t','<|im_start|>user<|im_end|>','<think>ok</think>',"DON'T I'll 12345"]
 mismatches=[]
 for text in cases:
  for special in (False,True):
   p=subprocess.run([oracle,str(path),'encode-special' if special else 'encode',text],capture_output=True,text=True)
   if p.returncode: print('FAILED',p.stderr[-2500:]);sys.exit(1)
   try:a=list(map(int,p.stdout.strip().split(','))) if p.stdout.strip() else []
   except Exception as ex:print(p.stdout,ex);raise
   b=tk.encode(text,parse_special=special)
   if a!=b: mismatches.append((text,special,a,b))
 assert len(mismatches)==4 and all('1234' in text for text,_,_,_ in mismatches),mismatches
 # A synthetic whole-vocabulary 123 piece demonstrates why the old llama3
 # mapping can differ: NVIDIA splits each decimal digit before BPE.
 assert all(261 in a and 261 not in b for _,_,a,b in mismatches),mismatches
 print('Synthetic tokenizer: 4 expected differences from pinned llama pixtral; actual vocabulary untested')
