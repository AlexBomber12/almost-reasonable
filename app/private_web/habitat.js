(() => {
  const root = document.querySelector('#habitat');
  if (!root) return;
  const $ = id => document.getElementById(id);
  const owner = root.dataset.mode === 'owner';
  const editor = root.querySelector('textarea');
  const account = root.dataset.account;
  let selected = null, pending = null, generation = 0, timer, stopped, sending = false;
  const put = (parent, tag, text, cls = '') => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    parent.append(node);
    return node;
  };
  const labels = {
    queued:'В очереди', running:'Готовится ответ', unknown:'Результат не подтверждён. Повтор может создать второй запрос.',
    no_action:'Агент решил не отвечать', budget_blocked:'Недостаточно бюджета', operation_limit:'Достигнут предел пилота',
    stopped:'Работа остановлена', timeout:'Истекло время ожидания', invalid_output:'Ответ не прошёл проверку',
    context_full:'Обязательная история не поместилась', decided:'Решение сохранено', failed:'Ошибка обработки',
    research:'Вопрос для исследования', draft:'Черновик', reply:'Ответ'
  };
  const date = value => value ? new Date(value).toLocaleString('ru-RU') : '—';
  function invalidate() {
    generation++;
    clearTimeout(timer);
    root.replaceChildren();
    location.replace('/login');
  }
  async function request(url, data) {
    const response = await fetch(url, {
      method:data ? 'POST' : 'GET', cache:'no-store', credentials:'same-origin',
      headers:{'X-Chat-Account':account, 'X-CSRF-Token':root.dataset.csrf,'Content-Type':'application/json'},
      body:data ? JSON.stringify(data) : undefined,signal:AbortSignal.timeout(12000)
    });
    if ([401,403,409].includes(response.status)) invalidate();
    if (!response.ok) throw new Error('unavailable');
    return response.json();
  }
  function choose(post) {
    if (pending) return;
    selected = post;
    $('subject').hidden = !post;
    $('subject').querySelector('span').textContent = post ? (post.simulated?'Симуляция · ':'')+post.text : '';
    editor.focus();
  }
  function renderOwner(data) {
    const c = data.control;
    stopped = c.stopped;
    $('switch').textContent = stopped ? 'Возобновить' : 'Остановить';
    $('switch').classList.toggle('resume',stopped);
    $('metrics').replaceChildren();
    for (const [title,value] of [
      ['Управление',stopped ? 'Остановлено' : 'Запуск разрешён'],
      ['Последняя проверка', date(c.observed)],
      ['Следующая возможность',c.next_wake === null ? 'Пауза до события' : date(c.next_wake)],
      ['Последнее публичное решение', date(c.last_public)],
      ['Операции с бюджетом OpenAI', c.project_operations||0],
      ['Операции с лимитом вызовов', c.pilot_slots||0],
      ['Неизвестный исход', c.unknown||0],['Ошибки', c.failed||0],
      ['Отправка в Threads','Отключена'],
      ['В очереди',c.queued],['Архив профиля',c.inherited_posts],
      ['Последняя операция',labels[c.last_status] || c.last_status || '—']
    ]) {
      put($('metrics'),'dt',title);
      put($('metrics'),'dd',value);
    }
    for (const item of data.decisions) {
      const row = put($('feed'),'article','', 'record');
      put(row,'small',date(item.at)+' · '+(labels[item.action]||item.action));
      put(row,'div',item.text);
      put(row,'small','Основание в момент выбора');
      put(row,'div',item.reason);
      if (item.receipt) put(row,'small','Получено подтверждение симулятора');
      const more=put(row,'details','');
      put(more,'summary','Источники и изменения');
      for (const source of item.sources||[]) {
        put(more,'small',source.source||source.kind);
        put(more,'div',source.text);
      }
      for (const change of item.changes||[]) put(more,'p',change.text+' · версия '+change.revision);
    }
  }
  function renderChat(data) {
    $('posts').replaceChildren();
    $('memory').replaceChildren();
    for (const note of data.memory||[]) put($('memory'),'p',note.text+' · версия '+note.revision);
    if (!data.memory?.length) put($('memory'),'small','Личных записей пока нет.');
    if (!data.posts.length) put($('posts'),'small','В архиве пока нет записей.');
    for (const post of data.posts) {
      const button = put($('posts'),'button',(post.simulated?'Симуляция · ':'')+post.text);
      button.onclick = () => choose(post);
    }
    if (!data.turns.length) put($('feed'),'small','Начните разговор или выберите пост из архива.');
    for (const turn of data.turns) {
      const question=put($('feed'),'article','','mine');
      if (turn.post) put(question,'small','К записи «'+turn.post+'»');
      put(question,'div',turn.text);
      if (turn.answer) put($('feed'),'article',turn.answer);
      else put($('feed'),'small',labels[turn.status] || 'Ответ недоступен');
    }
    $('feed').scrollTop = $('feed').scrollHeight;
  }
  async function refresh(remaining=30) {
    if (sending) { if (root.hidden) timer=setTimeout(()=>refresh(),500); return; }
    clearTimeout(timer);
    const current = ++generation;
    try {
      const data = await request('/api/history');
      if (current !== generation || document.hidden) return;
      root.hidden=false;
      $('feed').replaceChildren();
      if (owner) renderOwner(data); else renderChat(data);
      $('notice').textContent = pending ? 'Проверьте доставку с прежним идентификатором.' : '';
      if (!owner && data.turns.some(t=>['queued','running'].includes(t.status))) {
        if (remaining > 0) timer = setTimeout(()=>refresh(remaining-1),2000);
        else $('notice').textContent = 'Ответ ещё не получен. Нажмите «Обновить» для проверки.';
      }
    } catch {
      if (current===generation && root.hidden && !document.hidden) return invalidate();
      if (current===generation) $('notice').textContent='Не удалось обновить данные.';
    }
  }
  async function mutate(data) {
    if (sending) return;
    sending=true;
    generation++;
    clearTimeout(timer);
    $('send').disabled=true;
    try {
      await request('/api/messages',data);
      if (!owner) {
        pending=null;
        editor.readOnly=false;
        editor.value='';
        $('send').textContent='Отправить';
        choose(null);
        if (data.action==='erase') $('consent').checked=false;
      }
    } catch {
      if (pending) $('send').textContent='Проверить отправку';
      $('notice').textContent='Действие не подтверждено. Обновите данные и повторите проверку.';
      return;
    } finally {sending=false; $('send').disabled=false;}
    refresh();
  }
  $('archive').hidden=owner;
  $('controls').hidden=!owner;
  $('compose').hidden=owner;
  if (owner) {
    $('title').textContent='Публичные решения';
    $('subtitle').textContent='Теневой режим. Намерение исследовать или опубликовать ещё не подтверждает действие.';
  }
  $('compose').onsubmit = event => {
    event.preventDefault();
    if (!editor.value.trim()) return;
    if (new TextEncoder().encode(editor.value).length>2048) {
      $('notice').textContent='Сократите сообщение до 2048 байт.';
      return;
    }
    pending ??= {action:'send',id:crypto.randomUUID(),post:selected?.id||null,text:editor.value,confirmed:true};
    editor.readOnly=true;
    mutate(pending);
  };
  $('subject').querySelector('button').onclick=()=>choose(null);
  $('switch').onclick=()=>{if (typeof stopped==='boolean') mutate({action:stopped?'resume':'stop'});};
  $('refresh').onclick=()=>refresh();
  $('erase').onclick=()=>{
    if (confirm('Удалить все ваши сообщения, ответы и память в этом пилоте? Восстановить их в чате будет невозможно.'))
      mutate({action:'erase',confirmed:true});
  };
  $('leave').onclick=async()=>{
    try {
      const response=await fetch('/logout',{method:'POST',headers:{'X-CSRF-Token':root.dataset.csrf}});
      if (response.ok) return invalidate();
    } catch {}
    $('notice').textContent='Выход не подтверждён.';
  };
  window.addEventListener('pageshow',()=>refresh());
  document.addEventListener('visibilitychange',()=>{
    if (document.hidden) {
      generation++;
      clearTimeout(timer);
      $('feed').replaceChildren();
      root.hidden=true;
    } else {
      refresh();
    }
  });
  refresh();
})();
