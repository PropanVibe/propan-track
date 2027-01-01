<p align="right"><a href="README.ru.md">Читать по-русски</a></p>

<p align="center">
  <img src="data/dev.propan.Track.svg" width="84" height="84" alt="">
</p>

<h1 align="center">Propan Track</h1>

<p align="center">
  <strong>Music worth sharing</strong><br>
  Share what’s playing on Linux as a card with cover art or a single line of text.
</p>

<p align="center">
  <a href="https://github.com/PropanVibe/propan-track/releases/download/v1.0.0/propan-track_1.0.0-1_all.deb"><strong>Download for Debian 13</strong></a> &nbsp; · &nbsp; <a href="https://github.com/PropanVibe/propan-track/releases/tag/v1.0.0">Release notes for 1.0.0</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/card-night.webp">
    <img src="docs/images/card-day.webp" width="648" alt="A card ready to share. The cover is on the left, with the artist, song and album on a background that picks up the colours of the artwork.">
  </picture>
</p>

## From player to chat

Play a song in a music app or browser that supports MPRIS. Open Propan Track to see what’s playing.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/dark.webp">
    <img src="docs/images/en/light.webp" width="560" alt="Propan Track showing the same song with Copy text and Copy card below it.">
  </picture>
</p>

**Copy card** puts a 1920 × 1080 PNG on the clipboard. Wait for confirmation, then paste the card into your chat.

**Copy text** gives you a single line, like “Aveline — After Midnight”. Use the menu next to the button to include a link when the player provides one that Track can open.

**Song about to end?** Choose **Hold card** to keep it on screen as playback moves on. Use **Edit details…** to fix a title or artist on the card. The audio file and its tags stay untouched.

<details>
<summary><strong>Choose a player, copy a selection or save the cover</strong></summary>

- If the header shows a source menu, use it to choose a player. Some sources provide only a title.
- Select text and press <kbd>Ctrl</kbd> + <kbd>C</kbd> to copy it. Press <kbd>Esc</kbd> to clear the selection. If the card is held, press <kbd>Esc</kbd> again to return to the current track.
- Open the menu next to **Copy card** to save the PNG. Once the cover loads, you can also copy or save it separately. Track may scale down large images and shows a record if the cover is unavailable.

</details>

<details>
<summary><strong>View both examples at full size</strong></summary>

| Song | App window | Exported card |
| --- | --- | --- |
| Aveline — After Midnight | [Dark theme](docs/images/en/dark.webp) | [Coastal road](docs/images/card-night.webp) |
| North Avenue — Summer Rain | [Light theme](docs/images/en/light.webp) | [Red poppy](docs/images/card-day.webp) |

This page shows a different song for each theme. In Track, the cover sets the colour of the card. Both songs are fictional and the artwork is AI-generated.

</details>

## Installation

Tested on **Debian 13 with GNOME on Wayland**. Track follows your system language and supports English, Russian, German, Spanish and French.

