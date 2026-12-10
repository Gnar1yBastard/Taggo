# Сторонние компоненты Taggo / Third-party components

Taggo распространяется под лицензией GNU AGPL v3 (файл `LICENSE`). Внутри `Taggo.app` лежат перечисленные ниже компоненты, каждый под своей лицензией.

Taggo is licensed under the GNU AGPL v3 (see `LICENSE`). `Taggo.app` bundles the components below, each under its own license.

| Компонент | Версия | Лицензия | Исходный код |
|---|---|---|---|
| Python | 3.12 | PSF License | https://www.python.org/downloads/source/ |
| PyQt6 | 6.12.0 | GPL-3.0-only | https://www.riverbankcomputing.com/software/pyqt/ |
| Qt 6 (PyQt6-Qt6) | 6.12.0 | LGPL-3.0 | https://download.qt.io/official_releases/qt/ |
| essentia (своя облегчённая сборка, macOS) | 2.1-beta6-dev, коммит df27f949 | AGPL-3.0-only | https://github.com/MTG/essentia/tree/df27f949d7827a43b4afc216fd5c788454b0f8a4 |
| KissFFT (внутри essentia) | из того же коммита | BSD-3-Clause | https://github.com/mborgerding/kissfft |
| Eigen (только заголовки при сборке essentia) | 5.0.1 | MPL-2.0 | https://gitlab.com/libeigen/eigen |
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

В Windows-версии родной essentia и numpy нет. DJ mode там работает через essentia.js 0.1.3 (та же essentia, собранная в WebAssembly; AGPL-3.0; исходники https://github.com/MTG/essentia.js), её запускает встроенный deno. Файлы лежат в `src/essentia_js` без изменений, текст лицензии там же.

## Сборка essentia / How essentia is built

С версии 1.0.7 маковская Taggo несёт свою сборку essentia без внешних библиотек: БПФ считает KissFFT (BSD, лежит в исходниках essentia), Eigen нужен только при компиляции. Старой сборки с PyPI (с FFmpeg 2.8, x264, x265, FFTW, SDL, TagLib и др.) в программе больше нет. Исходники essentia — коммит по ссылке выше, без изменений; как собрать — `tools/build-essentia.sh` в архиве исходников Taggo.

Since 1.0.7 the macOS build ships its own essentia with no external libraries (KissFFT for the FFT, Eigen headers at compile time only), built from the unmodified essentia commit linked above with `tools/build-essentia.sh`. The PyPI wheel and the libraries it bundled are no longer included.
