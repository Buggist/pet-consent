# Third-party notices

License split for this repository:

- Source code (`app/`, `tests/`, `tools/`, scripts, docs): **MIT**, see [LICENSE](LICENSE).
  That file is the verbatim MIT text and covers the source code only.
- Artwork and everything derived from it (`assets/`): **CC BY-NC-SA 4.0**, see
  [assets/LICENSE](assets/LICENSE). The README pictures under `docs/images/` are
  renders of that artwork, so they carry the same licence.
- Third-party components: listed below.

## Character / artwork / animations

- Character: **DeepSeek 娘 / 蓝色大肥鱼 (Whale Girl)**, a community fan creation.
  - Character license: **CC BY-NC-SA 4.0** — attribution, non-commercial,
    share-alike. <https://creativecommons.org/licenses/by-nc-sa/4.0/deed.zh-hans>
  - Original prototype "溟月" by Bilibili [@上善无形](https://space.bilibili.com/4456176).
  - DeepSeek maid version designed by Bilibili [@ZipZipPipe](https://space.bilibili.com/4168597).
- Animation source: [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)
  (code MIT; animation assets follow the character license above).
  The 10 clips used here were converted from that project's transparent WebM files
  to PNG frame sequences with ffmpeg; no frames were redrawn or generated.
- The "哦鲸鲸" meme image supplied by the user is **not** redistributed in this
  repository; it was used only as a visual reference. Its own license is unstated.
- The transparent avatar used for the tray icon (`assets/icons/avatar-transparent.png`)
  was supplied by the user. Its provenance is recorded by the user; the character
  itself remains under the CC BY-NC-SA 4.0 terms above. The tray variants are
  crops of that image, not a new character design.

This project is non-commercial. If you redistribute it, keep the attribution above
and do not sell it or use the character in commercial products.

## Software

- **PySide6 / Qt 6** — LGPL v3 / commercial. <https://www.qt.io/qt-for-python>
- **ffmpeg** — used at build time to decode WebM alpha; LGPL/GPL depending on the
  build. <https://ffmpeg.org/>
- **Pillow** — HPND license. Runtime dependency (screenshot downscaling and
  annotation) and also used by the asset tools.
- **PyInstaller** — GPL v2 with a bootloader exception that allows packaging
  proprietary/non-GPL applications; used only at build time to produce the
  release executable. <https://pyinstaller.org/>
- **pytest**, **requests** — development/test only.

## Trademarks

DeepSeek and the whale logo are trademarks of their respective owners. This is an
unofficial, fan-made desktop pet and is not affiliated with or endorsed by DeepSeek.
