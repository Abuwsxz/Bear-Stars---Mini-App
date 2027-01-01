'use strict';
const tg = window.Telegram?.WebApp;
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const root = document.documentElement;
const KEYS = ['me', 'tasks', 'transactions', 'withdrawals', 'referrals'];
const DONE = ['completed', 'done', 'credited', 'rewarded', 'paid'];
const WAIT = ['pending', 'hold', 'holding', 'review', 'pending_review', 'verification', 'waiting'];
const S = { err: {}, amount: null, filter: 'all' };

const esc = v => String(v ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const has = v => v != null && v !== '' && !isNaN(v);
const money = v => has(v) ? Number(v).toLocaleString('ru-RU', { maximumFractionDigits: 2 }) : '—';
const time = v => new Date(typeof v === 'number' && v < 1e12 ? v * 1000 : v);
const date = v => !v ? '' : isNaN(time(v)) ? String(v) : time(v).toLocaleString('ru-RU', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
const low = v => String(v ?? '').toLowerCase();
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch {} }
};
const haptic = type => tg?.HapticFeedback?.notificationOccurred?.(type);

const apiUrl = path => (window.BEAR_STARS_API || '') + path;

const sleep = ms => new Promise(r => setTimeout(r, ms));
const OFFLINE = 'Нет связи с сервером. Проверь интернет и попробуй ещё раз.';

function net(text) {
  const el = $('#net');
  if (!el) return;
  el.textContent = text || '';
  el.classList.toggle('show', !!text);
}

// Адрес туннеля меняется при перезапуске сервера. Перечитываем config.js мимо кэша.
let configAt = 0;
async function refreshConfig() {
  if (Date.now() - configAt < 5000) return false;
  configAt = Date.now();
  try {
    const text = await (await fetch('config.js?t=' + Date.now(), { cache: 'no-store' })).text();
    const url = (text.match(/BEAR_STARS_API\s*=\s*["']([^"']+)["']/) || [])[1];
    if (url && url !== window.BEAR_STARS_API) { window.BEAR_STARS_API = url; return true; }
  } catch {}
  return false;
}

async function request(path, body) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 20000);
  try {
    return await fetch(apiUrl(path), {
      method: body ? 'POST' : 'GET',
      headers: { 'X-Telegram-Init-Data': tg.initData, ...(body && { 'Content-Type': 'application/json' }) },
      body: body && JSON.stringify(body),
      cache: 'no-store',
      signal: ctrl.signal
    });
  } finally { clearTimeout(timer); }
}

// Ответы туннеля Cloudflare, когда сервер на телефоне недоступен или перегружен
const TEMPORARY = [502, 503, 504, 520, 521, 522, 523, 524, 530];

async function api(path, body) {
  if (!tg?.initData) throw new Error('Открой приложение через Telegram-бота.');
  // GET безопасно повторять (3 попытки). POST не повторяем, кроме случая,
  // когда сменился адрес сервера: тогда запрос точно не дошёл.
  const tries = body ? 1 : 3;
  let res = null, lastError = null, changed = 0;
  for (let i = 0; i < tries; i++) {
    try {
      res = await request(path, body);
      if (!TEMPORARY.includes(res.status)) break;
    } catch (e) {
      lastError = e;
      res = null;
      if (e.name !== 'AbortError' && changed < 1 && await refreshConfig()) { changed++; i--; continue; }
    }
    if (i < tries - 1) { net('Соединение нестабильно, пробуем ещё раз…'); await sleep(800 * (i + 1)); }
  }
  net('');
  if (!res) throw new Error(lastError?.name === 'AbortError' ? 'Сервер долго не отвечает. Попробуй ещё раз.' : OFFLINE);

  const raw = await res.text();
  let data = null;
  try { data = raw ? JSON.parse(raw) : null; } catch {}

  if (!res.ok || !data) {
    if (TEMPORARY.includes(res.status)) throw new Error('Сервер временно недоступен. Попробуй через минуту.');
    const message = data && typeof data === 'object'
      ? data.detail || data.error || data.message
      : raw.length < 300 ? raw : '';
    throw new Error(message || `Ошибка сервера (${res.status})`);
  }
  return data;
}

let loading = null, loadedAt = 0, firstLoad = true;
function load() {
  if (loading) return loading;                           // не запускаем пять запросов дважды
  loading = (async () => {
    const results = await Promise.allSettled(KEYS.map(k => api('/api/' + k)));
    const errors = new Set();
    results.forEach((r, i) => {
      const k = KEYS[i];
      if (r.status === 'fulfilled') { S[k] = r.value; delete S.err[k]; }
      else if (!S[k]) S.err[k] = r.reason.message;        // старые данные не стираем из-за сбоя сети
      else errors.add(r.reason.message);
    });
    if (errors.size) toast([...errors][0]);
    loadedAt = Date.now();
    render();
    if (firstLoad) { firstLoad = false; hideSplash(); }
  })().finally(() => { loading = null; });
  return loading;
}

