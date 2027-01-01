// Запускается до отрисовки страницы: тема, цвет и размер окна сразу правильные, без мигания.
(function () {
  var tg = window.Telegram && window.Telegram.WebApp, root = document.documentElement, theme, hue;
  var gfx;
  try { gfx = localStorage.getItem('gfx') || localStorage.getItem('gfxAuto'); } catch (e) {}
  root.dataset.gfx = /^(min|mid|max)$/.test(gfx) ? gfx : 'mid';
  try { theme = localStorage.getItem('theme'); hue = localStorage.getItem('hue'); } catch (e) {}
  root.dataset.theme = theme || (tg && tg.colorScheme) || 'dark';
  root.style.setProperty('--h', hue || '255');
  if (tg) {
    try { tg.ready(); tg.expand(); } catch (e) {}
    try { tg.disableVerticalSwipes && tg.disableVerticalSwipes(); } catch (e) {}   // окно не закрывается при прокрутке
    var bg = root.dataset.theme === 'light' ? '#fcf9f6' : '#141317';
    try { tg.setHeaderColor(bg); tg.setBackgroundColor(bg); tg.setBottomBarColor && tg.setBottomBarColor(bg); } catch (e) {}
  }
  // заранее открываем соединение с сервером: первый запрос быстрее
  if (window.BEAR_STARS_API) {
    var l = document.createElement('link'); l.rel = 'preconnect'; l.href = window.BEAR_STARS_API; l.crossOrigin = '';
    document.head.appendChild(l);
  }
  // иконки показываем, только когда их шрифт загрузился: без слов «home», «person» на экране
  if (document.fonts && document.fonts.load) {
    var done = function () { root.classList.add('icons'); };
    document.fonts.load('24px "Material Symbols Rounded"', 'home').then(done, done);
    setTimeout(done, 3000);
  } else root.classList.add('icons');
})();
