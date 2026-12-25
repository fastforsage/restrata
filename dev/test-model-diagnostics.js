'use strict';
const assert = require('assert');
const diag = require('../scripts/model-diagnostics.js');
(async () => {
  let calls = [];
  let stopped = false;
  const options = { currentModel: async () => stopped ? 'different' : 'model-a', probe: async test => {
    calls.push(test);
    const s = test.messages[0].content;
    if (test.messages.some(m => m.role === 'tool')) return { content:'sunny', finish:'stop', usage:{}, seconds:1 };
    if (test.tools) return { content:null, finish:'tool_calls', seconds:1, tool_calls:[{id:'call1', type:'function', function:{name:'lookup_weather', arguments:'{"city":"Paris"}'}}] };
    if (test.stream) return { content:'HELLO', finish:'stop', seconds:1, stream_done:true };
    let answer = s.includes('AMBER') ? 'AMBER' : s.includes('7429') ? 'COBALT-7429' : 'COBALT';
    return { content:answer, finish:'stop', usage:{prompt_tokens:10}, seconds:1 };
  }};
  let report = await diag.run('diagnostic', options);
  assert.equal(calls.length, 7);
  assert.equal(calls[0].chatTemplateKwargs.enable_thinking, false);
  assert.equal(calls[4].chatTemplateKwargs.enable_thinking, false);
  assert.equal(report.repeat, 'MATCH');
  assert.equal(report.rows[3].assessment, 'MATCH');
  assert.equal(report.rows[4].assessment, 'MATCH');
  assert.equal(report.rows[5].assessment, 'MATCH');
  assert.equal(report.rows[6].assessment, 'MATCH');
  assert(diag.format(report).includes('SKIP:'));
  assert(calls[5].messages.some(m => m.role === 'tool' && m.content.includes('sunny')));
  const expected = ['391','23','ДА','32']; let n = 0;
  report = await diag.run('intelligence', {currentModel:async () => 'model-a', probe:async test => { assert.equal(test.maxTokens,512); return {content:expected[n++], finish:'stop', seconds:1}; }});
  assert.equal(report.matches, 4);
  assert(diag.format(report).includes('не IQ'));
  n = 0;
  report = await diag.run('intelligence', {currentModel:async () => 'm', probe:async () => ({content:'Explanation with 391', finish:'length', seconds:1})});
  assert.equal(report.rows[0].assessment, 'INCOMPLETE');
  report = await diag.run('diagnostic', {currentModel:async () => 'm', probe:async () => ({content:'', finish:'stop', seconds:1})});
  assert.equal(report.repeat, 'INCONCLUSIVE');
  assert.equal(report.rows[5].assessment, 'SKIP');
  let callsBeforePoison=0;
  report = await diag.run('diagnostic', {currentModel:async ()=>'m', probe:async () => {
    callsBeforePoison++;
    throw new Error('HTTP 400 Nemotron MoE layer=3 pos=400 phase=routing: nonfinite input HIP=1; unload the model before retrying');
  }});
  assert(report.failure_latched && report.rows.length===1 && callsBeforePoison===1);
  assert(diag.format(report).includes('требуется выгрузить'));
  let count = 0;
  report = await diag.run('diagnostic', {currentModel:async () => ++count <= 2 ? 'one' : 'two', probe:options.probe});
  assert.equal(report.rows.length, 1);
  assert.equal(report.changed, 'two');
  // A stalled request must not hide already completed cases. Updates carry
  // snapshots (not the live mutable rows array), including errors and SKIP.
  let releaseSecond, seen = [], startedSecond;
  const secondStarted = new Promise(resolve => { startedSecond = resolve; });
  const hold = new Promise(resolve => { releaseSecond = resolve; });
  let step = 0;
  const live = diag.run('diagnostic', {
    currentModel:async () => 'm', onUpdate:r => seen.push(r),
    probe:async () => {
      step++;
      if (step === 2) { startedSecond(); await hold; throw new Error('synthetic failure'); }
      if (step === 5) return {content:'not a tool',finish:'stop',seconds:0};
      return {content:'COBALT',finish:'stop',seconds:0};
    }
  });
  await secondStarted;
  assert.equal(seen[0].rows.length, 0);
  assert.equal(seen[seen.length-1].rows.length, 1);
  assert(diag.format(seen[seen.length-1]).includes('ПРОМЕЖУТОЧНЫЙ ОТЧЁТ'));
  assert(diag.format(seen[seen.length-1]).includes('A/B/A: ОЖИДАЕТ'));
  releaseSecond();
  const finished = await live;
  assert.equal(seen[1].rows.length, 1); // snapshot did not grow
  assert(seen.some(r => r.rows.some(row => row.assessment === 'ERROR')));
  assert(seen.some(r => r.rows.some(row => row.name.startsWith('Tool result') && row.assessment === 'SKIP')));
  assert.equal(seen[seen.length-1].finished, finished.finished);
  assert(!diag.format(finished).includes('ПРОМЕЖУТОЧНЫЙ ОТЧЁТ'));
  const ctl = new AbortController(); ctl.abort();
  report = await diag.run('diagnostic', {currentModel:async () => 'one', signal:ctl.signal, probe:options.probe});
  assert(report.cancelled && report.rows.length === 0);
  console.log('Universal model diagnostics tests passed');
})().catch(e => { console.error(e); process.exit(1); });