function hideSplash() {
  const fonts = document.fonts?.ready || Promise.resolve();
  Promise.race([fonts, sleep(1500)]).then(() => requestAnimationFrame(() => {
    $('#splash').classList.add('off');
    setTimeout(() => $('.page.first')?.classList.remove('first'), 400);
  }));
}

function list(key, view, empty, filter = () => true, limit) {
  const fail = text => `<div class="empty">${esc(text)}<button class="btn tonal" data-retry>Повторить</button></div>`;
  if (S.err[key]) return fail(S.err[key]);
  if (!S[key]) return '<div class="skel"></div><div class="skel"></div>';
  if (!Array.isArray(S[key].items)) return fail('Сервер не вернул поле items.');
  const items = S[key].items.filter(filter).slice(0, limit);
  return items.length ? items.map(view).join('') : `<div class="empty">${empty}</div>`;
}

const row = (icon, title, sub, end = '') =>
  `<div class="item"><i>${icon}</i><div><b>${esc(title)}</b><small>${esc(sub)}</small></div><span>${esc(end)}</span></div>`;

const txView = x => {
  const up = Number(x.amount) >= 0;
  return row(up ? 'south_west' : 'north_east', x.title || x.type || 'Операция', date(x.created_at) || x.description,
    has(x.amount) ? (up ? '+' : '') + money(x.amount) : '—');
};

const kind = t => {
  const s = `${t.type || ''} ${t.category || ''}`;
  return /bot|бот/i.test(s) ? 'bot' : /channel|subscri|канал|подпис/i.test(s) ? 'channel' : 'other';
};
const status = t => low(t.status || t.user_status);

function taskView(t) {
  const k = kind(t), st = status(t), done = DONE.includes(st), wait = WAIT.includes(st);
  const icon = done ? 'check_circle' : wait ? 'schedule' : k === 'bot' ? 'smart_toy' : 'campaign';
  const type = k === 'bot' ? 'Бот' : k === 'channel' ? 'Канал' : t.category || 'Задание';
  const label = t.status_label || (done ? 'Выполнено' : wait ? 'На проверке' : st === 'rejected' ? 'Отклонено' : 'Доступно');
  const id = esc(encodeURIComponent(t.id));
  let holdInfo = '';
  if (wait) {
    holdInfo = `<p>${t.auto ? 'Ждём подтверждения от бота. Это может занять до 24 часов, бот Bear Stars напишет.' : k === 'bot'
      ? 'Проверяет администратор. Награда начисляется после одобрения.'
      : 'Подписка проверяется. Обычно это занимает пару секунд.'}</p>`;
  }
  // Bot tasks are reviewed through the bot/admin flow; the WebApp check endpoint is for channel subscriptions.
  const buttons = done ? '' : `<div class="row">${wait ? '' : `<button class="btn" data-start="${id}">${esc(t.button_text || 'Открыть')}</button>`}${k === 'bot' && !t.auto || k === 'bot' && wait ? '' : `<button class="btn tonal" data-check="${id}">Проверить</button>`}</div>`;
  return `<article class="task ${k} ${done ? 'done' : wait ? 'wait' : ''}"><div class="item"><i>${icon}</i><div><b>${esc(t.title)}</b><small>${esc(type)}, ${esc(label.toLowerCase())}</small></div><span class="reward">${has(t.reward) ? '+' + money(t.reward) : '—'} <em class="star" role="img" aria-label="Stars"></em></span></div><p style="white-space:pre-line">${esc(t.description)}</p>${holdInfo}${buttons}</article>`;
}

