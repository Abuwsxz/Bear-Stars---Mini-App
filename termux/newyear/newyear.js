'use strict';
// Новогоднее событие. Подключается после app.js и пользуется его api(), act(), toast(), sheet().
// Когда срок выходит, страница сама возвращается к обычному виду, даже если файлы ещё не удалены.
(() => {
  let end = Number($('meta[name="ny-end"]')?.content) || 0;
  let N = null, error = '', playing = false, over = false, stopSnow = () => {};
  if (Date.now() / 1000 >= end) return;

  const BEAR = 'assets/bear-newyear.webp';
  const calm = matchMedia('(prefers-reduced-motion:reduce)').matches;
  const normal = $$('.logo img').map(img => [img, img.getAttribute('src')]);
  const esc2 = v => esc(money(v));

  // ---------- оформление ----------
  root.classList.add('ny');
  normal.forEach(([img]) => { img.src = BEAR; });
  const add = (where, place, html) => { where.insertAdjacentHTML(place, html); };
  add($('header'), 'afterend', '<div id="nyLights">' + Array.from({ length: 15 }, () => '<span></span>').join('') + '</div>');
  $$('#nyLights span').forEach((el, i) => {
    el.style.setProperty('--c', ['#ff4d5e', '#ffd166', '#4dd394', '#5aa9ff'][i % 4]);
    el.style.setProperty('--d', (i % 4) * -0.4 + 's');
  });
  add($('#home .hero'), 'afterend', `<button class="ny-card" data-go="newyear"><img src="${BEAR}" alt=""><span><b>Новогодний ивент</b><small id="nyCardText">Подарки, игра и сундук</small></span><i>north_east</i></button>`);
  add($('main'), 'beforeend', '<section id="newyear" class="page"></section>');

  function snow() {
    if (calm) return () => {};
    const c = document.createElement('canvas'), x = c.getContext('2d');
    c.id = 'nySnow';
    document.body.append(c);
    const size = () => { c.width = innerWidth; c.height = innerHeight; };
    size();
    addEventListener('resize', size);
    const F = Array.from({ length: 34 }, () => ({ x: Math.random(), y: Math.random(), r: 1 + Math.random() * 2.6, v: .02 + Math.random() * .05, p: Math.random() * 6 }));
    let id = 0, last = 0;
    const draw = t => {
      id = requestAnimationFrame(draw);
      if (playing || t - last < 33) return;              // 30 кадров хватает, телефон не греется
      const dt = Math.min(.1, (t - last) / 1000);
      last = t;
      x.clearRect(0, 0, c.width, c.height);
      x.fillStyle = root.dataset.theme === 'light' ? '#7fa3dc' : '#fff';
      x.globalAlpha = .7;
      for (const f of F) {
        f.y += f.v * dt;
        if (f.y > 1.02) { f.y = -.02; f.x = Math.random(); }
        x.beginPath();
        x.arc(f.x * c.width + Math.sin(t / 1400 + f.p) * 12, f.y * c.height, f.r, 0, 7);
        x.fill();
      }
    };
    id = requestAnimationFrame(draw);
    return () => { cancelAnimationFrame(id); removeEventListener('resize', size); c.remove(); };
  }
  stopSnow = snow();

  function finish() {
    if (over) return;
    over = true;
    stopSnow();
    if ($('#newyear').classList.contains('on')) go('home');
    ['#nyLights', '.ny-card', '#newyear', '#nyGame'].forEach(s => $(s)?.remove());
    normal.forEach(([img, src]) => { img.src = src; });
    root.classList.remove('ny');
  }

  // ---------- раздел ----------
  function left() {
    const s = Math.max(0, end - Date.now() / 1000), d = Math.floor(s / 86400), h = Math.floor(s / 3600) % 24;
    return d ? `${d} дн. ${h} ч` : h ? `${h} ч ${Math.floor(s / 60) % 60} мин` : `${Math.ceil(s / 60)} мин`;
  }

  function draw() {
    const box = $('#newyear');
    if (!box) return;
    $('#nyCardText').textContent = N?.eligible && N.gift_ready ? 'Сегодняшний подарок ждёт тебя' : 'Ещё ' + left();
    if (!N) {
      box.innerHTML = '<h1>Новый год</h1>' + (error ? `<div class="empty">${esc(error)}<button class="btn tonal" data-ny="reload">Повторить</button></div>` : '<div class="skel"></div><div class="skel"></div>');
      return;
    }
    const lock = !N.eligible, pct = Math.min(100, N.flakes / N.chest_cost * 100);
    box.innerHTML = `<h1>Новый год</h1>
      <div class="hero"><div class="ny-top"><img src="${BEAR}" alt=""><div><p>Твои снежинки</p><div class="sum">${esc2(N.flakes)} ❄️</div><p>Ещё ${left()}</p></div></div>
        <div class="ny-bar"><div id="nyPct"></div></div></div>
      <div class="ny-block"><h2>Подарок дня</h2><p>${lock ? 'Выполни хотя бы одно задание, и подарки откроются.' : N.gift_ready ? 'Выбери любую коробку: внутри звёзды и снежинки.' : 'Сегодняшний уже открыт. Завтра будет новый!'}</p>
        <div class="ny-gifts ${N.gift_ready ? '' : 'open'}">${[0, 1, 2].map(i => `<button data-ny="gift" aria-label="Подарок ${i + 1}" ${lock || !N.gift_ready ? 'disabled' : ''}>🎁</button>`).join('')}</div></div>
      <div class="ny-block"><h2>Лови подарки</h2><p>${N.seconds} секунд: снежинка +1, подарок +3, лёд −3. До ${N.game_max} снежинок за игру.</p>
        <button class="btn wide" data-ny="play" ${lock || !N.games_left ? 'disabled' : ''}>${N.games_left ? `Играть · осталось ${N.games_left} из ${N.games_per_day}` : 'Завтра будет ещё'}</button></div>
      <div class="ny-block"><h2>Сундук</h2><p>Открывается за ${N.chest_cost} снежинок. Внутри до ${esc2(N.chest_odds.at(-1)[0])} Stars.</p>
        <button class="btn wide" data-ny="chest" ${lock || N.flakes < N.chest_cost ? 'disabled' : ''}>${N.flakes < N.chest_cost ? `Не хватает ${N.chest_cost - N.flakes} ❄️` : 'Открыть сундук'}</button></div>
      ${lock ? '<button class="btn wide" data-go="tasks">К заданиям</button>' : ''}
      <button class="btn tonal wide" data-ny="odds">Призы и шансы</button>`;
    $('#nyPct').style.width = pct + '%';
  }

  async function reload() {
    try {
      N = await api('/api/newyear');
      error = '';
      if (!N.active) return finish();
      end = N.end;
    } catch (e) { error = e.message; }
    draw();
  }

  function prize(icon, stars, snow) {
    haptic('success');
    sheet(`<div class="ny-prize"><div class="big">${icon}</div><b>${stars ? '+' + esc2(stars) + ' Stars' : snow ? '+' + snow + ' ❄️' : 'Пусто'}</b><p>${stars && snow ? `и ещё ${snow} снежинок` : stars ? 'Уже на твоём балансе' : 'Снежинки пригодятся для сундука'}</p></div>`);
  }

  const table = rows => '<table class="ny-odds">' + rows.map(([p, w]) => `<tr><td>${esc2(p)} Stars</td><td>${esc(w)}%</td></tr>`).join('') + '</table>';

  // ---------- игра ----------
  async function play() {
    const r = await api('/api/newyear/start', {});
    N = r.state;
    playing = true;
    const score = await run();
    playing = false;
    let result, fail;
    for (let i = 0; i < 3 && !result; i++) {            // повтор безопасен: сервер засчитает игру один раз
      try { result = await api('/api/newyear/finish', { game: r.game, score }); }
      catch (e) { fail = e; if (i < 2) await sleep(1500); }
    }
    $('#nyGame')?.remove();
    if (!result) { await reload(); throw fail; }
    N = result.state;
    draw();
    prize('❄️', 0, result.flakes);
  }

  function run() {
    return new Promise(resolve => {
      add(document.body, 'beforeend', '<div id="nyGame"><canvas></canvas><div id="nyHud"><span id="nyScore">0</span><span id="nyTime"></span></div><div id="nyHint"></div></div>');
      const box = $('#nyGame'), c = box.querySelector('canvas'), x = c.getContext('2d');
      const k = Math.min(2, devicePixelRatio || 1), W = innerWidth, H = innerHeight;
      c.width = W * k; c.height = H * k; x.scale(k, k);
      x.textAlign = 'center'; x.textBaseline = 'middle';
      const bear = new Image();
      bear.src = BEAR;
      const size = 92, floor = H - 84;
      let px = W / 2, score = 0, time = 0, spawn = 0, last = 0, items = [], pops = [];
      const ready = 3;
      box.addEventListener('pointerdown', e => { px = e.clientX; });
      box.addEventListener('pointermove', e => { px = e.clientX; });
      const KINDS = [['❄️', 1, .56], ['🎁', 3, .22], ['🧊', -3, .22]];
      const pick = () => { let q = Math.random(); return KINDS.find(t => (q -= t[2]) < 0) || KINDS[0]; };
      const frame = now => {
        if (over || !box.isConnected) return resolve(score);
        const dt = last ? Math.min(.05, (now - last) / 1000) : 0;
        last = now;
        time += dt;
        const t = time - ready;
        $('#nyHint').innerHTML = t < 0 ? `${Math.ceil(-t)}<small>Води пальцем: лови ❄️ и 🎁, берегись 🧊</small>` : '';
        $('#nyTime').textContent = Math.max(0, Math.ceil(N.seconds - Math.max(0, t))) + ' с';
        x.clearRect(0, 0, W, H);
        x.fillStyle = '#eef4ff';
        x.beginPath(); x.ellipse(W / 2, H + 30, W * .8, 90, 0, 0, 7); x.fill();
        if (t >= 0 && (spawn -= dt) <= 0) {
          const [icon, value] = pick();
          items.push({ icon, value, x: 26 + Math.random() * (W - 52), y: -30, v: H * (.3 + t * .012 + Math.random() * .14), a: Math.random() * 6 });
          spawn = .48 - t * .009;
        }
        px = Math.max(size / 2, Math.min(W - size / 2, px));
        items = items.filter(o => {
          o.y += o.v * dt;
          if (Math.abs(o.x - px) < size * .52 && Math.abs(o.y - floor) < 34) {
            score = Math.max(0, score + o.value);
            $('#nyScore').textContent = score + ' ❄️';
            pops.push({ x: o.x, y: floor - 50, life: .7, text: (o.value > 0 ? '+' : '−') + Math.abs(o.value), bad: o.value < 0 });
            tg?.HapticFeedback?.impactOccurred?.(o.value < 0 ? 'heavy' : 'light');
            return false;
          }
          x.fillStyle = '#fff'; x.font = '34px sans-serif';
          x.save(); x.translate(o.x, o.y); x.rotate(Math.sin(time * 2 + o.a) * .3); x.fillText(o.icon, 0, 0); x.restore();
          return o.y < H + 40;
        });
        if (bear.complete && bear.naturalWidth) x.drawImage(bear, px - size / 2, floor - size * .58, size, size * 1.17);
        x.font = '700 24px Unbounded,sans-serif';
        pops = pops.filter(p => {
          p.life -= dt; p.y -= 60 * dt;
          x.globalAlpha = Math.max(0, p.life / .7); x.fillStyle = p.bad ? '#ff8a8a' : '#ffd166';
          x.fillText(p.text, p.x, p.y); x.globalAlpha = 1;
          return p.life > 0;
        });
        if (t >= N.seconds) return resolve(score);
        requestAnimationFrame(frame);
      };
      $('#nyScore').textContent = '0 ❄️';
      requestAnimationFrame(frame);
    });
  }

  // ---------- кнопки ----------
  const actions = {
    reload,
    play,
    async gift() {
      const r = await api('/api/newyear/gift', {});
      N = r.state; draw(); prize('🎁', r.stars, r.flakes); load();
    },
    async chest() {
      const r = await api('/api/newyear/chest', {});
      N = r.state; draw(); prize('🧰', r.stars, 0); load();
    },
    async odds() {
      sheet('<h2>Подарок дня</h2>' + table(N.gift_odds) + `<p class="note">Плюс ${esc(N.gift_flakes)} снежинок всегда. Все коробки равны: приз случайный.</p><h2>Сундук</h2>` + table(N.chest_odds)
        + '<p class="note">Участие бесплатное. Призовой фонд ограничен: когда он закончится, подарки будут давать только снежинки, а сундук закроется. После праздника снежинки сгорят, звёзды останутся на балансе.</p>');
    }
  };
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-ny]');
    if (!b || b.disabled || playing) return;
    act(b, actions[b.dataset.ny]).then(() => { if (!over && !playing) draw(); });
  });

  draw();
  reload().then(() => {
    if (!over && new URLSearchParams(location.search).get('p') === 'newyear') go('newyear');
  });
  setInterval(() => {
    if (over) return;
    if (Date.now() / 1000 >= end) return finish();
    if (!playing && !document.hidden) $('#newyear').classList.contains('on') || draw();
  }, 60000);
  document.addEventListener('visibilitychange', () => {
    if (!over && !playing && !document.hidden) Date.now() / 1000 >= end ? finish() : reload();
  });
})();
