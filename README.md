# Taggo

Taggo — программа для macOS и Windows, которая приводит музыку в порядок перед сетом.

- Скачивает альбомы, плейлисты и миксы с YouTube и SoundCloud.
- Режет миксы на треки по главам.
- Находит теги, обложки и тексты (Genius, Apple Music, MusicBrainz).
- Считает тональность (Camelot) и BPM для rekordbox.

![Главная: очередь скачиваний и задач](docs/screenshots/queue.png)

| Теги, обложки и тексты | DJ mode: тональность и BPM |
|---|---|
| ![Вкладка «Теги»](docs/screenshots/tags.png) | ![DJ mode](docs/screenshots/dj-mode.png) |

<img src="docs/screenshots/download.png" width="620" alt="Окно скачивания: альбом, плейлист, DJ mode или микс">

## Установка на Mac

Нужен Mac на Apple Silicon (M1 и новее) с macOS 15 или новее.

1. Скачай `Taggo-<версия>-arm64.zip` из последнего релиза: [Releases](../../releases/latest).
2. Распакуй и перетащи `Taggo.app` в «Программы».
3. Первый запуск: программа не подписана в Apple, поэтому macOS её остановит. Открой Taggo, закрой предупреждение, затем «Системные настройки → Конфиденциальность и безопасность» → внизу «Всё равно открыть» → подтверди. Это нужно один раз.

## Установка на Windows

Нужна 64-битная Windows 10 или 11.

1. Скачай `Taggo-<версия>-setup.exe` из последнего релиза: [Releases](../../releases/latest).
2. Запусти его. Программа не подписана, поэтому Windows может показать синее окно «Windows защитила компьютер»: нажми «Подробнее» → «Выполнить в любом случае».
3. Установщик не просит прав администратора: Taggo ставится для текущего пользователя, ярлык появляется в «Пуске» (и на рабочем столе, если отметить). Удаляется через «Параметры → Приложения → Установленные приложения».

Без установки: `Taggo-<версия>-win64.zip`, распаковать куда угодно и запускать `Taggo.exe`.

На обеих системах Python, ffmpeg и всё остальное уже внутри программы, ставить ничего не нужно. Тональность и BPM на Windows считает та же essentia, что на маке (её версия essentia.js), поэтому результаты совпадают.

## Обновления

Taggo сама проверяет обновления раз в сутки и по кнопке «Файл → Проверить обновления…». Загрузчик yt-dlp обновляется тихо, новая версия программы предлагается полоской вверху окна. Каждое обновление подписано ключом ed25519 разработчика: без верной подписи и контрольной суммы программа его не поставит.

## Лицензия

Taggo распространяется под лицензией GNU AGPL v3, см. [LICENSE](LICENSE). Сторонние компоненты и их лицензии: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). Исходный код каждой версии лежит в её релизе (`taggo-<версия>-source.zip`, со сборочными скриптами для macOS и Windows).

---

Taggo is a macOS and Windows app that gets music ready for a DJ set: downloads albums, playlists and mixes, splits mixes into tracks, finds tags, covers and lyrics, and detects key (Camelot) and BPM for rekordbox. Get it from [Releases](../../releases/latest). Mac (Apple Silicon, macOS 15+): unzip, move `Taggo.app` to Applications, and on first launch allow it in System Settings → Privacy & Security → Open Anyway (the app is not notarized). Windows 10/11 64-bit: run `Taggo-<version>-setup.exe` (per-user install, no admin rights; SmartScreen: More info → Run anyway), or unzip `Taggo-<version>-win64.zip`. Licensed under the GNU AGPL v3.