function setNum(el, value) {
  if (!has(value)) { el.textContent = '—'; delete el.dataset.v; return; }
  el.parentElement.style.setProperty('--n', money(value).length);
  const to = Number(value), from = has(el.dataset.v) ? Number(el.dataset.v) : to, start = performance.now();
  el.dataset.v = to;
  if (firstLoad || from === to) { el.textContent = money(to); return; }
  const frame = now => {
    const p = Math.max(0, Math.min(1, (now - start) / 600));
    el.textContent = money(p < 1 ? Math.round((from + (to - from) * (1 - (1 - p) ** 3)) * 100) / 100 : to);
    if (p < 1) requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
}

function renderWallet() {
  const balance = S.me?.balance;
  const pending = (S.withdrawals?.items || []).some(w => WAIT.includes(low(w.status)));
  const ok = v => !pending && !!S.withdrawals && has(balance) && Number(balance) >= (v === 'all' ? 1000 : v);
  if (S.amount && !ok(S.amount)) S.amount = null;
  $('#amounts').innerHTML = [25, 50, 100, 250, 500, 750, 'all'].map(v =>
    `<button data-amount="${v}" class="${S.amount === v ? 'on' : ''}" ${ok(v) ? '' : 'disabled'}>${v === 'all' ? 'Весь баланс (от 1000)' : v}</button>`).join('');
  const b = $('#withdraw');
  b.disabled = !S.amount;
  b.textContent = pending ? 'Заявка уже на рассмотрении' : !S.amount ? 'Выбери сумму' : S.amount === 'all' ? 'Вывести весь баланс' : `Вывести ${S.amount} Stars`;
}

// Перерисовываем только открытый экран. Остальные помечаем и обновляем, когда их откроют.
const stale = new Set();
function put(sel, html) {
  const el = $(sel);
  if (el.html === html) return;                         // ничего не изменилось: страницу не трогаем
  el.html = html;
  el.innerHTML = html;
}
const person = () => S.me?.user || tg?.initDataUnsafe?.user || {};
const VIEWS = {
  home() {
    const user = person();
    $('#hello').textContent = user.first_name ? `Привет, ${user.first_name}!` : 'Привет!';
    put('#recent', list('transactions', txView, 'Операций пока нет.', undefined, 3));
  },
  tasks() {
    put('#taskList', list('tasks', taskView, 'Здесь пока нет заданий.', t =>
      S.filter === 'all' || (S.filter === 'done' ? DONE.includes(status(t)) : kind(t) === S.filter && !DONE.includes(status(t)))));
  },
  wallet() {
    put('#txList', list('transactions', txView, 'Здесь появятся начисления и выводы.'));
    put('#wdList', list('withdrawals', w => row('north_east', `${money(w.amount)} Stars`, date(w.created_at), w.status_label || w.status || '—'), 'Заявок пока нет.'));
    renderWallet();
  },
  referrals() {
    const ref = S.referrals || {}, me = S.me || {};
    $('#link').textContent = ref.referral_link || ref.message || S.err.referrals || 'Ссылка пока недоступна';
    $('#refNote').textContent = ref.reward ? `+${money(ref.reward)} Stars за друга, который выполнит ${ref.tasks_needed} задания` : '';
    $('#refTotal').textContent = money(ref.total_invited ?? me.referrals_count);
    $('#refQual').textContent = money(ref.referrals_qualified ?? me.referrals_qualified);
    put('#refList', list('referrals', r => row('person', r.first_name || 'Пользователь', r.status_label || r.status || 'Статус не передан'), 'Отправь ссылку другу — он появится здесь.'));
  },
  profile() {
    const me = S.me || {}, user = person(), photo = tg?.initDataUnsafe?.user?.photo_url || user.photo_url;
    $('#name').textContent = user.first_name || 'Профиль';
    $('#uname').textContent = user.username ? '@' + user.username : 'Username не указан';
    $('#uid').textContent = user.id ?? '—';
    $('#ustatus').textContent = me.status_label || me.status || '—';
    put('#avatar', photo ? `<img src="${esc(photo)}" alt="">` : esc((user.first_name || '?')[0]));
    $('#adminEntry').hidden = me.is_admin !== true;
  }
};
function view(id) {
  if (!stale.delete(id)) return;
  $$('#' + id + ' [data-num]').forEach(el => setNum(el, S.me?.[el.dataset.num]));
  VIEWS[id]();
}
function render() {
  Object.keys(VIEWS).forEach(id => stale.add(id));
  view($('.page.on').id);
}

// ---------- графика: min, mid, max ----------
const GFX = { min: 'Минимум', mid: 'Средняя', max: 'Максимум' };
const GFX_ABOUT = { min: 'Без анимаций. Быстрее всего и бережёт батарею.', mid: 'Красиво и плавно. Подходит большинству телефонов.', max: 'Все украшения и эффекты. Для мощных телефонов.' };
$('#profile .card.row').insertAdjacentHTML('afterend', `<div class="card setting" id="gfx"><b>Графика</b><small></small><div class="seg">${Object.entries(GFX).map(([k, v]) => `<button data-gfx="${k}">${v}</button>`).join('')}</div></div>`);
function graphics(level) {
  if (level) root.dataset.gfx = level;
  const now = root.dataset.gfx;
  $$('#gfx [data-gfx]').forEach(b => { b.classList.toggle('on', b.dataset.gfx === now); b.setAttribute('aria-pressed', b.dataset.gfx === now); });
  $('#gfx small').textContent = GFX_ABOUT[now];
}
graphics();
// Если игрок сам не выбирал, а переходы несколько раз подряд идут рывками, снижаем на одну ступень.
let jank = 0;
function watch() {
  if (store.get('gfx') || root.dataset.gfx === 'min' || document.hidden || $('#tour')) return;
  let last = 0, slow = 0, n = 0;
  const f = t => {
    if (last && t - last > 45) slow++;
    last = t;
    if (++n < 14) return requestAnimationFrame(f);
    jank = slow >= 4 ? jank + 1 : 0;
    if (jank < 3 || document.hidden) return;
    jank = 0;
    graphics(root.dataset.gfx === 'max' ? 'mid' : 'min');
    store.set('gfxAuto', root.dataset.gfx);
    toast('Графика упрощена для плавности. Изменить: Профиль → Графика');
  };
  requestAnimationFrame(f);
}


// Комментарий к заданию «Бот»: свой текст или готовый вариант
function noteField(id,box,extra=''){
 return '<div id="'+box+'" style="min-width:0" '+extra+'><label for="'+id+'">Что должен сделать игрок</label><div class="chips" style="flex-wrap:wrap;overflow:visible;margin-left:0;margin-right:0;padding-left:0;padding-right:0" data-note-list></div><textarea id="'+id+'" rows="3" maxlength="300" placeholder="Выбери вариант выше или напиши свой"></textarea><label for="'+id+'Auto">Как проверять</label><select id="'+id+'Auto"><option value="">Игрок пересылает сообщение бота</option><option value="1">По сообщению мне в личку</option></select><label for="'+id+'Word">Слово в сообщении о выполнении (только для проверки по личке, можно пусто)</label><input id="'+id+'Word" maxlength="60" placeholder="выполнил задание" autocomplete="off"><p class="admin-caption" data-watch-off hidden>Вход в твой аккаунт не выполнен, проверка по личке не работает. В Termux: python ~/bearstars/login.py</p></div>';
}
function fillNotes(){
 $$('[data-watch-off]').forEach(el=>{el.hidden=S.watch!==false;});
 $$('[data-note-list]').forEach(el=>{el.innerHTML=(S.notes||[]).map(([title,text])=>'<button type="button" data-note-text="'+esc(text)+'">'+esc(title)+'</button>').join('');});
}
// Выключатель «5 заданий для реф-ссылки»
$('#adminStats').insertAdjacentHTML('afterend','<div class="card setting" id="refLimit" hidden><b>Реферальная ссылка</b><small></small><div class="seg" style="grid-template-columns:1fr 1fr"><button data-ref-limit="on"></button><button data-ref-limit="off">Сразу всем</button></div></div>');
function drawRefLimit(on,need){
 const box=$('#refLimit');if(typeof on!=='boolean')return;
 box.hidden=false;if(need)box.querySelector('[data-ref-limit="on"]').textContent='После '+need+' заданий';
 box.querySelector('small').textContent=on?'Ограничение включено: сначала задания, потом ссылка.':'Ограничение выключено: ссылка открыта каждому игроку.';
 box.querySelectorAll('button').forEach(b=>{const x=(b.dataset.refLimit==='on')===on;b.classList.toggle('on',x);b.setAttribute('aria-pressed',x);});
}
async function loadAdmin(){
 const s=await api('/api/admin/stats');
 drawRefLimit(s.ref_limit,s.ref_need);
 $('#adminStats').innerHTML=[['Пользователей',s.users],['Баланс пользователей',money(s.balance)+' Stars'],['Активных заданий',s.active_tasks],['Заявок на вывод',s.pending_withdrawals],['Сумма заявок',money(s.pending_amount)+' Stars'],['Выплачено',money(s.paid_amount)+' Stars']].map(([k,v])=>'<div><b>'+esc(v)+'</b>'+esc(k)+'</div>').join('');
 await loadAdminUsers($('#adminQuery').value.trim());
 await loadAdminManagement();
}
async function loadAdminUsers(q=''){
 const d=await api('/api/admin/users'+(q?'?q='+encodeURIComponent(q):''));
 $('#adminUsers').innerHTML=d.items.length?d.items.map(u=>'<button class="item admin-user" data-admin-user="'+esc(u.id)+'"><i>person</i><span><b>'+esc(u.name)+'</b><small>ID '+esc(u.id)+' · '+(u.banned?'Заблокирован':'Активен')+'</small></span><strong>'+esc(money(u.balance))+' ★</strong></button>').join(''):'<div class="empty">Пользователи не найдены.</div>';
}

async function loadAdminSupportContacts(){
 const d=await api('/api/admin/support');
 S.adminSupport=d.items;
 $('#adminSupportContacts').innerHTML=d.items.length?d.items.map(x=>'<article class="card admin-record"><div class="admin-support-head">'+(x.avatar_url?'<img src="'+esc(apiUrl(x.avatar_url))+'" alt="">':'<div class="admin-support-fallback">'+esc((x.name||'?').slice(0,1))+'</div>')+'<div><b>'+esc(x.name)+'</b><small>'+esc(x.role)+' · '+(x.username?'@'+esc(x.username):'username не указан')+'</small></div></div><p>'+esc(x.bio||'Описание не добавлено')+'</p><div class="admin-meta">ID '+esc(x.user_id)+' · '+(x.active?'Показывается':'Скрыт')+' · Порядок: '+esc(x.order)+'</div><div class="row"><button class="btn tonal" data-admin-edit-support="'+esc(x.id)+'">Изменить</button><button class="btn tonal" data-admin-delete-support="'+esc(x.id)+'">Удалить</button></div></article>').join(''):'<div class="empty">Контакты ещё не добавлены.</div>';
}

function clearSupportForm(){
 ['supportContactId','supportUserId','supportUserSearch','supportRole','supportBio'].forEach(id=>$('#'+id).value='');
 $('#supportUserResults').innerHTML='';
 $('#supportSelectedUser').textContent='Пользователь не выбран';
 $('#supportOrder').value='0';$('#supportActive').value='true';$('#supportFormTitle').textContent='Добавить контакт';
}

async function searchSupportUsers(){
 const q=$('#supportUserSearch').value.trim();
 if(!q){toast('Введи имя или Telegram ID');return;}
 const d=await api('/api/admin/users?q='+encodeURIComponent(q));
 window.supportUserResults=d.items;
 $('#supportUserResults').innerHTML=d.items.length?d.items.map(u=>'<button type="button" class="item admin-user" data-support-user="'+esc(u.id)+'"><i>person</i><span><b>'+esc(u.name)+'</b><small>Telegram ID '+esc(u.id)+'</small></span></button>').join(''):'<div class="empty">Зарегистрированный пользователь не найден.</div>';
}

async function loadAdminManagement(){
 const [camps,outs,promos,look]=await Promise.all([
  api('/api/admin/camps'),api('/api/admin/outs'),api('/api/admin/promos'),api('/api/admin/look')
 ]);
 S.camps=camps.items;S.notes=camps.notes||[];S.watch=camps.watch;fillNotes();
 $('#adminCamps').innerHTML=camps.items.length?camps.items.map(c=>'<article class="card admin-record"><div class="admin-record-head"><b>Задание #'+esc(c.id)+'</b><span class="admin-status '+(c.active?'active':'off')+'">'+(c.active?'Активно':'Отключено')+'</span></div><p>'+esc(c.link)+'</p><div class="admin-meta">Цена: '+money(c.price)+' Stars · Места: '+esc(c.used)+' / '+esc(c.slots)+' · Свободно: '+esc(c.free)+'</div>'+(c.note?'<p>Что сделать: '+esc(c.note)+'</p>':'')+(c.bot?'<p>Проверка: '+(c.auto?'по сообщению мне в личку'+(c.word?', слово «'+esc(c.word)+'»':''):'игрок пересылает сообщение')+'</p>':'')+(c.active&&c.bot?'<button class="btn tonal wide" data-camp-note="'+esc(c.id)+'" style="margin-bottom:8px">Комментарий и проверка</button>':'')+(c.active?'<button class="btn tonal wide" data-admin-stop-camp="'+esc(c.id)+'">Отключить задание</button>':'')+'</article>').join(''):'<div class="empty">Заданий пока нет.</div>';
 $('#adminOuts').innerHTML=outs.items.length?outs.items.map(o=>'<article class="card admin-record"><div class="admin-record-head"><b>Заявка #'+esc(o.id)+'</b><b>'+money(o.amount)+' Stars</b></div><p>'+esc(o.name)+' · ID '+esc(o.user)+'</p><div class="admin-meta">Заданий: '+esc(o.done)+' · Приглашено друзей: '+esc(o.friends)+'</div><div class="row"><button class="btn" data-admin-out="paid" data-oid="'+esc(o.id)+'">Выплачено</button><button class="btn tonal" data-admin-out="no" data-oid="'+esc(o.id)+'">Отклонить</button></div></article>').join(''):'<div class="empty">Ожидающих заявок нет.</div>';
 $('#adminPromos').innerHTML=promos.items.length?promos.items.map(p=>'<article class="item admin-promo"><i>redeem</i><div><b>'+esc(p.code)+'</b><small>'+money(p.amount)+' Stars · Осталось активаций: '+esc(p.uses)+'</small></div><button class="btn tonal admin-small" data-admin-delete-promo="'+encodeURIComponent(p.code)+'">Удалить</button></article>').join(''):'<div class="empty">Промокодов пока нет.</div>';
 const lookItems=look.items.filter(x=>!String(x.key).startsWith('support_contact_'));
 $('#adminLook').innerHTML=lookItems.length?lookItems.map(x=>'<div class="item"><i>palette</i><div><b>'+esc(x.key)+'</b><small>'+esc(x.key==='sticker'?'Стикер приветствия':'Премиум-эмодзи')+' · настройка сохранена</small></div></div>').join(''):'<div class="empty">Используются стандартные настройки оформления.</div>';
 await loadAdminSupportContacts();
}

async function loadAdminUser(uid){
 const u=await api('/api/admin/users/'+encodeURIComponent(uid));
 $('#adminUserDetail').innerHTML='<article class="card admin-detail"><h2>'+esc(u.name)+'</h2><p>Telegram ID: <b>'+esc(u.id)+'</b></p><p>Баланс: <b>'+esc(money(u.balance))+' Stars</b></p><p>Статус: <b>'+(u.banned?'Заблокирован':'Активен')+'</b></p><p>Выполнено заданий: '+esc(u.completed_tasks)+'</p><p>Заявок на вывод: '+esc(u.pending_withdrawals)+'</p><div class="admin-edit"><select id="adminBalanceAction"><option value="add">Начислить</option><option value="set">Установить баланс</option></select><input id="adminBalanceAmount" type="number" min="0" step="0.01" placeholder="Сумма в Stars"><button class="btn wide" data-admin-balance="'+esc(u.id)+'">Сохранить баланс</button></div><button class="btn tonal wide" data-admin-ban="'+(u.banned?'unban':'ban')+'" data-uid="'+esc(u.id)+'">'+(u.banned?'Разблокировать':'Заблокировать')+'</button></article>';
}

let toastTimer;
function toast(text) {
  const el = $('#toast');
  el.textContent = text;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 3000);
}

