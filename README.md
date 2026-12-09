# Taggo

Taggo — программа для macOS, которая приводит музыку в порядок перед сетом.

- Скачивает альбомы, плейлисты и миксы с YouTube и SoundCloud.
- Режет миксы на треки по главам.
- Находит теги, обложки и тексты (Genius, Apple Music, MusicBrainz).
- Считает тональность (Camelot) и BPM для rekordbox.

## Установка

Нужен Mac на Apple Silicon (M1 и новее) с macOS 15 или новее.

1. Скачай `Taggo-<версия>-arm64.zip` из последнего релиза: [Releases](../../releases/latest).
2. Распакуй и перетащи `Taggo.app` в «Программы».
3. Первый запуск: программа не подписана в Apple, поэтому macOS её остановит. Открой Taggo, закрой предупреждение, затем «Системные настройки → Конфиденциальность и безопасность» → внизу «Всё равно открыть» → подтверди. Это нужно один раз.

Python, ffmpeg и всё остальное уже внутри программы, ставить ничего не нужно.

## Обновления

Taggo сама проверяет обновления раз в сутки и по кнопке «Файл → Проверить обновления…». Загрузчик yt-dlp обновляется тихо, новая версия программы предлагается полоской вверху окна. Каждое обновление подписано ключом ed25519 разработчика: без верной подписи и контрольной суммы программа его не поставит.

## Лицензия

Taggo распространяется под лицензией GNU AGPL v3, см. [LICENSE](LICENSE). Сторонние компоненты и их лицензии: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). Исходный код каждой версии лежит в её релизе (`taggo-code-<версия>.zip`).

---

Taggo is a macOS app (Apple Silicon, macOS 15+) that gets music ready for a DJ set: downloads albums, playlists and mixes, splits mixes into tracks, finds tags, covers and lyrics, and detects key (Camelot) and BPM for rekordbox. Download the zip from [Releases](../../releases/latest), move `Taggo.app` to Applications, and on first launch allow it in System Settings → Privacy & Security → Open Anyway (the app is not notarized). Licensed under the GNU AGPL v3.
