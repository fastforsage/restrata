#!/usr/bin/env python3
"""Offline test of the upstream XML tool parser for Nemotron-style output.

Uses synthetic model output and a small synthetic template fragment. Does not
prove the real GGUF template, actual generated tool use, or API interoperability.
"""
import pathlib
import shutil
import subprocess
import sys
import tempfile
root=pathlib.Path(__file__).resolve().parents[1]
if len(sys.argv)!=2: raise SystemExit('usage: test-nemotron-tools.py <PolyStrata checkout>')
source=pathlib.Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory() as tmp:
    tmp=pathlib.Path(tmp); shutil.copytree(source/'terminal/serve',tmp/'terminal/serve')
    (tmp/'terminal/tools').mkdir(parents=True)
    shutil.copy(source/'terminal/tools/strata_tokenizer.py',tmp/'terminal/tools/strata_tokenizer.py')
    subprocess.run(['git','apply',str(root/'poly-granite-tokenizer.patch')],cwd=tmp,check=True)
    sys.path.insert(0,str(tmp/'terminal'))
    from serve.frontend import OutputParser, parser_for_template, openai_to_messages
    from serve.toolformat import tool_format
    # Extracted grammar, not a copy of the complete real template.
    snippet='<tool_call>\n<function=example_function_name>\n<parameter=example_parameter_1>\nvalue\n</parameter>\n</function>\n</tool_call>'
    assert tool_format(snippet)=='xml' and parser_for_template(snippet) is OutputParser
    tool={'name':'lookup_weather','parameters':{'type':'object','properties':{
          'city':{'type':'string'}, 'days':{'type':'integer'}, 'tags':{'type':'array'}}}}
    call=('<tool_call>\n<function=lookup_weather>\n<parameter=city>\nКазань\n</parameter>\n'
          '<parameter=days>\n3\n</parameter>\n<parameter=tags>\n["снег", "ветер"]\n'
          '</parameter>\n</function>\n</tool_call>')
    for size in (1,2,5,20,len(call)+30):
        parser=OutputParser(thinking=True,tools=[tool],stream_tools=True,declared_only=True,compact_think=True)
        text='Сначала проверю.</think>'+call; events=[]
        for i in range(0,len(text),size): events+=parser.feed(text[i:i+size])
        events+=parser.finish('stop')
        reasoning=''.join(e.text or '' for e in events if e.kind=='reasoning')
        calls=[(e.call.name,e.call.arguments) for e in events if e.kind=='tool_call']
        assert reasoning=='Сначала проверю.',(size,reasoning)
        assert calls==[('lookup_weather',{'city':'Казань','days':3,'tags':['снег','ветер']})],(size,calls)
    for text in ('<tool_call><function=unknown>\n</function></tool_call>',
                 '<tool_call>\n<function=lookup_weather>\n<parameter=city>\n'):
        parser=OutputParser(thinking=False,tools=[tool],declared_only=True,compact_think=True)
        events=parser.feed(text)+parser.finish('stop')
        assert not any(e.kind=='tool_call' for e in events),events
    req={'messages':[{'role':'user','content':'Погода?'},
                     {'role':'assistant','content':None,'tool_calls':[{'id':'call1','type':'function',
                      'function':{'name':'lookup_weather','arguments':'{"city":"Казань","days":3}'}}]},
                     {'role':'tool','tool_call_id':'call1','content':'Снег'}],
         'tools':[{'type':'function','function':tool}]}
    messages,tools,kwargs=openai_to_messages(req)
    assert tools==[tool] and messages[1]['tool_calls'][0]['function']['arguments']=={'city':'Казань','days':3}
    assert messages[2]['role']=='tool' and messages[2]['content']=='Снег'
print('Synthetic Nemotron-style XML tool calls, streaming and input history: OK; real template/model not tested')