1. [Download the Debian package](https://github.com/PropanVibe/propan-track/releases/download/v1.0.0/propan-track_1.0.0-1_all.deb). Close Track if it’s running.
2. Double-click the `.deb` in Files. In GNOME Software, select **Install** and confirm with administrator credentials.
3. Open **Propan Track** from the applications menu.

<details>
<summary><strong>Verify the downloads and install with APT</strong></summary>

To verify the files before installation, save the [Debian package](https://github.com/PropanVibe/propan-track/releases/download/v1.0.0/propan-track_1.0.0-1_all.deb), [propan-track-1.0.0-src.tar.gz](https://github.com/PropanVibe/propan-track/releases/download/v1.0.0/propan-track-1.0.0-src.tar.gz) and [SHA256SUMS](https://github.com/PropanVibe/propan-track/releases/download/v1.0.0/SHA256SUMS) in one folder. Use the linked source archive. GitHub’s automatic source downloads have different checksums.

Run this command in that folder.

```sh
sha256sum --check --strict SHA256SUMS
```

If both files pass, close Track and install the package. The second command shows the installed version.

```sh
sudo apt install ./propan-track_1.0.0-1_all.deb
dpkg-query -W propan-track
```

</details>

<details>
<summary><strong>Set a keyboard shortcut</strong></summary>

Choose **Keyboard shortcut…**, press and release a combination with Super, Ctrl or Alt, then choose **Apply**. To remove it, choose **Disable shortcut** and **Apply**. GNOME may show a notification instead of focusing an existing window, especially on another workspace or over a fullscreen app.

The shortcut requires a Track launcher in the GNOME applications menu, GNOME Settings Daemon and `gtk-launch` from `libgtk-3-bin`. Running from source does not create a launcher. [Check which copy it opens](docs/development.md#ярлык-и-запуск).

</details>

<details>
<summary><strong>Uninstall Track</strong></summary>

Disable the shortcut in Track if you no longer need it, then close the app. In GNOME Software, open **Installed**, find Propan Track and select the trash button. If the app isn’t listed, run `sudo apt remove propan-track`.

You can delete the installer after installation. Removing Track leaves your personal files and GNOME settings in place.

</details>

## About this project

Track may download cover art automatically. Keep your system libraries up to date and save images in a private folder.

<details>
<summary><strong>Privacy and the clipboard</strong></summary>

Track reads the player name, playback status, title, artists, album, duration, track ID, link and cover location from the desktop session bus. It may read a local cover or fetch one automatically over HTTP or HTTPS. The server can see your IP address, app version and requested path, including any identifiers in query parameters. Track opens the source or sends a search based on the track details to Google only when you choose that action from the text menu.

Other apps and clipboard managers may retain copied text, links, versions or PNGs. Clipboard access after you quit depends on your session.

</details>

<details>
<summary><strong>Security and reporting a vulnerability</strong></summary>

Track uses libraries provided by your Linux distribution. Install security updates through your system package manager. Save PNGs in a private folder where other people cannot create or change files.

You decide whether to install and use Track. It is provided “as is”, without warranty, to the extent permitted by applicable law. See [sections 6 and 7 of MPL-2.0](LICENSE).

To report a possible vulnerability, send a private email to the address on the [contact page](https://propanvibe.github.io/#contact) with the subject “Propan Track security”. Include the version and a brief description. Keep details out of public discussions. Leave out passwords, tokens, personal files and full logs. Agree on a way to share sensitive information first.

</details>

<details>
<summary><strong>Run from source and build a package</strong></summary>

Install the runtime packages listed under `Depends` in [debian/control](debian/control) and `gettext`. Skip `${misc:Depends}`, a build variable. In the project directory, run

```sh
./scripts/catalogs.py build
./Launch
```

Without compiled translations, Track runs in English. After the build, Track follows your system language and includes English, Russian, German, Spanish and French.

In **About**, you can copy the version or choose **Source code** to open the [project on GitHub](https://github.com/PropanVibe/propan-track). The [developer guide in Russian](docs/development.md) covers translations, tests and building a package from source.

</details>

For feedback, bug reports and permission requests, [contact the developer](https://propanvibe.github.io/#contact). Include the app version and your desktop environment for bug reports. Remove private file paths and media links from logs before sharing.

## License

Developed by **PropanVibe**. © 2026 Propan.

[MPL-2.0](LICENSE) covers the code, scripts, tests, translations, the Track app icon, desktop entry, documentation text and packaging.

<details>
<summary><strong>Branding and third-party materials</strong></summary>

The [PropanVibe wing](BRANDING.md) has separate terms. You can show it in articles, reviews, tutorials, videos and thumbnails, including on monetized websites. Other uses on third-party websites, such as a site logo or favicon, require prior written permission unless this policy expressly permits them. Including the wing in an independent software product or distributing a fork as a separate product with the wing requires prior written permission. You may keep the original files in a source fork for review or collaboration and mirror unmodified official releases with their notices. The policy text and the six WebP examples remain documentation under MPL-2.0.

Only the contents of the [AppStream MetaInfo file](data/dev.propan.Track.metainfo.xml), including its translations, are under CC0-1.0. System libraries, fonts, theme icons and external media retain their own terms.

</details>

> This Source Code Form is subject to the terms of the Mozilla Public
> License, v. 2.0. If a copy of the MPL was not distributed with this
> file, You can obtain one at https://mozilla.org/MPL/2.0/.
