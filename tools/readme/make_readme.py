"""Writes README.md. Run: python3 tools/readme/make_readme.py"""
import base64
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
R = "https://github.com/Gnar1yBastard/Taggo"
WIN_RELEASE = f"{R}/releases/tag/v1.0.0"  # the newest release with a Windows installer
LABEL, VALUE = "21262d", "3d444d"
WINDOWS_LOGO = "data:image/svg+xml;base64," + base64.b64encode(
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#fff">'
    b'<path d="M2 4.5 10 3.4v7.9H2zM11 3.3 22 1.8v9.5H11zM2 12.4h8v7.9l-8-1.1zM11 12.4h11v9.6l-11-1.5z"/></svg>').decode()


def shield(path, **params):
    query = "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items())
    return f"https://img.shields.io/{path}?{query}"


def badge(label, value, logo=None):
    text = lambda t: quote(t.replace("-", "--").replace("_", "__").replace(" ", "_"), safe="")
    extra = {"logo": logo, "logoColor": "white"} if logo else {}
    return shield(f"badge/{text(label)}-{text(value)}-{VALUE}", style="flat-square", labelColor=LABEL, **extra)


def img(src, alt, **attrs):
    extra = "".join(f' {k}="{v}"' for k, v in attrs.items())
    return f'<img src="{src}" alt="{alt}"{extra}>'


def title(name, alt, small=False):
    h = 30 if small else 38
    return (f'<p>\n<picture>\n  <source media="(prefers-color-scheme: dark)" srcset="docs/headers/{name}-dark.png">\n'
            f'  {img(f"docs/headers/{name}-light.png", alt, height=h)}\n</picture>\n</p>')


def card(emoji, name, text):
    # GitHub zeroes paragraph margins in tables, so blank lines make the padding above and below
    return (f'    <td width="33%" valign="top"><br>\n      <b>{emoji}&nbsp; {name}</b><br>\n'
            f'      {text}<br><br>\n    </td>')


info = " ".join([
    f'<a href="{R}/releases/latest">{img(shield("github/v/release/Gnar1yBastard/Taggo", style="flat-square", label="версия", labelColor=LABEL, color=VALUE), "версия")}</a>',
    f'<a href="{R}/releases">{img(shield("github/downloads/Gnar1yBastard/Taggo/total", style="flat-square", label="скачиваний", labelColor=LABEL, color=VALUE), "скачиваний")}</a>',
    img(badge("система", "macOS 15+ · Windows 10/11"), "macOS 15+ и Windows 10/11"),
    f'<a href="LICENSE">{img(shield("github/license/Gnar1yBastard/Taggo", style="flat-square", label="лицензия", labelColor=LABEL, color=VALUE), "лицензия")}</a>',
])
made_with = " ".join([
    img(badge("Python", "3.12", "python"), "Python 3.12"),
    img(badge("Qt", "PyQt6", "qt"), "PyQt6"),
    img(badge("FFmpeg", "9", "ffmpeg"), "FFmpeg"),
])
mac_btn = shield("badge/Скачать_для_Mac-41c06d", style="for-the-badge", logo="apple", logoColor="white")
win_btn = shield("badge/Скачать_для_Windows-4c9aff", style="for-the-badge", logo=WINDOWS_LOGO)

cards = [
    ("🏷️", "Теги сами", "Артист, альбом, год, жанр и номер трека из Apple Music, MusicBrainz и SoundCloud. Открыл папку, нажал «Найти теги», готово."),
    ("🖼️", "Обложки и тексты", "Обложка в высоком качестве и текст песни с Genius записываются прямо в файл."),
    ("🗂️", "Порядок в файлах", "Переименование по тегам, с номерами или без, правка любых тегов прямо в таблице."),
    ("⬇️", "Скачивание", "Альбомы, плейлисты и треки с YouTube и SoundCloud в максимальном качестве, сразу с тегами."),
    ("✂️", "Миксы", "Длинный микс режется на треки по главам, и каждый трек получает своё название, артиста и обложку."),
    ("🎛️", "DJ mode", "Тональность в системе Camelot и BPM для каждого трека. rekordbox видит их сразу после импорта."),
]
rows = "\n".join("  <tr>\n" + "\n".join(card(*c) for c in cards[i:i + 3]) + "\n  </tr>" for i in (0, 3))


def shot(name, alt, caption, width=None):
    attrs = {"width": width} if width else {}
    return f'<p align="center">\n  {img(f"docs/screenshots/{name}.png", alt, **attrs)}<br>\n  <sub>{caption}</sub>\n</p>'


