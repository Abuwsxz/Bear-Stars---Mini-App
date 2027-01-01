#!/data/data/com.termux/files/usr/bin/bash
# Новогодняя версия Mini App.
#   bash newyear.sh on [ГГГГ-ММ-ДД]  включить до этой даты включительно (по умолчанию до 14 января)
#   bash newyear.sh off              вернуть обычный сайт сейчас
#   bash newyear.sh status           что сейчас включено
# wait запускает лаунчер: ждёт срока и сам выполняет off. tick: одна такая проверка.
set -uo pipefail
R="${HOME:?}/bearstars-miniapp"; P="${HOME:?}/bearstars"
CONF=newyear.conf
cd "$R" || exit 1
die() { echo "ОШИБКА: $*" >&2; exit 1; }
ending() { if [ -f "$CONF" ]; then sed 's/.*=//' "$CONF"; else echo 0; fi; }
installed() { [ -f "$CONF" ] || grep -q 'data-newyear' web/index.html; }

push() {
  git diff --cached --quiet || git commit -qm "$1" || return 1
  git push -q origin main
}

on() {
  local day="${1:-$(date +%Y)-01-14}" end v; v=$(date +%s)
  end=$(date -d "$day +1 day" +%s 2>/dev/null) || die "дата нужна в виде 2027-01-14"
  [ "$end" -gt "$(date +%s)" ] || die "дата $day уже прошла"
  git pull -q --ff-only origin main || die "не удалось обновить репозиторий"
  cp termux/newyear/newyear.css termux/newyear/newyear.js web/ || die "нет файлов termux/newyear"
  cp termux/newyear/assets/bear-newyear.webp web/assets/ || die "нет картинки мишки"
  # все новогодние строки помечены data-newyear: по этой метке off их и убирает
  sed -i '/data-newyear/d' web/index.html
  sed -i "s|^</head>|<meta name=\"ny-end\" content=\"$end\" data-newyear>\n<link rel=\"stylesheet\" href=\"newyear.css?v=$v\" data-newyear>\n</head>|; s|^</body>|<script src=\"newyear.js?v=$v\" data-newyear></script>\n</body>|" web/index.html
  [ "$(grep -c data-newyear web/index.html)" = 3 ] || { git checkout -q web/index.html; die "index.html отличается, не меняю"; }
  echo "NY_END=$end" > "$CONF"
  git add "$CONF" web/index.html web/newyear.css web/newyear.js web/assets/bear-newyear.webp
  push "New Year event until $day" || die "git push не прошёл, запусти ещё раз"
  cp "$CONF" "$P/$CONF"
  echo "Новогодняя версия включена до $day включительно."
}

off() {
  rm -f "${P:?}/newyear.conf"              # сервер сразу перестаёт выдавать призы
  git pull -q --ff-only origin main || return 1
  sed -i '/data-newyear/d' web/index.html
  git rm -qf --ignore-unmatch newyear.conf web/newyear.css web/newyear.js web/assets/bear-newyear.webp
  git add web/index.html
  push "New Year event finished" || return 1
  rm -f "${P:?}/web/newyear.css" "${P:?}/web/newyear.js" "${P:?}/web/assets/bear-newyear.webp"
  echo "Обычная версия сайта возвращена, новогодняя удалена."
}

# 0: больше ждать нечего. Если интернета нет, вернёт 1, и попытка повторится.
tick() {
  if installed; then
    [ "$(date +%s)" -ge "$(ending)" ] || return 1
    off
  elif [ -n "$(git log origin/main..main --format=%h 2>/dev/null)" ]; then
    git push -q origin main
  fi
}

case "${1:-status}" in
  on) on "${2:-}" ;;
  off) off || die "не получилось, проверь интернет и запусти ещё раз" ;;
  tick) tick || true ;;
  wait)
    old=$(cat "$P/.newyear.pid" 2>/dev/null || true)
    if [[ "$old" =~ ^[0-9]+$ ]] && [ "$old" != $$ ] && ps -p "$old" -o args= 2>/dev/null | grep -q newyear.sh; then kill "$old"; fi
    echo $$ > "$P/.newyear.pid"
    until tick; do sleep "${NY_SLEEP:-60}"; done ;;
  status) if installed; then echo "Новогодняя версия: до $(date -d "@$(ending)" '+%d.%m.%Y %H:%M')"; else echo "Обычная версия"; fi ;;
  *) die "команды: on [дата], off, status" ;;
esac
