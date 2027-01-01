#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

PROJECT_DIR="$HOME/bearstars"
REPO_DIR="$HOME/bearstars-miniapp"
REPO="Abuwsxz/Bear-Stars---Mini-App"
BRANCH="main"
export ADMIN_ID="${ADMIN_ID:-8191675770}"
API_PROBE="http://127.0.0.1:8080/"
PID_FILE="$PROJECT_DIR/.cloudflared.pid"
LOG_FILE="$PROJECT_DIR/cloudflared.log"

fail() { printf 'ОШИБКА: %s\n' "$*" >&2; exit 1; }

for cmd in python git gh cloudflared curl pgrep seq; do
  command -v "$cmd" >/dev/null 2>&1 || fail "Не найдена команда $cmd. Установи её через pkg install."
done

[ -d "$PROJECT_DIR" ] || fail "Не найдена папка $PROJECT_DIR"
[ -f "$PROJECT_DIR/star_bot.py" ] || fail "В $PROJECT_DIR нет star_bot.py"
[ -f "$PROJECT_DIR/web_api.py" ] || fail "В $PROJECT_DIR нет web_api.py"

gh auth status >/dev/null 2>&1 || fail "Сначала один раз выполни: gh auth login"
gh auth setup-git >/dev/null 2>&1 || fail "Не удалось настроить Git для GitHub"

if [ ! -d "$REPO_DIR/.git" ]; then
  [ ! -e "$REPO_DIR" ] || fail "$REPO_DIR уже существует, но это не Git-репозиторий. Не удаляю его автоматически."
  git clone "https://github.com/$REPO.git" "$REPO_DIR" || fail "Не удалось клонировать репозиторий"
fi
REMOTE="$(git -C "$REPO_DIR" remote get-url origin 2>/dev/null || true)"
case "$REMOTE" in
  "https://github.com/$REPO.git"|"https://github.com/$REPO.git/"|"git@github.com:Abuwsxz/Bear-Stars---Mini-App.git") ;;
  *) fail "У $REPO_DIR неожиданный origin: $REMOTE. Ничего не меняю." ;;
esac


git -C "$REPO_DIR" pull --ff-only origin "$BRANCH" || fail "Не удалось обновить локальную копию GitHub"

# Срок новогодней версии вышел, пока телефон был выключен: убираем её до запуска.
bash "$REPO_DIR/termux/newyear.sh" tick || true

# Back up and sync source files only. The live bot.db is never copied or replaced.
STAMP_BACKUP="$(date +%Y%m%d_%H%M%S)"
BACKUP_DIR="$PROJECT_DIR/backups/update_$STAMP_BACKUP"
mkdir -p "$BACKUP_DIR"
cp -p "$PROJECT_DIR/star_bot.py" "$BACKUP_DIR/star_bot.py"
cp -p "$PROJECT_DIR/web_api.py" "$BACKUP_DIR/web_api.py"
if [ -d "$PROJECT_DIR/web" ]; then cp -a "$PROJECT_DIR/web" "$BACKUP_DIR/web"; fi
cp "$REPO_DIR/star_bot.py" "$PROJECT_DIR/star_bot.py"
cp "$REPO_DIR/web_api.py" "$PROJECT_DIR/web_api.py"
cp "$REPO_DIR/core.py" "$PROJECT_DIR/core.py"
cp "$REPO_DIR/newyear.py" "$PROJECT_DIR/newyear.py"
if [ -f "$REPO_DIR/newyear.conf" ]; then cp "$REPO_DIR/newyear.conf" "$PROJECT_DIR/newyear.conf"; fi
mkdir -p "$PROJECT_DIR/banners"
cp -a "$REPO_DIR/banners/." "$PROJECT_DIR/banners/"
mkdir -p "$PROJECT_DIR/web"
cp -a "$REPO_DIR/web/." "$PROJECT_DIR/web/"

stop_managed() {
  local pid_file="$1" pattern="$2" label="$3" pid cmd
  if [ -f "$pid_file" ]; then
    pid="$(cat "$pid_file" 2>/dev/null || true)"
    if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
      cmd="$(ps -p "$pid" -o args= 2>/dev/null || true)"
      case "$cmd" in
        *"$pattern"*) kill "$pid" 2>/dev/null || true; for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done ;;
        *) fail "PID-файл $pid_file указывает не на $label. Не останавливаю чужой процесс." ;;
      esac
    fi
    rm -f "$pid_file"
  fi
  if pgrep -f "$pattern" >/dev/null 2>&1; then
    fail "$label уже работает без управляемого PID-файла. Не запускаю второй экземпляр."
  fi
}
stop_managed "$PROJECT_DIR/.star_bot.pid" "star_bot.py" "star_bot.py"
stop_managed "$PROJECT_DIR/.web_api.pid" "web_api.py" "web_api.py"
python -m py_compile "$PROJECT_DIR/core.py" "$PROJECT_DIR/star_bot.py" "$PROJECT_DIR/web_api.py" || fail "Проверка Python не пройдена; исходники сохранены, процессы не запускаю."

