#!/usr/bin/env bash
# version.txt'i main'e en son alınan PR'a göre yazar (bilgi git geçmişinden okunur).
# Dosya Windows Not Defteri için UTF-8 BOM ve CRLF ile yazılır.
set -euo pipefail
export TZ=Europe/Istanbul
cd "$(git rev-parse --show-toplevel)"

while IFS=$'\t' read -r sha zaman konu; do
    if [[ $konu =~ ^Merge\ pull\ request\ \#([0-9]+) ]]; then
        no=${BASH_REMATCH[1]}
        baslik=$(git log -1 --format=%b "$sha" | sed -n '/./{p;q}')
    elif [[ $konu =~ ^(.*)\ \(\#([0-9]+)\)$ ]]; then    # squash ile alınan PR
        no=${BASH_REMATCH[2]}
        baslik=${BASH_REMATCH[1]}
    else
        continue
    fi
    printf '\xEF\xBB\xBF' > version.txt
    printf '%s\r\n' \
        "Son PR: #$no" \
        "Main'e alınma: $zaman (Türkiye saati)" \
        "Konu: $baslik" \
        "Commit: ${sha:0:7}" >> version.txt
    exit 0
done < <(git log --first-parent --date=format-local:'%d.%m.%Y %H:%M' --format='%H%x09%cd%x09%s')

echo "Geçmişte PR birleştirmesi bulunamadı" >&2
exit 1
