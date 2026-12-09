# Сторонние компоненты Taggo / Third-party components

Taggo распространяется под лицензией GNU AGPL v3 (файл `LICENSE`). Внутри `Taggo.app` лежат перечисленные ниже компоненты, каждый под своей лицензией.

Taggo is licensed under the GNU AGPL v3 (see `LICENSE`). `Taggo.app` bundles the components below, each under its own license.

| Компонент | Версия | Лицензия | Исходный код |
|---|---|---|---|
| Python | 3.12 | PSF License | https://www.python.org/downloads/source/ |
| PyQt6 | 6.12.0 | GPL-3.0-only | https://www.riverbankcomputing.com/software/pyqt/ |
| Qt 6 (PyQt6-Qt6) | 6.12.0 | LGPL-3.0 | https://download.qt.io/official_releases/qt/ |
| essentia | 2.1b6.dev1389 | AGPL-3.0-only | https://github.com/MTG/essentia |
| numpy | 2.5.5 | BSD-3-Clause и др. | https://github.com/numpy/numpy |
| mutagen | 1.48.1 | GPL-2.0-or-later | https://github.com/quodlibet/mutagen |
| yt-dlp | 2026.12.06 | Unlicense | https://github.com/yt-dlp/yt-dlp |
| yt-dlp-ejs | 0.9.0 | Unlicense, MIT, ISC | https://github.com/yt-dlp/ejs |
| FFmpeg для macOS (ffmpeg, ffprobe) | 9.0.2 | LGPL-2.1-or-later | https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz |
| FFmpeg для Windows (сборка BtbN, LGPL) | 9.1 | LGPL-2.1-or-later | https://github.com/BtbN/FFmpeg-Builds |
| Deno | 2.9.9 | MIT | https://github.com/denoland/deno |
| pycryptodomex | 3.24.2 | BSD, Public Domain | https://github.com/Legrandin/pycryptodome |
| certifi | 2026.11.20 | MPL-2.0 | https://github.com/certifi/python-certifi |
| requests | 2.34.2 | Apache-2.0 | https://github.com/psf/requests |
| urllib3 | 2.8.0 | MIT | https://github.com/urllib3/urllib3 |
| websockets | 17.4 | BSD-3-Clause | https://github.com/python-websockets/websockets |
| brotli | 1.2.1 | MIT | https://github.com/google/brotli |
| charset-normalizer, idna, six, PyYAML | — | MIT, BSD-3-Clause | PyPI |

## FFmpeg

FFmpeg собран из официальных исходников без `--enable-gpl` и `--enable-nonfree`, статически, без внешних библиотек:

```
./configure --enable-static --disable-shared --disable-doc --disable-ffplay --disable-sdl2 \
  --disable-xlib --disable-libxcb --disable-debug \
  --extra-cflags="-mmacosx-version-min=13.0" --extra-ldflags="-mmacosx-version-min=13.0"
```

FFmpeg is built from the official source above, LGPL only (no `--enable-gpl`, no `--enable-nonfree`), with the configure line shown.

В Windows-версии essentia и numpy нет (DJ mode там пока выключен).

## Библиотеки внутри essentia / Libraries bundled by essentia

Сборка essentia с PyPI несёт свои библиотеки в `essentia/.dylibs`: FFTW (GPL-2.0-or-later), старый FFmpeg 2.8 с x264 и x265 (GPL-2.0-or-later), TagLib (LGPL-2.1), libsamplerate (BSD-2-Clause), Chromaprint (LGPL-2.1), libyaml (MIT), OpenSSL (Apache-2.0), SDL (zlib/LGPL), Opus, Vorbis, Ogg, Theora, Speex, VPX (BSD), LAME (LGPL), opencore-amr (Apache-2.0), vo-aacenc (Apache-2.0), FreeType, fontconfig, HarfBuzz, FriBidi, libass, GLib, PCRE2, libpng, liblzma, snappy, graphite2, libunibreak, gettext. Их исходники доступны в соответствующих проектах.

The essentia wheel from PyPI ships its own copies of the libraries above in `essentia/.dylibs`; their sources are available from the respective projects.