GH_LOGIN="$(gh api user --jq .login)"
GH_ID="$(gh api user --jq .id)"
git -C "$REPO_DIR" config user.name "$GH_LOGIN"
git -C "$REPO_DIR" config user.email "${GH_ID}+${GH_LOGIN}@users.noreply.github.com"

# Start the bot only if it is not already running.
if ! pgrep -f '[s]tar_bot.py' >/dev/null 2>&1; then
  cd "$PROJECT_DIR"
  nohup python star_bot.py >> star_bot.log 2>&1 </dev/null &
  echo "$!" > .star_bot.pid
  echo "Бот запущен."
else
  echo "Бот уже запущен, второй экземпляр не создаю."
fi

# Reuse a healthy API; otherwise start it once.
if curl -sS --max-time 3 "$API_PROBE" -o /dev/null >/dev/null 2>&1; then
  echo "API уже отвечает на /health."
else
  if pgrep -f '[w]eb_api.py' >/dev/null 2>&1; then
    echo "Процесс web_api.py уже есть; жду запуска API."
  else
    cd "$PROJECT_DIR"
    nohup python web_api.py >> web_api.log 2>&1 </dev/null &
    echo "$!" > .web_api.pid
    echo "API запускается..."
  fi
  ready=0
  for _ in $(seq 1 20); do
    if curl -sS --max-time 2 "$API_PROBE" -o /dev/null >/dev/null 2>&1; then ready=1; break; fi
    sleep 1
  done
  [ "$ready" -eq 1 ] || fail "API не ответил на $API_PROBE. Проверь $PROJECT_DIR/web_api.log"
fi

# Stop only the previous tunnel started by this script.
if [ -f "$PID_FILE" ]; then
  old_pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -0 "$old_pid" 2>/dev/null; then
    kill "$old_pid" 2>/dev/null || true
    sleep 2
  fi
  rm -f "$PID_FILE"
fi
if pgrep -f '[c]loudflared.*127.0.0.1:8080' >/dev/null 2>&1; then
  fail "Обнаружен Quick Tunnel, который не запущен этим скриптом. Останови его в старом Termux-сеансе (Ctrl+C) и запусти скрипт снова."
fi

cd "$PROJECT_DIR"
: > "$LOG_FILE"
nohup cloudflared tunnel --protocol http2 --edge-ip-version 4 --url http://127.0.0.1:8080 > "$LOG_FILE" 2>&1 </dev/null &
TUNNEL_PID=$!
echo "$TUNNEL_PID" > "$PID_FILE"

TUNNEL_URL=""
for _ in $(seq 1 60); do
  TUNNEL_URL="$(grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG_FILE" | head -n 1 || true)"
  [ -n "$TUNNEL_URL" ] && break
  kill -0 "$TUNNEL_PID" 2>/dev/null || break
  sleep 1
done
[ -n "$TUNNEL_URL" ] || { tail -n 30 "$LOG_FILE"; fail "Cloudflare не выдал адрес за 60 секунд"; }

# Update the public frontend config and cache-bust its script URL in one Git commit.
cd "$REPO_DIR"
[ -f web/config.js ] || fail "В репозитории нет web/config.js"
[ -f web/index.html ] || fail "В репозитории нет web/index.html"
printf '// Automatically updated by the Bear Stars Termux launcher.\nwindow.BEAR_STARS_API = "%s";\n' "$TUNNEL_URL" > web/config.js
STAMP="$(date +%Y%m%d%H%M%S)"
if grep -q 'config\.js?v=' web/index.html; then
  sed -i -E "s#config\\.js\\?v=[^\"]+#config.js?v=$STAMP#" web/index.html
else
  fail "Не нашёл подключение config.js в web/index.html; файлы не отправляю."
fi

git add web/config.js web/index.html
if git diff --cached --quiet; then
  echo "Конфигурация уже актуальна."
else
  git commit -m "Update API tunnel endpoint" || fail "Не удалось создать Git-коммит"
  git push origin "$BRANCH" || fail "Не удалось отправить изменения в GitHub. Туннель остаётся запущенным; проверь git push."
fi

nohup bash "$REPO_DIR/termux/newyear.sh" wait >> "$PROJECT_DIR/newyear.log" 2>&1 </dev/null &
printf '\nГотово. API Mini App: %s\n' "$TUNNEL_URL"
printf 'Изменения отправлены в GitHub; Cloudflare должен запустить публикацию автоматически.\n'
printf 'Логи: %s, %s, %s\n' "$PROJECT_DIR/star_bot.log" "$PROJECT_DIR/web_api.log" "$LOG_FILE"