const backButton = () => tg?.BackButton?.[$('#sheet').open || !$('#home').classList.contains('on') ? 'show' : 'hide']();
function go(id) {
  $$('.page').forEach(p => p.classList.toggle('on', p.id === id));
  $$('nav button').forEach(b => b.classList.toggle('on', b.dataset.go === id));
  view(id);
  window.scrollTo(0, 0);
  watch();
  backButton();
}
function sheet(html) {
  const d = $('#sheet');
  d.innerHTML = html + '<form method="dialog"><button class="btn tonal wide">Закрыть</button></form>';
  d.showModal();
  backButton();
}

function paint() {
  const color = getComputedStyle(root).getPropertyValue('--s').trim();
  try { tg.setHeaderColor(color); tg.setBackgroundColor(color); } catch {}
  $$('.swatch').forEach(b => b.classList.toggle('on', b.dataset.h === (root.style.getPropertyValue('--h') || '255')));
}

async function act(button, job) {
  button.disabled = true;
  button.classList.add('busy');
  try { await job(); }
  catch (e) { haptic('error'); toast(e.message); }
  finally { button.disabled = false; button.classList.remove('busy'); }
}

const INFO = {
  rules: '<h2>Правила</h2><p>Выполняй задания честно. Накрутка, мультиаккаунты и обход проверок могут привести к блокировке.</p>'
};

