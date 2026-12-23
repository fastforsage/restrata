#!/usr/bin/env python3
"""Offline candidate patch test. Minimal synthetic template, not the real GGUF."""
import pathlib
import shutil
import subprocess
import sys
import tempfile
root=pathlib.Path(__file__).resolve().parents[1]
if len(sys.argv) not in (2,3): raise SystemExit('usage: test-nemotron-chat.py <PolyStrata checkout> [Nemotron-template.jinja]')
source=pathlib.Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as t:
    tmp=pathlib.Path(t)
    shutil.copytree(source/'terminal/serve',tmp/'terminal/serve')
    (tmp/'terminal/tools').mkdir(parents=True)
    shutil.copy(source/'terminal/tools/strata_tokenizer.py',tmp/'terminal/tools/strata_tokenizer.py')
    for patch in ('poly-granite-tokenizer.patch','poly-nemotron-chat.patch'):
        subprocess.run(['git','apply','--check',str(root/patch)],cwd=tmp,check=True)
        subprocess.run(['git','apply',str(root/patch)],cwd=tmp,check=True)
    sys.path.insert(0,str(tmp/'terminal'))
    from serve.frontend import ChatTemplate,openai_to_messages
    # Only the relevant history/compact-thinking behavior, not NVIDIA's full template.
    template='''{%- set truncate_history_thinking = truncate_history_thinking if truncate_history_thinking is defined else true -%}
{%- set ns=namespace(last=-1) -%}
{%- for m in messages -%}{%- if m.role == "user" -%}{%- set ns.last=loop.index0 -%}{%- endif -%}{%- endfor -%}
{%- for m in messages -%}
{%- if m.role == "assistant" -%}
{{- "A:" -}}
{%- if m.reasoning_content is defined and (not truncate_history_thinking or loop.index0 > ns.last) -%}{{- "<think>"~m.reasoning_content~"</think>" -}}{%- else -%}{{- "<think></think>" -}}{%- endif -%}
{{- m.content -}}|
{%- else -%}{{- m.role ~ ":" ~ m.content ~ "|" -}}{%- endif -%}
{%- endfor -%}
{%- if add_generation_prompt -%}{{- "assistant\\n" -}}{%- if enable_thinking is defined and not enable_thinking -%}{{- "<think></think>" -}}{%- endif -%}{%- endif -%}'''
    path=tmp/'template.jinja'; path.write_text(template)
    chat=ChatTemplate(path)
    assert chat.compact_think
    req={'messages':[{'role':'user','content':'first'},
                     {'role':'assistant','content':'<think>private</think>answer'},
                     {'role':'user','content':'next'}]}
    msgs,tools,kw=openai_to_messages(req)
    before=[dict(m) for m in msgs]
    assert 'private' not in chat.render(msgs,tools=tools,**kw)
    assert 'private' in chat.render(msgs,tools=tools,preserve_thinking=True,**kw)
    assert msgs==before
    for native,preserve,expected in ((True,True,False),(False,False,True)):
        r={**req,'chat_template_kwargs':{'truncate_history_thinking':native,'preserve_thinking':preserve}}
        m,t,k=openai_to_messages(r)
        assert k['truncate_history_thinking'] is native
        assert ('private' in chat.render(m,tools=t,**k)) is expected
    r={**req,'chat_template_kwargs':{'enable_thinking':False,'truncate_history_thinking':False}}
    m,t,k=openai_to_messages(r)
    assert chat.render(m,tools=t,**k).endswith('assistant\n<think></think>')
    assert 'private' in chat.render(m,tools=t,**k)
    m,t,k=openai_to_messages({**req,'chat_template_kwargs':{'truncate_history_thinking':'false'}})
    assert 'truncate_history_thinking' not in k
    late={'messages':[{'role':'user','content':'first'}, {'role':'system','content':'late'}]}
    m,_,_=openai_to_messages(late)
    assert m[-1]['role']=='user' and 'late' in m[-1]['content']
    # A template that does not declare the native option must not receive it.
    p=tmp/'other.jinja'; p.write_text('{{ other_setting | default("absent") }}')
    other=ChatTemplate(p)
    class Capture:
        def render(self, **kw): return kw
    other.template=Capture()
    rendered=other.render([{'role':'user','content':'x'}],preserve_thinking=True)
    assert 'truncate_history_thinking' not in rendered
    if len(sys.argv)==3:
        import json
        from jinja2.sandbox import ImmutableSandboxedEnvironment
        from serve.toolformat import tool_format
        actual=pathlib.Path(sys.argv[2]).resolve()
        official=ChatTemplate(actual)
        assert official.compact_think and tool_format(official.source)=='xml'
        env=ImmutableSandboxedEnvironment(trim_blocks=True,lstrip_blocks=True,extensions=['jinja2.ext.loopcontrols'])
        env.filters['tojson']=lambda x,ensure_ascii=False,indent=None,separators=None,sort_keys=False: json.dumps(
            x,ensure_ascii=ensure_ascii,indent=indent,separators=separators,sort_keys=sort_keys)
        env.filters['from_json']=json.loads
        reference=env.from_string(actual.read_text())
        tool={'type':'function','function':{'name':'lookup_weather','description':'weather',
              'parameters':{'type':'object','properties':{'city':{'type':'string'},'days':{'type':'integer'}},
                            'required':['city']}}}
        history=[{'role':'system','content':'System instruction'}, {'role':'user','content':'Погода?'},
                 {'role':'assistant','reasoning_content':'secret','content':'check',
                  'tool_calls':[{'id':'x','type':'function','function':{'name':'lookup_weather',
                  'arguments':'{"city":"Казань","days":2}'}}]},
                 {'role':'tool','tool_call_id':'x','content':'Снег'},
                 {'role':'assistant','content':'Холодно'}, {'role':'user','content':'А завтра?'}]
        for options in ({}, {'enable_thinking':False}, {'preserve_thinking':True},
                        {'truncate_history_thinking':False},
                        {'preserve_thinking':True,'truncate_history_thinking':True}):
            request={'messages':history,'tools':[tool],'chat_template_kwargs':options}
            messages,tools,kw=openai_to_messages(request)
            expected=dict(kw)
            if ('truncate_history_thinking' not in expected and
                    isinstance(expected.get('preserve_thinking'),bool)):
                expected['truncate_history_thinking']=not expected['preserve_thinking']
            baseline=reference.render(messages=messages,tools=tools,add_generation_prompt=True,**expected)
            result=official.render(messages,tools=tools,**kw)
            assert result==baseline,options
            assert ('secret' in result)==(not expected.get('truncate_history_thinking',True)),options
            assert '<function=lookup_weather>' in result and '<tool_response>\nСнег' in result
            assert result.endswith('<|im_start|>assistant\n<think></think>' if options.get('enable_thinking') is False
                                   else '<|im_start|>assistant\n<think>\n')
        # No system message still emits an empty system turn. Consecutive tool
        # responses share one user turn, reordered into the call order.
        multi={'messages':[{'role':'user','content':'lookup'},
                 {'role':'assistant','content':None,'tool_calls':[
                   {'id':'a','type':'function','function':{'name':'lookup_weather','arguments':'{"city":"A"}'}},
                   {'id':'b','type':'function','function':{'name':'lookup_weather','arguments':'{"city":"B"}'}}]},
                 {'role':'tool','tool_call_id':'b','content':'B result'},
                 {'role':'tool','tool_call_id':'a','content':'A result'}], 'tools':[tool]}
        m,t,k=openai_to_messages(multi)
        assert [x['content'] for x in m if x['role']=='tool']==['A result','B result']
        prompt=official.render(m,tools=t,**k)
        assert prompt.startswith('<|im_start|>system\n# Tools')
        assert official.render([{'role':'user','content':'x'}]).startswith('<|im_start|>system\n<|im_end|>\n')
        assert prompt.count('<tool_response>')==2
        assert '<|im_start|>user\n<tool_response>\nA result\n</tool_response>\n<tool_response>\nB result' in prompt
        assert prompt==reference.render(messages=m,tools=t,add_generation_prompt=True,**k)
        late={'messages':[{'role':'user','content':'first'},{'role':'system','content':'late directive'}]}
        m,t,k=openai_to_messages(late)
        assert m[-1]['role']=='user' and 'late directive' in m[-1]['content']
        assert official.render(m,tools=t,**k)==reference.render(messages=m,tools=t,add_generation_prompt=True,**k)
        print('Pinned external Nemotron template rendering/history/tool cases: OK; GGUF/model untested')
print('Candidate chat patch: synthetic history, precedence and thinking tests OK')
