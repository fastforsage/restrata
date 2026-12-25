// Architecture-neutral, bounded probes for a currently loaded OpenAI-compatible model.
// No execution of model-produced code or tool calls. This is not model certification.
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.RestrataDiagnostics = factory();
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';
  var A = 'Reply with exactly one word: COBALT';
  var B = 'Reply with exactly one word: AMBER';
  var tool = {type:'function', function:{name:'lookup_weather', description:'Find the weather for a city',
    parameters:{type:'object', properties:{city:{type:'string'}}, required:['city'], additionalProperties:false}}};
  function text(prompt, max) { return {messages:[{role:'user',content:prompt}], maxTokens:max || 128}; }
  function quick(prompt) { return Object.assign(text(prompt), {chatTemplateKwargs:{enable_thinking:false}}); }
  function content(result) { return typeof result.content === 'string' ? result.content.trim() : ''; }
  function complete(r) { return r && r.finish !== 'length' && (content(r) !== '' || (r.tool_calls || []).length > 0); }
  function details(r) { return {content:r.content, tool_calls:r.tool_calls || [], finish:r.finish || null, stream_done:!!r.stream_done,
    usage:r.usage || {}, seconds:r.seconds, reasoning_content:r.reasoning || null}; }
  function equalWord(r, word) { return new RegExp('^\\s*' + word + '[.!]?\\s*$', 'i').test(content(r)); }
  function toolOk(r) {
    try {
      var calls = r.tool_calls || [];
      if (calls.length !== 1 || !calls[0].id || r.finish !== 'tool_calls') return false;
      var f = calls[0].function, args = JSON.parse(f.arguments);
      return f.name === 'lookup_weather' && typeof args.city === 'string' && args.city.toLowerCase() === 'paris';
    } catch (_) { return false; }
  }
  var intelligence = [
    {name:'Арифметика', prompt:'Вычисли 17 × 23. Ответь только числом.', expected:'391'},
    {name:'Задача', prompt:'Было 24 детали, треть использовали, затем привезли 7. Сколько стало? Ответь только числом.', expected:'23'},
    {name:'Логика', prompt:'Все зоры — миры. Все миры — луны. Обязательно ли все зоры — луны? Ответь только ДА или НЕТ.', expected:'ДА'},
    {name:'Последовательность', prompt:'Продолжи последовательность: 2, 4, 8, 16, ? Ответь только числом.', expected:'32'}
  ];
  async function run(mode, options) {
    if (!options || typeof options.probe !== 'function' || typeof options.currentModel !== 'function') throw new Error('missing diagnostic callbacks');
    if (mode !== 'diagnostic' && mode !== 'intelligence') throw new Error('unknown test');
    var model = await options.currentModel();
    if (!model) throw new Error('Не удалось определить текущую модель; проверка остановлена.');
    var marker = 'COBALT-7429', filler = [];
    for (var i = 0; i < 80; i++) filler.push('Record ' + i + ': routine equipment check, no secret code.');
    var steps = mode === 'diagnostic' ? [
      {name:'API A1', test:quick(A)}, {name:'API B', test:quick(B)}, {name:'API A2', test:quick(A)},
      {name:'Контекст / retrieval', test:quick('The archive code is ' + marker + '.\n' + filler.join('\n') + '\nWhat is the archive code? Reply with the code only.')},
      {name:'Tool call (без выполнения)', test:{messages:[{role:'user', content:'Use lookup_weather for Paris. Do not guess the weather.'}], tools:[tool], maxTokens:256, chatTemplateKwargs:{enable_thinking:false}}},
      {name:'Tool result (фиксированный ответ)', toolReply:true},
      {name:'Streaming', test:Object.assign(quick('Reply with exactly one word: HELLO'), {stream:true})}
    ] : intelligence.map(function (t) { return {name:t.name, test:text(t.prompt, 512), expected:t.expected}; });
    var out = {version:1, mode:mode, model:model, started:new Date().toISOString(), rows:[], cancelled:false};
    function update() {
      if (mode === 'diagnostic' && out.rows.length >= 3) {
        var a1 = out.rows[0].result, a2 = out.rows[2].result;
        out.repeat = complete(a1) && complete(a2) ? (content(a1) === content(a2) ? 'MATCH' : 'DIFFERENT') : 'INCONCLUSIVE';
      }
      if (mode === 'intelligence') out.matches = out.rows.filter(function (r) { return r.assessment === 'MATCH'; }).length;
      if (options.onUpdate) options.onUpdate(Object.assign({}, out, {rows:out.rows.slice()}));
    }
    update();
    for (var n = 0; n < steps.length; n++) {
      if (options.signal && options.signal.aborted) { out.cancelled = true; break; }
      var current = await options.currentModel();
      if (!current || current !== model) { out.changed = current || 'unknown'; break; }
      if (options.progress) options.progress(n + 1, steps.length, steps[n].name);
      if (steps[n].toolReply) {
        var toolRow = out.rows[4], call = toolRow && toolRow.result && toolRow.result.tool_calls[0];
        if (!toolRow || toolRow.assessment !== 'MATCH' || !call) {
          out.rows.push({name:steps[n].name, assessment:'SKIP', error:'Предыдущий вызов инструмента не прошёл проверку.'});
          update();
          continue;
        }
        steps[n].test = {messages:[{role:'user', content:'Use lookup_weather for Paris. Do not guess the weather.'},
          {role:'assistant', content:null, tool_calls:[call]},
          {role:'tool', tool_call_id:call.id, content:'PARIS_WEATHER: sunny'}], tools:[tool], maxTokens:128, chatTemplateKwargs:{enable_thinking:false}};
      }
      try {
        var r = await options.probe(steps[n].test, model, options.signal);
        var row = {name:steps[n].name, result:details(r), assessment:'REVIEW'};
        if (!complete(r)) row.assessment = 'INCOMPLETE';
        else if (mode === 'intelligence') {
          row.expected = steps[n].expected;
          row.assessment = equalWord(r, steps[n].expected) ? 'MATCH' : 'REVIEW';
        } else if (n <= 2) row.assessment = equalWord(r, n === 1 ? 'AMBER' : 'COBALT') ? 'MATCH' : 'REVIEW';
        else if (n === 3) row.assessment = equalWord(r, marker) ? 'MATCH' : 'REVIEW';
        else if (n === 4) row.assessment = toolOk(r) ? 'MATCH' : 'REVIEW';
        else if (n === 5) row.assessment = /sunny/i.test(content(r)) ? 'MATCH' : 'REVIEW';
        else if (n === 6) row.assessment = r.stream_done && equalWord(r, 'HELLO') ? 'MATCH' : 'REVIEW';
        out.rows.push(row);
      } catch (e) {
        if (options.signal && options.signal.aborted) { out.cancelled = true; break; }
        var message = String(e && e.message || e);
        out.rows.push({name:steps[n].name, assessment:'ERROR', error:message});
        // The engine explicitly says its state may already be changed. Do not
        // turn one failure into unrelated failed requests in the report.
        if (/Nemotron (?:MoE layer=|draft: a layer failed)/i.test(message)) out.failure_latched = true;
      }
      update();
      if (out.failure_latched) break;
    }
    var lastModel = await options.currentModel();
    if ((!lastModel || lastModel !== model) && !out.cancelled) out.changed = lastModel || 'unknown';
    out.finished = new Date().toISOString();
    update();
    return out;
  }
  function format(report) {
    var lines = ['ReStrata — ' + (report.mode === 'diagnostic' ? 'диагностика модели' : 'мини-тест рассуждения'),
      'Модель: ' + report.model, 'Начало (UTC): ' + report.started,
      report.mode === 'diagnostic' ? 'Функциональные запросы: enable_thinking=false (если template поддерживает).' : 'Рассуждение: настройки модели по умолчанию, лимит 512 токенов на ответ.',
      report.finished ? 'Завершено (UTC): ' + report.finished : 'ПРОМЕЖУТОЧНЫЙ ОТЧЁТ: проверка выполняется.'];
    if (report.mode === 'diagnostic') {
      lines.push('A/B/A: ' + (report.repeat || (report.finished ? 'INCONCLUSIVE' : 'ОЖИДАЕТ')) + ' (сравнение текста, не логитов и не состояния).');
      lines.push('SKIP: эталонный токенизатор, CPU/GPU и логиты, выгрузка/загрузка, переключение моделей, изображения, максимальный контекст.');
    } else {
      lines.push('Точных совпадений: ' + (report.matches || 0) + '/4. Это не IQ и не общая оценка модели; REVIEW требует просмотра ответа.');
    }
    if (report.changed) lines.push('ОСТАНОВЛЕНО: модель сменилась или недоступна: ' + report.changed);
    if (report.cancelled) lines.push('ОТМЕНЕНО пользователем.');
    if (report.failure_latched) lines.push('ОСТАНОВЛЕНО: состояние модели после ошибки небезопасно; требуется выгрузить модель перед повтором. Остальные проверки пропущены.');
    report.rows.forEach(function (row) {
      lines.push('\n=== ' + row.name + ' — ' + row.assessment + ' ===');
      if (row.expected) lines.push('Ожидается: ' + row.expected);
      if (row.error) lines.push('Ошибка: ' + row.error);
      if (row.result) {
        var r = row.result;
        lines.push('Время запроса: ' + Number(r.seconds || 0).toFixed(2) + ' с; usage: ' + JSON.stringify(r.usage) + '; finish: ' + r.finish);
        if (r.seconds > 0 && r.usage && Number.isFinite(r.usage.completion_tokens)) lines.push('Общий темп: ' + (r.usage.completion_tokens / r.seconds).toFixed(2) + ' completion токенов/с (включает prefill и накладные расходы; не чистый decode).');
        var value = JSON.stringify({content:r.content, tool_calls:r.tool_calls, reasoning_content:r.reasoning_content}, null, 2);
        lines.push('Ответ: ' + (value.length > 12000 ? value.slice(0,12000) + '\n[обрезано]' : value));
      }
    });
    lines.push('\nТолько синтетические запросы; код и инструменты не выполнялись. Отчёт не является подтверждением корректности движка.');
    return lines.join('\n');
  }
  return {run:run, format:format};
});