document.addEventListener('click', e => {
  const b = e.target.closest('button');
  if (!b || b.disabled) return;
  tg?.HapticFeedback?.selectionChanged?.();
  const d = b.dataset;
  if(d.go){go(d.go);if(d.go==='admin')return act(b,loadAdmin);return;}
  if(d.refLimit)return act(b,async()=>{const r=await api('/api/admin/ref-limit',{on:d.refLimit==='on'});drawRefLimit(r.ref_limit);toast(r.message);});
  if(b.id==='adminSearch')return act(b,()=>loadAdminUsers($('#adminQuery').value.trim()));
  if(d.adminBalance)return act(b,async()=>{const amount=Number($('#adminBalanceAmount').value);if(!Number.isFinite(amount)||amount<0)throw new Error('Укажи корректную сумму.');await api('/api/admin/users/'+encodeURIComponent(d.adminBalance)+'/balance',{action:$('#adminBalanceAction').value,amount});toast('Баланс обновлён');await loadAdminUser(d.adminBalance);await loadAdmin();});
  if(d.adminBan)return act(b,async()=>{const banned=d.adminBan==='ban';await api('/api/admin/users/'+encodeURIComponent(b.dataset.uid)+'/ban',{banned});toast(banned?'Пользователь заблокирован':'Блокировка снята');await loadAdminUser(b.dataset.uid);await loadAdminUsers($('#adminQuery').value.trim());});

  if('adminCreateCamp' in d)return act(b,async()=>{
    const payload={kind:$('#campKind').value,link:$('#campLink').value.trim(),chat_id:$('#campChat').value.trim(),price:$('#campPrice').value,slots:$('#campSlots').value,note:$('#campKind').value==='bot'?$('#campNote').value.trim():'',auto:$('#campNoteAuto').value==='1',word:$('#campNoteWord').value.trim()};
    const r=await api('/api/admin/camps',payload);
    toast('Задание #'+r.id+' создано');
    $('#campLink').value='';$('#campChat').value='';$('#campPrice').value='';$('#campSlots').value='';$('#campNote').value='';$('#campNoteAuto').value='';$('#campNoteWord').value='';
    await loadAdminManagement();await loadAdmin();
  });
  if('noteText' in d){b.closest('[data-note-list]').parentElement.querySelector('textarea').value=d.noteText;return;}
  if(d.campNote){
    const c=(S.camps||[]).find(x=>String(x.id)===d.campNote);if(!c)return;
    sheet('<h2>Задание #'+esc(c.id)+'</h2><div class="admin-form">'+noteField('editNote','editNoteBox')+'</div><button class="btn wide" data-camp-note-save="'+esc(c.id)+'">Сохранить</button>');
    $('#editNote').value=c.note;$('#editNoteAuto').value=c.auto?'1':'';$('#editNoteWord').value=c.word||'';fillNotes();return;
  }
  if(d.campNoteSave)return act(b,async()=>{
    const r=await api('/api/admin/camps/'+encodeURIComponent(d.campNoteSave)+'/note',{note:$('#editNote').value.trim(),auto:$('#editNoteAuto').value==='1',word:$('#editNoteWord').value.trim()});
    $('#sheet').close();toast(r.message);await loadAdminManagement();
  });
  if(d.adminStopCamp)return act(b,async()=>{
    await api('/api/admin/camps/'+encodeURIComponent(d.adminStopCamp)+'/stop',{});
    toast('Задание отключено');await loadAdminManagement();await loadAdmin();
  });
  if(d.adminOut)return act(b,async()=>{
    await api('/api/admin/outs/'+encodeURIComponent(b.dataset.oid)+'/decide',{action:d.adminOut});
    toast(d.adminOut==='paid'?'Заявка отмечена выплаченной':'Заявка отклонена, сумма возвращена');
    await loadAdminManagement();await loadAdmin();
  });
  if('adminCreatePromo' in d)return act(b,async()=>{
    const payload={code:$('#promoAdminCode').value.trim().toUpperCase(),amount:$('#promoAdminAmount').value,uses:$('#promoAdminUses').value};
    await api('/api/admin/promos',payload);
    toast('Промокод создан');$('#promoAdminCode').value='';$('#promoAdminAmount').value='';$('#promoAdminUses').value='';
    await loadAdminManagement();
  });
  if(d.adminDeletePromo)return act(b,async()=>{
    const code=decodeURIComponent(d.adminDeletePromo);
    await api('/api/admin/promos/'+encodeURIComponent(code)+'/delete',{});
    toast('Промокод удалён');await loadAdminManagement();
  });
  if('adminSaveSupport' in d)return act(b,async()=>{
    const userId=$('#supportUserId').value;
    if(!userId)throw new Error('Сначала выбери зарегистрированного пользователя');
    const payload={id:$('#supportContactId').value||undefined,user_id:Number(userId),role:$('#supportRole').value.trim(),bio:$('#supportBio').value.trim(),order:$('#supportOrder').value,active:$('#supportActive').value==='true'};
    await api('/api/admin/support',payload);clearSupportForm();toast('Профиль сохранён');await loadAdminSupportContacts();
  });
  if('adminSearchSupportUser' in d)return act(b,searchSupportUsers);
  if(d.supportUser){
    const u=(window.supportUserResults||[]).find(x=>String(x.id)===String(d.supportUser));
    if(u){$('#supportUserId').value=u.id;$('#supportSelectedUser').textContent=u.name+' · ID '+u.id;$('#supportUserResults').innerHTML='';}
    return;
  }
  if('adminClearSupportForm' in d){clearSupportForm();return;}
  if(d.adminEditSupport){
    const x=(S.adminSupport||[]).find(v=>String(v.id)===String(d.adminEditSupport));if(!x)return;
    $('#supportContactId').value=x.id;$('#supportUserId').value=x.user_id;$('#supportSelectedUser').textContent=x.name+' · ID '+x.user_id;$('#supportUserSearch').value=x.name;$('#supportRole').value=x.role;$('#supportBio').value=x.bio||'';$('#supportOrder').value=x.order||0;$('#supportActive').value=String(x.active!==false);$('#supportFormTitle').textContent='Редактировать контакт';
    $('#supportRole').scrollIntoView({behavior:'smooth',block:'center'});return;
  }
  if(d.adminDeleteSupport)return sheet('<h2>Удалить контакт?</h2><p>Профиль исчезнет из раздела поддержки.</p><button class="btn wide" data-admin-delete-support-confirm="'+esc(d.adminDeleteSupport)+'">Удалить профиль</button>');
  if(d.adminDeleteSupportConfirm)return act(b,async()=>{await api('/api/admin/support/'+encodeURIComponent(d.adminDeleteSupportConfirm)+'/delete',{});$('#sheet').close();toast('Контакт удалён');await loadAdminSupportContacts();});
  if(d.adminRefresh)return act(b,loadAdminManagement);
  if('adminBroadcast' in d){
    const message=$('#adminBroadcastText').value.trim();
    if(!message)return toast('Напиши текст рассылки');
    return sheet('<h2>Подтверждение рассылки</h2><p class="admin-preview">'+esc(message)+'</p><p class="admin-caption">Сообщение будет отправлено всем незаблокированным пользователям.</p><button class="btn wide" data-admin-broadcast-confirm>Подтвердить отправку</button>');
  }
  if('adminBroadcastConfirm' in d)return act(b,async()=>{
    const message=$('#sheet .admin-preview')?.textContent||'';
    if(!message)throw new Error('Текст рассылки не найден');
    const r=await api('/api/admin/broadcast',{text:message});
    $('#sheet').close();$('#adminBroadcastText').value='';toast(r.message);
  });
  if('adminNotifyTasks' in d)return act(b,async()=>{
    const r=await api('/api/admin/notify-tasks',{});
    toast(r.message); 
  });
  if('adminBackup' in d)return act(b,async()=>{
    const res=await fetch((window.BEAR_STARS_API||'')+'/api/admin/backup',{headers:{'X-Telegram-Init-Data':tg.initData}});
    if(!res.ok){const message=await res.text();throw new Error(message||'Не удалось скачать резервную копию');}
    const blob=await res.blob();
    const url=URL.createObjectURL(blob);
    const a=document.createElement('a');a.href=url;a.download='bear-stars-backup.sqlite3';a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
    toast('Резервная копия скачана');
  });
  if('adminResetLook' in d)return sheet('<h2>Сбросить оформление?</h2><p>Все сохранённые премиум-эмодзи и стикер приветствия будут удалены.</p><button class="btn wide" data-admin-reset-look-confirm>Сбросить</button>');
  if('adminResetLookConfirm' in d)return act(b,async()=>{
    await api('/api/admin/look/reset',{});
    $('#sheet').close();toast('Оформление сброшено');await loadAdminManagement();
  });
  if ('themeToggle' in d) {
    root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
    store.set('theme', root.dataset.theme);
    return paint();
  }
  if (d.h) { root.style.setProperty('--h', d.h); store.set('hue', d.h); return paint(); }
  if (d.gfx) { store.set('gfx', d.gfx); return graphics(d.gfx); }
  if (d.info==='support') return act(b,async()=>{
    const result=await api('/api/support');
    const cards=result.items.map(x=>'<article class="support-profile">'+(x.avatar_url?'<img class="support-avatar" src="'+esc(apiUrl(x.avatar_url))+'" alt="">':'<div class="support-avatar support-avatar-fallback">'+esc((x.name||'?').slice(0,1))+'</div>')+'<div class="support-profile-body"><span class="support-role">'+esc(x.role)+'</span><b>'+esc(x.name)+'</b><p>'+esc(x.bio||'Команда Bear Stars')+'</p>'+(x.username?'<a class="btn support-link" href="https://t.me/'+encodeURIComponent(x.username)+'" target="_blank" rel="noopener">Написать @'+esc(x.username)+'</a>':'<span class="admin-caption">Username не указан</span>')+'</div></article>').join('');
    sheet('<h2>Команда Bear Stars</h2><p class="admin-caption">Выбери специалиста, чтобы связаться напрямую.</p>'+(cards||'<div class="empty">Контакты поддержки пока не добавлены.</div>')+'<p class="admin-caption">Не отправляй никому пароли и коды входа.</p>');
  });
  if (d.info) return sheet(INFO[d.info]);
  if ('promo' in d) return sheet('<h2>Промокод</h2><input id="code" maxlength="40" placeholder="Введи код" autocomplete="off" autocapitalize="characters"><button class="btn wide" data-redeem>Активировать</button>');
  if ('retry' in d) return act(b, load);
  if (d.filter) {
    S.filter = d.filter;
    $$('[data-filter]').forEach(x => x.classList.toggle('on', x === b));
    return render();
  }
  if (d.amount) { S.amount = d.amount === 'all' ? 'all' : Number(d.amount); return renderWallet(); }
  if ('copy' in d) {
    const link = S.referrals?.referral_link;
    if (!link) return toast('Ссылка пока недоступна');
    return navigator.clipboard?.writeText(link).then(() => { haptic('success'); toast('Ссылка скопирована'); })
      .catch(() => toast('Не получилось. Выдели ссылку и скопируй вручную.'));
  }
  if (d.start) return act(b, async () => {
    const r = await api(`/api/tasks/${d.start}/start`, {});
    if (r.url) /^https:\/\/t\.me\//.test(r.url) ? tg.openTelegramLink(r.url) : tg.openLink(r.url);
    else if (r.message) toast(r.message);
    await load();
  });
  if (d.check) return act(b, async () => {
    const r = await api(`/api/tasks/${d.check}/check`, {});
    toast(r.message || 'Ответ получен, статус обновлён.');
    await load();
  });
  if ('redeem' in d) {
    const code = $('#code').value.trim().toUpperCase();
    if (!code) return $('#code').focus();
    return act(b, async () => {
      try {
        const r = await api('/api/promo/redeem', { code });
        toast(r.message || 'Промокод обработан');
        await load();
      } finally { $('#sheet').close(); }
    });
  }
  if (b.id === 'withdraw' && S.amount) return act(b, async () => {
    const r = await api('/api/withdrawals', { amount: S.amount });
    S.amount = null;
    haptic('success');
    toast(r.message || 'Заявка отправлена');
    await load();
  }).then(renderWallet);
});

