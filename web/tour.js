'use strict';
// Режим записи: невидимая кнопка на названии «Bear Stars» в шапке, видна только админу.
// Ролик показывает настоящие экраны с демо-данными: api() подменяется, на сервер ничего не уходит.
// В конце страница перезагружается, поэтому после ролика всё возвращается как было.
(() => {
  const LOGO = 'assets/bear-logo.webp', HERO = 'assets/bear-tour.webp';
  const wait = setInterval(() => {
    if (!S.me) return;
    clearInterval(wait);
    if (S.me.is_admin !== true) return;
    const title = $('header b');
    title.style.position = 'relative';
    title.insertAdjacentHTML('beforeend', '<button id="tourStart" tabindex="-1" aria-hidden="true"></button>');
    $('#tourStart').onclick = () => {
      const calm = matchMedia('(prefers-reduced-motion:reduce)').matches;
      sheet(`<h2>Режим записи</h2><ol class="tour-help"><li>Включи «Не беспокоить» и запись экрана</li><li>Нажми «Начать» и не трогай экран</li><li>Последний кадр останется на экране: останови запись</li></ol>
        <p class="note">Ролик идёт около минуты. Данные в нём демонстрационные. Выйти: два быстрых касания.</p>${calm ? '<p class="note"><b>На телефоне отключены анимации. Включи их в настройках, иначе ролик будет дёргаться.</b></p>' : ''}<button class="btn wide" id="tourGo">Начать</button>`);
      $('#tourGo').onclick = () => { $('#sheet').close(); film().catch(e => { console.error(e); location.reload(); }); };
    };
  }, 400);

  // ---------- демо-данные: 46 заданий по 0,25 и 15 друзей по 1 ----------
  function demo(link) {
    const now = Date.now() / 1000, D = { balance: 26.5, earned: 26.5, tasks: 46, checked: false, out: null, flakes: 88, gift: true, games: 3 };
    const tx = [['Награда за задание', .25, 900], ['Награда за задание', .25, 4200], ['Награда за задание', .25, 9000]]
      .map(([title, amount, ago]) => ({ title, amount, created_at: now - ago }));
    const gain = (title, amount) => { D.balance += amount; D.earned += amount; tx.unshift({ title, amount, created_at: now }); };
    const ny = () => ({ active: true, end: now + 86400 * 13, flakes: D.flakes, eligible: true, gift_ready: D.gift, games_left: D.games, games_per_day: 3,
      seconds: 8, game_max: 30, chest_cost: 100, gift_flakes: 10, gift_odds: [[1, 1]], chest_odds: [[5, 1]] });
    const task = (id, title, type, description, done) => ({ id, title, type, description, reward: .25, status: done ? 'done' : 'available' });
    return async (path, body) => {
      await sleep(120);
      switch (path) {
        case '/api/me': return { user: { id: 777000123, first_name: 'Миша', username: 'misha' }, balance: D.balance, total_earned: D.earned, total_withdrawn: 0,
          tasks_completed: D.tasks, referrals_count: 18, referrals_qualified: 15, referral_earned: 15, status_label: 'Активен' };
        case '/api/tasks': return { items: [task('1', 'Подпишись на канал', 'channel', 'Открой канал, подпишись и нажми «Проверить».', D.checked),
          task('2', 'Вступи в чат', 'channel', 'Открой чат, вступи и нажми «Проверить».'), task('3', 'Запусти бота', 'bot', 'Открой бота и нажми «Старт».')] };
        case '/api/tasks/1/check': D.checked = true; D.tasks++; gain('Награда за задание', .25); return { message: 'Готово! +0,25 ★ уже на балансе' };
        case '/api/transactions': return { items: tx };
        case '/api/withdrawals': return { items: D.out ? [D.out] : [] };
        case '/api/withdrawals/new': D.balance -= 25; D.out = { amount: 25, created_at: now, status: 'pending', status_label: 'На рассмотрении' }; return { message: 'Заявка отправлена' };
        case '/api/referrals': return { referral_link: link, reward: 1, tasks_needed: 3, total_invited: 18, referrals_qualified: 15,
          items: ['Аня', 'Тимур', 'Лиза', 'Марк'].map(first_name => ({ first_name, status_label: 'Засчитан · +1 ★' })) };
        case '/api/newyear': return ny();
        case '/api/newyear/gift': D.gift = false; D.flakes += 10; gain('Новогодний подарок', .1); return { stars: .1, flakes: 10, state: ny() };
        case '/api/newyear/start': D.games--; return { game: 1, state: ny() };
        case '/api/newyear/chest': D.flakes -= 100; gain('Новогодний сундук', .5); return { stars: .5, state: ny() };
        case '/api/newyear/finish': { const got = Math.max(12, Math.min(30, body.score)); D.flakes += got; return { flakes: got, state: ny() }; }
      }
      return { items: [] };
    };
  }

  async function film() {
    const bot = (String(S.referrals?.referral_link || '').match(/t\.me\/(\w+)/) || [])[1];
    const winter = root.classList.contains('ny');
    try { tg.requestFullscreen?.(); } catch {}
    try { navigator.wakeLock?.request('screen').catch(() => {}); } catch {}
    await sleep(700);                                   // окно успевает развернуться до расчёта размеров

    // ---------- сцена: настоящие шапка, страницы и меню переезжают в «телефон» ----------
    document.body.insertAdjacentHTML('beforeend', `<div id="tour"><div class="blob one"></div><div class="blob two"></div>
      <div id="tDev"><div id="tView"><div id="tScroll"></div></div><div id="tDot"></div></div>
      <div id="tShade" hidden></div><div id="tCap"></div><canvas id="tFx"></canvas><div id="tBlack"></div></div>`);
    const T = $('#tour'), dev = $('#tDev'), view = $('#tView'), scr = $('#tScroll'), dot = $('#tDot');
    const W = innerWidth, H = innerHeight;
    const snow = $('#nySnow'), lights = $('#nyLights'), nyCard = $('.ny-card');
    if (snow) { snow.hidden = true; snow.style.display = 'none'; T.append(snow); }
    scr.append(...[$('header'), lights, $('main')].filter(Boolean));
    view.append($('nav'), $('#toast'));
    const logos = $$('.logo img');
    if (winter) { root.classList.remove('ny'); lights.style.display = nyCard.style.display = 'none'; logos.forEach(i => { i.src = LOGO; }); }
    else if (nyCard) nyCard.style.display = 'none';
    root.dataset.theme = 'dark';
    root.dataset.gfx = 'max';                           // ролик всегда в полной красоте, настройка не меняется
    root.style.setProperty('--h', '255');

    const server = demo(bot ? `https://t.me/${bot}?start=777` : 'https://t.me/');
    api = async (path, body) => {
      if (path === '/api/withdrawals' && body) return server('/api/withdrawals/new');
      return server(path, body);
    };
    sheet = html => { view.insertAdjacentHTML('beforeend', `<div id="tDim"></div><div id="tCard">${html}</div>`); };
    const closeCard = async () => {
      const a = $('#tCard'), b = $('#tDim');
      a?.animate([{}, { opacity: 0, transform: 'translateY(-50%) scale(.8)' }], { duration: 200, fill: 'forwards' });
      b?.animate([{}, { opacity: 0 }], { duration: 200, fill: 'forwards' });
      await sleep(200); a?.remove(); b?.remove();
    };

    // два быстрых касания: выход
    let touched = 0;
    const leave = () => { try { tg.exitFullscreen?.(); } catch {} location.reload(); };
    T.addEventListener('pointerdown', () => { if (Date.now() - touched < 350) leave(); touched = Date.now(); });

    // ---------- камера ----------
    const SOFT = 'cubic-bezier(.3,0,.1,1)', FAST = 'cubic-bezier(.16,1,.3,1)';
    const pose = ({ x = 0, y = 0, s = 1, rx = 0, ry = 0, rz = 0 }) => `perspective(1400px) translate3d(${x}px,${y}px,0) rotateX(${rx}deg) rotateY(${ry}deg) rotateZ(${rz}deg) scale(${s})`;
    const cam = (p, ms, ease = SOFT) => { dev.style.transition = ms ? `transform ${ms}ms ${ease},opacity 400ms` : 'none'; dev.style.transform = pose(p); return sleep(ms); };
    const WIDE = { s: .72, y: H * .115 };
    const wide = (ms = 900, extra = {}) => cam({ ...WIDE, ...extra }, ms);
    const spot = el => {
      let x = el.offsetWidth / 2, y = el.offsetHeight / 2;
      for (let n = el; n && n !== dev; n = n.offsetParent) { x += n.offsetLeft; y += n.offsetTop; }
      return { x, y: y - (scr.contains(el) ? scr.scrollTop : 0) };
    };
    const focus = (el, s, ms, extra = {}) => {
      const p = spot(el);
      return cam({ x: s > 1.02 ? -s * (p.x - W / 2) * .6 : 0, y: H * .1 - s * (p.y - H / 2), s, ...extra }, ms);
    };
    const tween = (ms, step) => new Promise(done => {
      const t0 = performance.now();
      const f = t => { const p = Math.min(1, Math.max(0, (t - t0) / ms)); step(p < .5 ? 4 * p ** 3 : 1 - (2 - 2 * p) ** 3 / 2); p < 1 ? requestAnimationFrame(f) : done(); };
      requestAnimationFrame(f);
    });
    const scroll = (to, ms) => { const a = scr.scrollTop; return tween(ms, p => { scr.scrollTop = a + (to - a) * p; }); };
    const count = (el, from, to, ms) => tween(ms, p => { el.textContent = money(Math.round((from + (to - from) * p) * 100) / 100); });

    // ---------- палец ----------
    let fx = W / 2, fy = H * .8;
    const place = () => { dot.style.transform = `translate(${fx}px,${fy}px)`; };
    const finger = async (el, ms = 550) => {
      const p = spot(el);
      dot.style.transition = `transform ${ms}ms ${SOFT},opacity .25s`;
      dot.style.opacity = 1; fx = p.x; fy = p.y; place();
      await sleep(ms);
    };
    const tap = async (el, { ms, click = true } = {}) => {
      await finger(el, ms);
      dot.classList.remove('hit'); void dot.offsetWidth; dot.classList.add('hit');
      el.animate([{ transform: 'scale(1)' }, { transform: 'scale(.93)' }, { transform: 'scale(1)' }], { duration: 280, easing: 'ease-out' });
      if (click) el.click();
      await sleep(160);
    };
    const hideDot = () => { dot.style.opacity = 0; };

    // ---------- подписи и переходы ----------
    const words = text => text.split(' ').map((w, i) => `<span class="w${w[0] === '*' ? ' hot' : ''}"><span style="--i:${i}">${esc(w.replace(/^\*/, ''))}</span></span>`).join(' ');
    const cap = async (big, small = '') => {
      const c = $('#tCap');
      if (c.innerHTML) { [...c.children].forEach(x => x.classList.add('leave')); await sleep(200); }
      c.innerHTML = big ? `<h3>${words(big)}</h3>${small ? `<p>${esc(small)}</p>` : ''}` : '';
    };
    const colors = (one, two) => { $('.blob.one').style.color = one; $('.blob.two').style.color = two; };
    const show = id => { go(id); scr.scrollTop = 0; };
    // быстрый «смаз» между экранами
    const whip = async (id, dir = 1) => {
      hideDot();
      await view.animate([{ transform: 'none', filter: 'blur(0)' }, { transform: `translateX(${-dir * 105}%)`, filter: 'blur(9px)' }], { duration: 210, easing: 'cubic-bezier(.6,0,1,.6)', fill: 'forwards' }).finished;
      show(id);
      view.getAnimations().forEach(a => a.cancel());
      view.animate([{ transform: `translateX(${dir * 105}%)`, filter: 'blur(9px)' }, { transform: 'none', filter: 'blur(0)' }], { duration: 460, easing: FAST });
      await sleep(300);
    };
    // цветные полосы между главами; job выполняется, когда экран закрыт
    const wipe = async (tones, job) => {
      const bars = tones.map(c => { const d = document.createElement('div'); d.className = 'tStripe'; d.style.background = c; T.append(d); return d; });
      const X = v => `translateX(${v}%) skewX(-14deg)`;
      bars.forEach((d, i) => d.animate([{ transform: X(-120) }, { transform: X(0) }], { duration: 430, delay: i * 80, easing: 'cubic-bezier(.7,0,.2,1)', fill: 'both' }));
      await sleep(430 + tones.length * 80);
      await job();
      bars.reverse().forEach((d, i) => d.animate([{ transform: X(0) }, { transform: X(120) }], { duration: 520, delay: i * 80, easing: 'cubic-bezier(.7,0,.2,1)', fill: 'both' }));
      setTimeout(() => bars.forEach(d => d.remove()), 1100);
      await sleep(300);
    };
    const title = (img, big, small, tag = '') => {
      $('#tTitle')?.remove();
      T.insertAdjacentHTML('beforeend', `<div id="tTitle"><div class="ring"></div><div class="ring"></div><img src="${img}" alt=""><h3>${words(big)}</h3><p>${esc(small)}</p>${tag ? `<div class="tag">${esc(tag)}</div>` : ''}</div>`);
    };
    const untitle = () => $('#tTitle')?.remove();

    // ---------- звёздный салют ----------
    const fxc = $('#tFx'), g = fxc.getContext('2d'), k = Math.min(2, devicePixelRatio || 1);
    fxc.width = W * k; fxc.height = H * k; g.scale(k, k);
    let bits = [], running = false;
    const star = r => { g.beginPath(); for (let i = 0; i < 10; i++) { const a = i * Math.PI / 5 - Math.PI / 2, q = i % 2 ? r * .45 : r; g.lineTo(Math.cos(a) * q, Math.sin(a) * q); } g.fill(); };
    const burst = (x, y, n = 34, tones = ['#ffd166', '#ffb703', '#fff', '#b9a5ff']) => {
      for (let i = 0; i < n; i++) {
        const a = Math.random() * 6.3, v = 120 + Math.random() * 430;
        bits.push({ x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 190, r: 5 + Math.random() * 10, a, w: Math.random() * 8 - 4, t: 1, c: tones[i % tones.length] });
      }
      if (running) return;
      running = true;
      let last = performance.now();
      const f = now => {
        const dt = Math.min(.04, (now - last) / 1000); last = now;
        g.clearRect(0, 0, W, H);
        bits = bits.filter(b => {
          b.vy += 720 * dt; b.vx *= .985; b.x += b.vx * dt; b.y += b.vy * dt; b.a += b.w * dt; b.t -= dt * .72;
          if (b.t <= 0) return false;
          g.save(); g.globalAlpha = Math.min(1, b.t * 2); g.fillStyle = b.c; g.translate(b.x, b.y); g.rotate(b.a); star(b.r); g.restore();
          return true;
        });
        if (bits.length) requestAnimationFrame(f); else { running = false; g.clearRect(0, 0, W, H); }
      };
      requestAnimationFrame(f);
    };
    const burstAt = (el, n, tones) => { const r = el.getBoundingClientRect(); burst(r.left + r.width / 2, r.top + r.height / 2, n, tones); };

    // ---------- автопилот игры: видит предметы по тому, что рисует холст ----------
    function pilot(box) {
      const P = CanvasRenderingContext2D.prototype, { translate, fillText } = P, canvas = box.querySelector('canvas');
      let at = [0, 0], seen = [], px = W / 2;
      P.translate = function (x, y) { if (this.canvas === canvas) at = [x, y]; return translate.call(this, x, y); };
      P.fillText = function (t, ...a) { if (this.canvas === canvas && '❄️🎁🧊'.includes(t)) seen.push({ t, x: at[0], y: at[1] }); return fillText.call(this, t, ...a); };
      const f = () => {
        if (!box.isConnected) { P.translate = translate; P.fillText = fillText; return; }
        const good = seen.filter(o => o.t !== '🧊' && o.y < H - 90), ice = seen.filter(o => o.t === '🧊' && o.y > H * .55 && o.y < H - 40);
        const score = o => o.y + (o.t === '🎁' ? 120 : 0) - Math.abs(o.x - px) * .5;
        let to = good.length ? good.reduce((a, b) => score(b) > score(a) ? b : a).x : W / 2;
        for (const o of ice) if (Math.abs(o.x - to) < 74) to = o.x + (to >= o.x ? 78 : -78);
        px += Math.max(-13, Math.min(13, (to - px) * .2));
        box.dispatchEvent(new PointerEvent('pointermove', { clientX: px }));
        seen = [];
        requestAnimationFrame(f);
      };
      requestAnimationFrame(f);
    }
    const appear = async sel => { for (let i = 0; i < 100; i++) { const el = $(sel); if (el) return el; await sleep(50); } throw new Error('нет ' + sel); };

    // ========== РОЛИК ==========
    show('home');
    await load();
    await document.fonts?.ready;
    const sum = $('#home .sum span');
    const frame = { s: .5, y: H * .9, rx: 38 };
    cam(frame, 0);
    await sleep(500);

    // 1. Заставка
    $('#tBlack').style.opacity = 0;
    title(HERO, 'Bear *Stars', 'Звёзды Telegram за простые задания');
    setTimeout(() => burst(W / 2, H * .4, 46), 480);
    await sleep(3100);

    // 2. Главная: телефон влетает снизу, баланс растёт
    sum.textContent = '0';
    await wipe(['#ffd166', '#8c6bff', '#1a1036'], async () => { untitle(); dev.style.opacity = 1; $('#tShade').hidden = false; });
    cam({ ...WIDE, rx: 7, ry: -11, rz: 1.5 }, 1200, FAST);
    cap('Всё *в *одном *месте', 'Баланс, задания и друзья');
    await sleep(900);
    count(sum, 0, 26.5, 1700);
    await focus($('#home .hero'), .98, 1700);
    burstAt(sum, 20);
    await sleep(900);
    await wide(700, { ry: 8, rx: 4 });

    // 3. Задание: медленно показываем, как приходит награда
    colors('#0c6b58', '#3a2bb0');
    await Promise.all([tap($('nav [data-go="tasks"]'), { ms: 420, click: false }), cam(WIDE, 420)]);
    await whip('tasks');
    cap('Выполняй *задания', 'Подпишись и нажми «Проверить»');
    await sleep(750);
    const check = $('[data-check="1"]');
    await focus(check.closest('.task'), .98, 1100);
    await tap(check, { ms: 700 });
    hideDot();
    await sleep(350);
    cap('+0,25 *звезды *сразу', 'Без ожидания');
    burst(W / 2, H * .55, 56);
    await sleep(1900);

    // 4. Друзья
    colors('#a3264d', '#5b2fd6');
    wide(500);
    await whip('referrals');
    cap('Зови *друзей', 'Друг выполнил 3 задания: тебе +1 звезда');
    await sleep(700);
    await focus($('#referrals .hero'), .96, 1000);
    await tap($('[data-copy]'), { ms: 450, click: false });
    toast('Ссылка скопирована');
    await sleep(700);
    hideDot();
    wide(1300, { ry: -7, rx: 3 });
    await scroll(scr.scrollHeight - scr.clientHeight, 1300);
    await sleep(350);

    // 5. Темы: быстрая нарезка
    wide(350);
    await whip('profile');
    $('#avatar').innerHTML = `<img src="${LOGO}" alt="">`;
    cap('Твой *стиль', 'Цвет и тема на выбор');
    await sleep(700);
    for (const [hue, theme, a, b, tilt] of [['217', 'dark', '#1552b8', '#0b7fae', 7], ['172', 'dark', '#0c7a66', '#0b5d8a', -7], ['172', 'light', '#2aa18b', '#4cc2b0', 6], ['255', 'light', '#8c6bff', '#c19bff', -6], ['255', 'dark', '#5b2fd6', '#1c3fa8', 0]]) {
      root.style.setProperty('--h', hue); root.dataset.theme = theme; colors(a, b);
      cam({ ...WIDE, s: .74, ry: tilt }, 420, FAST);
      await sleep(520);
    }

    // 6. Зима
    if (winter) {
      await cap('');
      await wipe(['#fff', '#5aa9ff', '#0d2a66'], async () => {
        dev.style.opacity = 0; $('#tShade').hidden = true;
        colors('#1d62c4', '#a31f3d');
        title('assets/bear-newyear.webp', 'Зимнее *обновление', 'Подарки, игра и сундук с призами');
        snow.hidden = false; snow.style.display = '';
        root.classList.add('ny');
        lights.style.display = nyCard.style.display = '';
        logos.forEach(i => { i.src = 'assets/bear-newyear.webp'; });
        document.dispatchEvent(new Event('visibilitychange'));       // событие перечитывает демо-данные
        show('home');
        cam({ s: .5, y: H * .9, rx: 38 }, 0);
      });
      setTimeout(() => burst(W / 2, H * .4, 50, ['#fff', '#bfe0ff', '#5aa9ff', '#ff6b78']), 400);
      await sleep(2900);

      await wipe(['#ff4d5e', '#fff'], async () => { untitle(); dev.style.opacity = 1; $('#tShade').hidden = false; });
      cam({ ...WIDE, ry: -9, rx: 6 }, 1000, FAST);
      cap('Праздник *внутри', 'Гирлянда, снег и новый раздел');
      await sleep(1300);
      await focus(nyCard, .96, 800);
      await tap(nyCard, { ms: 450, click: false });
      wide(500);
      await whip('newyear');

      cap('Подарок *каждый *день', 'Выбери свою коробку');
      await sleep(500);
      const gifts = $$('[data-ny="gift"]');
      await focus(gifts[1], 1, 900);
      await finger(gifts[0], 400); await finger(gifts[2], 420);
      await tap(gifts[1], { ms: 380 });
      await appear('#tCard'); hideDot();
      burst(W / 2, H * .5, 50);
      await sleep(1900);
      await closeCard();

      cap('Лови *подарки', 'Мини-игра: 3 раза в день');
      const play = $('[data-ny="play"]');
      await focus(play, .98, 700);
      await tap(play, { ms: 400 });
      hideDot();
      const box = await appear('#nyGame');
      view.append(box);
      pilot(box);
      wide(700);
      await sleep(3300);
      cam({ ...WIDE, s: .78, y: H * .1, ry: 5 }, 4000);
      await sleep(4000);
      cam({ ...WIDE, s: .78, y: H * .1, ry: -5 }, 4000);
      await appear('#tCard');
      burst(W / 2, H * .5, 40, ['#fff', '#bfe0ff', '#5aa9ff']);
      await wide(400);
      await sleep(900);
      await closeCard();

      cap('Открой *сундук', 'Внутри до 5 звёзд');
      const chest = $('[data-ny="chest"]');
      await Promise.all([scroll(scr.scrollHeight - scr.clientHeight, 700), wide(700)]);
      await focus(chest, 1, 700);
      await tap(chest, { ms: 450 });
      await appear('#tCard'); hideDot();
      burst(W / 2, H * .5, 80);
      await sleep(350);
      burst(W * .25, H * .4, 30); burst(W * .75, H * .4, 30);
      await sleep(1700);
      await closeCard();
    }

    // 7. Вывод
    colors('#8a5a00', '#5b2fd6');
    wide(450);
    await whip('wallet');
    cap('Выводи *звёзды', 'Подарками Telegram, от 25 звёзд');
    await sleep(600);
    const amount = $('[data-amount="25"]');
    scroll(Math.max(0, spot(amount).y - H * .5), 800);
    await sleep(800);
    await focus(amount.parentElement, .96, 600);
    await tap(amount, { ms: 450 });
    await tap($('#withdraw'), { ms: 550 });
    hideDot();
    burst(W / 2, H * .55, 44);
    await sleep(700);
    scroll(Math.max(0, scr.scrollTop + spot($('#wdList')).y - H * .55), 800);
    await wide(900, { rx: 5 });
    await sleep(900);

    // 8. Финал: остаётся на экране, пока не остановят запись
    await cap('');
    await wipe(['#ffd166', '#8c6bff', '#1a1036'], async () => {
      dev.style.opacity = 0; $('#tShade').hidden = true;
      colors('#5b2fd6', winter ? '#1d62c4' : '#1c3fa8');
      title(winter ? 'assets/bear-newyear.webp' : HERO, 'Забирай *свои *звёзды', 'Bear Stars в Telegram', bot ? '@' + bot : '');
    });
    setTimeout(() => burst(W / 2, H * .4, 70), 350);
    await sleep(1500);
    burst(W * .2, H * .3, 30); burst(W * .8, H * .3, 30);
    await sleep(4500);
    window.tourDone = true;
  }
})();