text = f'''<p align="center">
  {img("docs/banner.png", "Taggo — автоматические теги для музыки")}
</p>

<p align="center">
  {info}
  <br>
  {made_with}
</p>

<p align="center">
  <b>Taggo</b> сам находит и записывает в файлы теги, обложки и тексты песен.<br>
  Ещё он скачивает музыку с YouTube и SoundCloud, режет миксы на треки<br>
  и считает тональность и BPM для диджеев.
</p>

<p align="center">
  <a href="{R}/releases/latest">{img(mac_btn, "Скачать для Mac")}</a>
  &nbsp;
  <a href="{WIN_RELEASE}">{img(win_btn, "Скачать для Windows")}</a>
</p>

<br>

{shot("tags", "Вкладка «Теги»: обложка, поля тегов и таблица треков", "Теги, обложка и текст для каждого трека")}

<br>

{title("features", "Что умеет")}

<table>
{rows}
</table>

<br>

{title("screens", "Как выглядит")}

{shot("queue", "Главная: очередь задач", "Очередь: скачивание, нарезка миксов, теги и DJ-анализ идут сами")}

{shot("dj-mode", "DJ mode: тональность и BPM в таблице", "DJ mode: тональность в Camelot и BPM")}

{shot("download", "Окно скачивания", "Скачивание: альбом, плейлист, DJ mode или микс", width=720)}

<br>

{title("install", "Установка")}

{title("mac", "macOS", small=True)}

Mac на Apple Silicon (M1 и новее) с macOS 15 или новее.

1. Открой [последний релиз]({R}/releases/latest) и скачай файл `.dmg`.
2. Открой его и перетащи Taggo в папку «Программы», прямо в том же окне.
3. При первом запуске macOS остановит программу: она не подписана в Apple. Закрой предупреждение, открой «Системные настройки → Конфиденциальность и безопасность» и внизу нажми «Всё равно открыть». Это нужно один раз.

{title("windows", "Windows", small=True)}

64-битная Windows 10 или 11.

1. Открой [релиз с установщиком]({WIN_RELEASE}) и скачай файл `setup.exe`. После установки Taggo сама обновится до последней версии.
2. Запусти его. Если появится синее окно «Windows защитила компьютер», нажми «Подробнее» → «Выполнить в любом случае».
3. Права администратора не нужны: Taggo ставится для текущего пользователя, ярлык появляется в «Пуске». Удалить её можно в «Параметры → Приложения».

> **Больше ничего ставить не нужно.** Python, ffmpeg и всё остальное уже внутри программы. Тональность и BPM на маке и на Windows считаются одинаково.

<br>

{title("updates", "Обновления и безопасность")}

Taggo проверяет обновления раз в сутки, а ещё по «Файл → Проверить обновления…». Загрузчик для YouTube обновляется тихо, а о новой версии программы сообщает полоска вверху окна: нажал «Обновить», и всё.

Каждое обновление подписано ключом разработчика. Без верной подписи программа его не поставит, так что подсунуть чужой код через обновление нельзя. Если что-то пошло не так, журнал лежит в «Файл → Открыть папку с журналами».

<br>

{title("source", "Исходный код и лицензия")}

Полный код каждой версии лежит в её релизе, в архиве «Source code», вместе со скриптами сборки для macOS и Windows.

Лицензия [GNU AGPL v3](LICENSE). Сторонние компоненты и их лицензии перечислены в [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

<br>

<details>
<summary><b>English</b></summary>

<br>

**Taggo** is a music tagger that does the work by itself. It finds tags (Apple Music, MusicBrainz, SoundCloud), covers and lyrics (Genius) and writes them into your files. It also downloads music from YouTube and SoundCloud, cuts mixes into tracks by their chapters, and detects key (Camelot) and BPM that rekordbox reads on import.

**macOS** (Apple Silicon, macOS 15+): from the [latest release]({R}/releases/latest) download the file ending in `.dmg`, open it and drag Taggo to Applications. On first launch allow it in System Settings → Privacy & Security → Open Anyway (the app is not notarized).

**Windows** (10/11, 64-bit): from the [installer release]({WIN_RELEASE}) download the file ending in `setup.exe` (per-user install, no admin rights; SmartScreen: More info → Run anyway). The app then updates itself.

Updates arrive by themselves and are signed with the developer's key. Full source code with build scripts is attached to every release. Licensed under the GNU AGPL v3.

</details>
'''
(ROOT / "README.md").write_text(text, encoding="utf-8")
print("README.md", len(text.splitlines()), "lines")