document.addEventListener('click',e=>{const item=e.target.closest('[data-admin-user]');if(item)loadAdminUser(item.dataset.adminUser).catch(err=>toast(err.message));});
document.addEventListener('pointerdown', e => {
  const b = e.target.closest('button');
  if (!b || b.disabled || root.dataset.gfx === 'min') return;   // на минимуме волны нет
  const box = b.getBoundingClientRect(), size = Math.max(box.width, box.height) * 2, wave = document.createElement('span');
  wave.className = 'rp';
  wave.style.cssText = `width:${size}px;height:${size}px;left:${e.clientX - box.left - size / 2}px;top:${e.clientY - box.top - size / 2}px`;
  b.append(wave);
  setTimeout(() => wave.remove(), 500);
});

$('#campKind').insertAdjacentHTML('afterend','<p class="admin-caption" id="campBotNote" hidden>Сначала проверь сам: запусти бота и попробуй переслать его сообщение. Если пересылка запрещена, задание выполнить не получится.</p>'+noteField('campNote','campNoteBox','hidden'));
$('#campKind').addEventListener('change',e=>{$('#campBotNote').hidden=$('#campNoteBox').hidden=e.target.value!=='bot';});

paint();
tg?.BackButton?.onClick(() => $('#sheet').open ? $('#sheet').close() : go('home'));
$('#sheet').addEventListener('close', backButton);
// при возвращении в приложение обновляем данные, но не чаще раза в 20 секунд
document.addEventListener('visibilitychange', () => { if (!document.hidden && Date.now() - loadedAt > 20000) load(); });
window.addEventListener('online', () => load());
setTimeout(() => $('#splash').classList.add('slow'), 2500);
setTimeout(() => { if (firstLoad) { firstLoad = false; render(); hideSplash(); } }, 12000);
load();
