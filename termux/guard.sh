#!/data/data/com.termux/files/usr/bin/bash
# Сторож: запускает Bear Stars и следит, чтобы бот, сервер и туннель работали.
# Запуск: bash guard.sh   Остановка сторожа: Ctrl+C (сам бот продолжит работать).
set -uo pipefail
P="${HOME:?}/bearstars"
EVERY="${GUARD_EVERY:-20}"; PATIENCE="${GUARD_PATIENCE:-9}"     # туннель сам переподключается: даём ему 3 минуты

say() { printf '%s  %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$P/guard.log"; }
alive() { local p; p=$(cat "$P/$1" 2>/dev/null) && [[ "$p" =~ ^[0-9]+$ ]] && ps -p "$p" -o args= 2>/dev/null | grep -q "$2"; }
internet() { curl -s -o /dev/null --max-time 10 https://api.telegram.org; }
tunnel() {                                   # cloudflared сообщает на локальном адресе, есть ли связь с Cloudflare
  local m; m=$(grep -Eo '127\.0\.0\.1:[0-9]+/metrics' "$P/cloudflared.log" | tail -n 1)
  [ -z "$m" ] || curl -sf -o /dev/null --max-time 5 "http://${m%/metrics}/ready"
}

launch() {
  say "Запускаю…"
  # номера процессов, которых уже нет: с ними start.sh отказывается запускаться
  alive .star_bot.pid star_bot.py || rm -f "${P:?}/.star_bot.pid"
  alive .web_api.pid web_api.py || rm -f "${P:?}/.web_api.pid"
  alive .cloudflared.pid cloudflared || rm -f "${P:?}/.cloudflared.pid"
  if bash "$P/start.sh"; then say "Запущено."; else say "Запуск не удался, повторю через минуту."; sleep "${GUARD_RETRY:-60}"; fi
}

main() {
  local bad=0 why log
  command -v termux-wake-lock >/dev/null && termux-wake-lock
  exec 9> "$P/.guard.lock"
  ! command -v flock >/dev/null || flock -n 9 || { echo "Сторож уже работает в другом окне."; exit 1; }
  launch 9>&-
  say "Слежу. Это окно не закрывай."
  while sleep "$EVERY"; do
    why=""; log=""
    if ! alive .star_bot.pid star_bot.py; then why="бот выключился"; log=star_bot.log
    elif ! alive .web_api.pid web_api.py; then why="сервер выключился"; log=web_api.log
    elif ! alive .cloudflared.pid cloudflared; then why="туннель выключился"; log=cloudflared.log
    elif tunnel; then bad=0
    else bad=$((bad + 1)); [ "$bad" -lt "$PATIENCE" ] || { why="туннель потерял связь"; log=cloudflared.log; }
    fi
    [ -n "$why" ] || continue
    say "Проблема: $why. Последние строки $log:"
    tail -n 6 "$P/$log" 2>/dev/null | sed -E 's/[0-9]{6,}:[A-Za-z0-9_-]{30,}/ТОКЕН/g' | tee -a "$P/guard.log"
    until internet; do say "Нет интернета, жду…"; sleep "$EVERY"; done
    bad=0
    launch 9>&-
  done
}
main
