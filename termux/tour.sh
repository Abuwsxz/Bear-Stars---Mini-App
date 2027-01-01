#!/data/data/com.termux/files/usr/bin/bash
# Режим записи ролика в Mini App (невидимая кнопка на названии «Bear Stars», только у админа).
#   bash tour.sh on    добавить
#   bash tour.sh off   убрать полностью
set -uo pipefail
R="${HOME:?}/bearstars-miniapp"; P="${HOME:?}/bearstars"
cd "$R" || exit 1
die() { echo "ОШИБКА: $*" >&2; exit 1; }
git pull -q --ff-only origin main || die "не удалось обновить репозиторий, проверь интернет"
sed -i '/data-tour/d' web/index.html          # все строки ролика помечены data-tour
case "${1:-}" in
  on)
    V=$(date +%s)
    cp termux/tour/tour.css termux/tour/tour.js web/ && cp termux/tour/assets/bear-tour.webp web/assets/ || die "нет файлов termux/tour"
    sed -i "s|^</head>|<link rel=\"stylesheet\" href=\"tour.css?v=$V\" data-tour>\n</head>|; s|^</body>|<script src=\"tour.js?v=$V\" data-tour></script>\n</body>|" web/index.html
    [ "$(grep -c data-tour web/index.html)" = 2 ] || { git checkout -q web/index.html; die "index.html отличается, не меняю"; }
    git add web/index.html web/tour.css web/tour.js web/assets/bear-tour.webp
    text="Режим записи добавлен." ;;
  off)
    git rm -qf --ignore-unmatch web/tour.css web/tour.js web/assets/bear-tour.webp
    git add web/index.html
    rm -f "${P:?}/web/tour.css" "${P:?}/web/tour.js" "${P:?}/web/assets/bear-tour.webp"
    text="Режим записи убран." ;;
  *) git checkout -q web/index.html; die "команды: on, off" ;;
esac
git diff --cached --quiet || git commit -qm "Recording mode ${1}" || die "git commit не прошёл"
git push -q origin main || die "git push не прошёл, запусти ещё раз"
echo "$text Сайт обновится через 1-2 минуты."
