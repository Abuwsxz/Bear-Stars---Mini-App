'use strict';
// Раздел «База данных» в админ-панели: таблицы bot.db, только просмотр.
// Нажатие на строку с игроком открывает его карточку, где можно выдать звёзды или забанить.
(() => {
  const T = { users: 'Игроки', tasks: 'Выполнения', outs: 'Выводы', camps: 'Задания', promos: 'Промокоды', used: 'Активации', ref_log: 'Рефералы',
    event_log: 'Новый год', campaign_joins: 'Вступления', admin_log: 'Журнал', look: 'Оформление', meta: 'Служебное', notices: 'Уведомления', starts: 'Открытия ботов', proofs: 'Автопроверка' };
  const C = { id: 'ID', name: 'Имя', ref: 'Пригласил', balance: 'Баланс', banned: 'Бан', ref_paid: 'Друзей засчитано', joined: 'Пришёл', user: 'Игрок', user_id: 'Игрок',
    camp: 'Задание', chat: 'Канал', link: 'Ссылка', status: 'Статус', ts: 'Время', amount: 'Сумма', price: 'Цена', slots: 'Мест', active: 'Активно', code: 'Код', uses: 'Осталось',
    note: 'Комментарий', k: 'Ключ', v: 'Значение', friend: 'Друг', source: 'Откуда', action: 'Действие', detail: 'Подробно', kind: 'Тип', stars: 'Звёзды', flakes: 'Снежинки', day: 'День', done: 'Завершено',
    username: 'Username', first_name: 'Имя', joined_at: 'Время', text: 'Текст' };
  const V = { status: { done: 'Выполнено', hold: 'На проверке', cancel: 'Отменено', revoked: 'Отозвано', wait: 'Ждёт', paid: 'Выплачено', no: 'Отклонено' },
    banned: { 0: 'Нет', 1: 'Забанен' }, active: { 0: 'Нет', 1: 'Да' }, done: { 0: 'Нет', 1: 'Да' }, kind: { gift: 'Подарок', game: 'Игра', chest: 'Сундук', channel: 'Канал', chat: 'Чат', bot: 'Бот' } };
  const D = { open: false, table: 'users', q: '', page: 0, sort: '', dir: 'desc', names: [], ask: 0 };

  $('#adminStats').insertAdjacentHTML('afterend', `<div class="db-box"><button class="db-head" data-db="toggle" aria-expanded="false"><div class="db-ico"><u></u><u></u><u></u></div>
    <span><b>База данных</b><small id="dbInfo">Игроки, выводы, задания и всё остальное</small></span><em id="dbFold">Развернуть</em></button>
    <div class="db-body" id="dbBody" hidden><div class="chips" id="dbTabs"></div>
      <div class="db-find"><input id="dbQ" maxlength="64" placeholder="ID, имя или любой текст" autocomplete="off" enterkeyhint="search"><button class="btn" data-db="find">Найти</button></div>
      <div class="db-wrap" id="dbWrap"><div class="skel"></div></div>
      <div class="db-foot"><button class="btn tonal" data-db="prev">Назад</button><span id="dbCount"></span><button class="btn tonal" data-db="next">Дальше</button></div>
      <p class="admin-caption" id="dbPath"></p></div></div>`);
  // прежний короткий список заменён таблицей «Игроки»; карточка игрока остаётся ниже
  ['.admin-subtitle', '.admin-search', '#adminUsers'].forEach(s => { $('#admin ' + s).hidden = true; $('#admin ' + s).style.display = 'none'; });

  function cell(value, col, names) {
    if (value === null || value === '') return '<td class="none">—</td>';
    if (col.type === 'money') return `<td>${esc(money(value))} ★</td>`;
    if (col.type === 'time') return value ? `<td>${esc(time(value).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit' }))}</td>` : '<td class="none">—</td>';
    if (col.type === 'user') return `<td>${esc(value)}${names[value] && D.table !== 'users' || col.name === 'ref' && names[value] ? `<small>${esc(names[value])}</small>` : ''}</td>`;
    const text = String(V[col.name]?.[value] ?? value);
    return `<td${text.length > 40 ? ' class="long"' : ''}>${esc(text)}</td>`;
  }

  async function info() {
    const d = await api('/api/admin/db');
    D.names = d.tables;
    $('#dbInfo').textContent = `${d.tables.find(t => t.name === 'users')?.rows ?? 0} игроков · ${Math.max(1, Math.round(d.size / 1024))} КБ`;
    $('#dbPath').textContent = 'Файл на сервере: ' + d.path + '. Здесь только просмотр: изменить баланс или забанить можно в карточке игрока.';
    $('#dbTabs').innerHTML = D.names.map(t => `<button data-db="tab" data-table="${esc(t.name)}" class="${t.name === D.table ? 'on' : ''}">${esc(T[t.name] || t.name)}<small>${esc(t.rows)}</small></button>`).join('');
  }

  async function show() {
    const ask = ++D.ask;
    const d = await api(`/api/admin/db/${D.table}?` + new URLSearchParams({ q: D.q, page: D.page, sort: D.sort, dir: D.dir }));
    if (ask !== D.ask) return;                          // пока грузилось, выбрали другую таблицу
    if (D.page >= d.pages) { D.page = d.pages - 1; return show(); }
    const key = d.columns.findIndex(c => c.type === 'user' && c.name !== 'ref');
    $('#dbWrap').innerHTML = d.rows.length ? '<table><thead><tr>' + d.columns.map(c => `<th data-db-sort="${esc(c.name)}" class="${c.name === D.sort ? 'on' : ''}">${esc(C[c.name] || c.name)}${c.name === D.sort ? (D.dir === 'asc' ? ' ↑' : ' ↓') : ''}</th>`).join('') + '</tr></thead><tbody>'
      + d.rows.map(r => `<tr${key >= 0 && d.names[r[key]] != null ? ` data-db-user="${esc(r[key])}"` : ''}>` + r.map((v, i) => cell(v, d.columns[i], d.names)).join('') + '</tr>').join('') + '</tbody></table>'
      : `<div class="empty">${D.q ? 'Ничего не найдено' : 'Здесь пока пусто'}</div>`;
    $('#dbCount').textContent = `Записей: ${d.total} · стр. ${d.page + 1} из ${d.pages}`;
    $('[data-db="prev"]').disabled = d.page === 0;
    $('[data-db="next"]').disabled = d.page + 1 >= d.pages;
  }
  const top = () => { $('#dbWrap').scrollTop = 0; };
  const find = () => { D.q = $('#dbQ').value.trim(); D.page = 0; return show().then(top); };

  const jobs = {
    async toggle() {
      D.open = !D.open;
      $('#dbBody').hidden = !D.open;
      $('#dbFold').textContent = D.open ? 'Свернуть' : 'Развернуть';
      $('.db-head').setAttribute('aria-expanded', D.open);
      if (!D.open) return;
      await Promise.all([info(), show()]);
      $('.db-box').scrollIntoView({ behavior: 'smooth', block: 'start' });
    },
    async tab(b) {
      Object.assign(D, { table: b.dataset.table, q: '', page: 0, sort: '', dir: 'desc' });
      $('#dbQ').value = '';
      $$('#dbTabs button').forEach(x => x.classList.toggle('on', x === b));
      await show();
      $('#dbWrap').scrollTo(0, 0);
    },
    find,
    async prev() { D.page--; await show(); top(); },
    async next() { D.page++; await show(); top(); }
  };
  // act() в конце снова включает кнопку, поэтому границы страниц выставляем после него
  const limits = () => { const m = $('#dbCount').textContent.match(/стр\. (\d+) из (\d+)/); if (m) { $('[data-db="prev"]').disabled = m[1] === '1'; $('[data-db="next"]').disabled = m[1] === m[2]; } };

  document.addEventListener('click', e => {
    const b = e.target.closest('[data-db]');
    if (b && !b.disabled) return act(b, () => jobs[b.dataset.db](b)).then(limits);
    const th = e.target.closest('[data-db-sort]');
    if (th) {
      const c = th.dataset.dbSort;
      D.dir = D.sort === c && D.dir === 'desc' ? 'asc' : 'desc';
      D.sort = c; D.page = 0;
      return show().catch(err => toast(err.message));
    }
    const tr = e.target.closest('[data-db-user]');
    if (tr && !String(getSelection())) loadAdminUser(tr.dataset.dbUser).then(() => $('#adminUserDetail').scrollIntoView({ behavior: 'smooth', block: 'center' })).catch(err => toast(err.message));
  });
  $('#dbQ').addEventListener('keydown', e => { if (e.key === 'Enter') { e.target.blur(); find().catch(err => toast(err.message)); } });

  // app.js зовёт эту функцию после выдачи и бана: вместо старого списка обновляем таблицу
  loadAdminUsers = async () => { await Promise.all([...(D.open ? [info(), show()] : []), ...(R.open ? [R.user ? card() : list2()] : [])]); };

  // ---------- рефералы ----------
  const R = { open: false, q: '', page: 0, sort: 'invited', user: 0, asked: null };
  $('.db-box').insertAdjacentHTML('afterend', `<div class="db-box" id="refBox"><button class="db-head" data-ref="toggle" aria-expanded="false"><div class="db-ico"><i>group</i></div>
    <span><b>Рефералы</b><small id="refInfo">Кто сколько друзей привёл</small></span><em id="refFold">Развернуть</em></button>
    <div class="db-body" id="refBody" hidden></div></div>`);
  const body = $('#refBody');

  async function list2() {
    const d = await api('/api/admin/refs?' + new URLSearchParams({ q: R.q, page: R.page, sort: R.sort }));
    if (R.page >= d.pages) { R.page = d.pages - 1; return list2(); }
    R.user = 0;
    $('#refInfo').textContent = `Приглашено игроков: ${d.linked}`;
    body.innerHTML = `<div class="db-find"><input id="refQ" maxlength="64" placeholder="ID или имя любого игрока" autocomplete="off" enterkeyhint="search" value="${esc(R.q)}"><button class="btn" data-ref="find">Найти</button></div>
      <div class="chips"><button data-ref="sort" data-sort="invited" class="${R.sort === 'invited' ? 'on' : ''}">По приглашённым</button><button data-ref="sort" data-sort="counted" class="${R.sort === 'counted' ? 'on' : ''}">По засчитанным</button></div>`
      + (d.items.length ? d.items.map(x => `<button class="ref-row" data-ref="open" data-uid="${esc(x.id)}"><span><b>${esc(x.name)}</b><small>${esc(x.id)}${x.banned ? ' · забанен' : ''}</small></span><u><b>${esc(x.invited)}</b>привёл</u><u><b>${esc(x.counted)}</b>засчитано</u><u><b>${esc(money(x.earned))}</b>★</u></button>`).join('')
        : `<div class="empty">${R.q ? 'Игрок не найден' : 'Пока никто никого не пригласил'}</div>`)
      + (d.pages > 1 ? `<div class="db-foot"><button class="btn tonal" data-ref="prev" ${R.page ? '' : 'disabled'}>Назад</button><span>стр. ${R.page + 1} из ${d.pages}</span><button class="btn tonal" data-ref="next" ${R.page + 1 < d.pages ? '' : 'disabled'}>Дальше</button></div>` : '');
  }

  function draw(d) {
    const keep = $('#refMoney') ? $('#refMoney').checked : true;
    R.asked = null;
    body.innerHTML = `<div class="ref-top"><button class="btn tonal" data-ref="back">← К списку</button></div>
      <h3>${esc(d.name)}</h3><p class="admin-caption">ID ${esc(d.id)} · баланс ${esc(money(d.balance))} ★<br>${d.inviter ? `Его пригласил: ${esc(d.inviter.name || 'Без имени')} (${esc(d.inviter.id)})` : 'Пришёл сам, без приглашения'}</p>
      <div class="ref-sum"><u><b>${esc(d.invited)}</b>привёл</u><u><b>${esc(d.counted)}</b>засчитано</u><u><b>${esc(money(d.earned))}</b>★ за друзей</u></div>
      <label class="ref-money"><input type="checkbox" id="refMoney" ${keep ? 'checked' : ''}><span>Вместе с зачётом менять баланс на ${esc(money(d.reward))} ★</span></label>
      <div class="db-find"><input id="refAdd" inputmode="numeric" maxlength="18" placeholder="Telegram ID друга" autocomplete="off"><button class="btn" data-ref="link">Добавить</button></div>`
      + (d.friends.length ? d.friends.map(f => `<div class="ref-friend"><div><b>${esc(f.name)}</b><small>${esc(f.id)} · заданий ${esc(f.tasks)} из ${esc(d.tasks_needed)}${f.banned ? ' · забанен' : ''}</small><small class="${f.counted ? 'yes' : ''}">${f.counted ? 'Засчитан' : f.removed ? 'Снят с зачёта' : 'Ещё не засчитан'}</small></div>
          <button class="btn ${f.counted ? 'tonal' : ''}" data-ref="${f.counted ? 'uncount' : 'count'}" data-uid="${esc(f.id)}">${f.counted ? 'Снять' : 'Засчитать'}</button><button class="btn tonal" data-ref="unlink" data-uid="${esc(f.id)}">Отвязать</button></div>`).join('')
        : '<div class="empty">Друзей пока нет</div>');
  }
  const card = async () => draw(await api('/api/admin/refs/' + R.user));
  const DONE2 = { link: 'Друг добавлен', unlink: 'Друг отвязан', count: 'Друг засчитан', uncount: 'Снят с зачёта' };
  const change = async (action, friend) => {
    draw(await api('/api/admin/refs/' + R.user, { action, friend, money: $('#refMoney').checked }));
    haptic('success');
    toast(DONE2[action]);
    if (D.open) await show();
  };
  // первое нажатие спрашивает, второе выполняет
  const sure = b => {
    if (R.asked === b) return true;
    if (R.asked) R.asked.textContent = R.asked.dataset.old;
    R.asked = b; b.dataset.old = b.textContent; b.textContent = 'Точно?';
    setTimeout(() => { if (R.asked === b) { b.textContent = b.dataset.old; R.asked = null; } }, 4000);
    return false;
  };
  const refFind = () => { R.q = $('#refQ').value.trim(); R.page = 0; return list2(); };
  const refJobs = {
    async toggle(b) {
      R.open = !R.open;
      body.hidden = !R.open;
      $('#refFold').textContent = R.open ? 'Свернуть' : 'Развернуть';
      b.setAttribute('aria-expanded', R.open);
      if (!R.open) return;
      body.innerHTML = '<div class="skel"></div>';
      await (R.user ? card() : list2());
      $('#refBox').scrollIntoView({ behavior: 'smooth', block: 'start' });
    },
    find: refFind,
    async sort(b) { R.sort = b.dataset.sort; R.page = 0; await list2(); },
    async prev() { R.page--; await list2(); },
    async next() { R.page++; await list2(); },
    async open(b) { R.user = b.dataset.uid; await card(); $('#refBox').scrollIntoView({ behavior: 'smooth', block: 'start' }); },
    back: list2,
    async link() {
      const id = $('#refAdd').value.trim();
      if (!/^\d{1,18}$/.test(id)) throw new Error('Введи Telegram ID друга цифрами');
      await change('link', id);
    },
    count: b => change('count', b.dataset.uid),
    async uncount(b) { if (sure(b)) await change('uncount', b.dataset.uid); },
    async unlink(b) { if (sure(b)) await change('unlink', b.dataset.uid); }
  };
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-ref]');
    if (b && !b.disabled) act(b, () => refJobs[b.dataset.ref](b));
  });
  document.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.id === 'refQ') { e.target.blur(); refFind().catch(err => toast(err.message)); } });
})();
