# Third-party notices

SwiftGrab is built with open-source software. Each component below keeps
its own licence; those licences apply to that component.

| Component | Version | What it does in SwiftGrab | Licence |
|---|---|---|---|
| FFmpeg / FFprobe (essentials build by gyan.dev) | gyan.dev "release essentials" build current at SwiftGrab build time (run `ffmpeg -version` for the exact build) | Merges separate HD video/audio streams into one MP4; MP3 extraction | GNU GPL v3 |
| yt-dlp | 2026.12.12 | Finds the video/audio streams behind a page link | Unlicense (public domain) |
| pywebview | 5.3.2 | Native app window | BSD-3-Clause |
| pystray | 0.19.5 | System tray icon | LGPL v3 |
| Pillow | 11.1.0 | Tray icon image handling | HPND (MIT-CMU style) |
| Python | bundled by PyInstaller | Runtime | PSF Licence |
| PyInstaller (bootloader) | 6.11.1 | Packs the app into SwiftGrab.exe | GPL v2-or-later with the PyInstaller bootloader exception |

## FFmpeg

SwiftGrab ships `ffmpeg.exe` and `ffprobe.exe` as separate, unmodified
programs and runs them as external processes; SwiftGrab's own code is not
linked against them. The bundled build is the "essentials" build from
gyan.dev, which is licensed under the GNU General Public License,
version 3 (it includes GPL components such as x264/x265).

- Licence text: shipped with the app as `licenses/FFmpeg-LICENSE.txt`
  (the full GNU GPL v3 text).
- Source code: https://ffmpeg.org/download.html and
  https://www.gyan.dev/ffmpeg/builds/ — SwiftGrab bundles the
  unmodified gyan.dev "release essentials" build current at build
  time; `ffmpeg -version` prints the exact version and build
  configuration of the copy you received.

## Source for the other components

- yt-dlp: https://github.com/yt-dlp/yt-dlp
- pywebview: https://github.com/r0x0r/pywebview
- pystray: https://github.com/moses-palmer/pystray
- Pillow: https://github.com/python-pillow/Pillow
- Python: https://www.python.org
- PyInstaller: https://pyinstaller.org
