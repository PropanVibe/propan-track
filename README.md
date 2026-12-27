# Propan Track

[Русский](README.ru.md) · [Source code](https://github.com/PropanVibe/propan-track)

**Music worth sharing.** Turn the song playing on your Linux desktop into a card you can paste into a chat. Need just the artist and title? Copy both in one click.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/en/dark.webp">
  <img src="docs/images/en/light.webp" width="840" alt="Propan Track shows the cover, artist, song title and album. Copy text and Copy card are the two main actions.">
</picture>

## Share a song

1. Start a song in a compatible player or browser. Track follows playback through MPRIS. If the header shows a source menu, use it to choose a player. Some sources provide only a title.
2. Choose **Copy card**. Wait for confirmation, then paste the 1920 × 1080 PNG into a message.
3. For a single line of text, choose **Copy text**. If the player provides a usable link, the menu next to the button lets you include it.

<details>
<summary>See an exported card</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/card-night.webp">
  <img src="docs/images/card-day.webp" width="840" alt="A preview of the exported card with the cover on the left and track details on a background tinted by the artwork.">
</picture>

The card shows the song in the window above. Open either pair at full size to see the details.

- **North Avenue — Summer Rain** · [Light window](docs/images/en/light.webp) and [card with a poppy](docs/images/card-day.webp)
- **Aveline — After Midnight** · [Dark window](docs/images/en/dark.webp) and [card with a coastal road](docs/images/card-night.webp)

Both songs are fictional. The artwork is AI-generated. The page theme selects the example here. In Track, the cover determines the card colour.

</details>

- Select text and press Ctrl+C to copy a fragment. Press Esc to clear the selection. If the card is held, press Esc again to return to the current track.
- **Hold card** keeps the current song on screen while playback moves on.
- **Edit details…** changes this card only. The audio file and its tags stay untouched.
- The menu next to **Copy card** lets you save the card. Once the cover loads, you can copy or save it separately. Track may scale down large images and shows a record if the cover is unavailable.

## Install on Debian

The release bundle pairs the Debian package with `propan-track-1.0.0-src.tar.gz` and `SHA256SUMS`. Keep the files together and run `sha256sum -c SHA256SUMS` to check them before installing.

On Debian 13 with GNOME on Wayland, close Track before installing or upgrading. From the directory containing the verified package, run

```sh
sudo apt install ./propan-track_1.0.0-1_all.deb
dpkg-query -W propan-track
```

Open Propan Track from the applications menu. To uninstall, disable the keyboard shortcut in Track first if you no longer need it, then close Track. Use `sudo apt remove propan-track` or open **Installed** in GNOME Software and remove Propan Track if listed. You do not need the original installer. Removing the package leaves your personal files and GNOME settings in place.

## Run from source

The target desktop is Debian 13 with GNOME on Wayland. Install the runtime packages listed under `Depends` in [debian/control](debian/control) and `gettext`. Skip `${misc:Depends}`, a build variable. In the project directory, run

```sh
./scripts/catalogs.py build
./Launch
```

Without compiled translations, Track runs in English. After the build, Track follows your system language and includes English, Russian, German, Spanish and French.

In **About**, you can copy the version or choose **Source code** to open the project on GitHub. The [developer guide in Russian](docs/development.md) covers translations, tests and building a package from source.

## Keyboard shortcut

The shortcut requires a Track launcher in the GNOME applications menu, GNOME Settings Daemon and `gtk-launch` from `libgtk-3-bin`. Running from source does not create a launcher. [Check which copy it opens](docs/development.md#ярлык-и-запуск).

Choose **Keyboard shortcut…**, press and release a combination with Super, Ctrl or Alt, then choose **Apply**. To remove it, choose **Disable shortcut** and **Apply**. GNOME may show a notification instead of focusing an existing window, especially on another workspace or over a fullscreen app.

## Privacy

Track reads the player name, playback status, title, artists, album, duration, track ID, link and cover location from the desktop session bus. It may read a local cover or fetch one automatically over HTTP or HTTPS. The server can see your IP address, app version and requested path, including any identifiers in query parameters. Track opens the source or sends a search based on the track details to Google only when you choose that action from the text menu.

Other apps and clipboard managers may retain copied text, links, versions or PNGs. Clipboard access after you quit depends on your session.

## Security and system dependencies

Track uses libraries provided by your Linux distribution. Install security updates through your system package manager. Save PNGs in a private folder where other people cannot create or change files.

You decide whether to install and use Track. It is provided “as is”, without warranty, to the extent permitted by applicable law. See [sections 6 and 7 of MPL-2.0](LICENSE).

To report a possible vulnerability, email [propanvibe@gmail.com](mailto:propanvibe@gmail.com) with the subject “Propan Track security”. Include the version and a brief description. Keep details out of public discussions. Leave out passwords, tokens, personal files and full logs. Agree on a way to share sensitive information first.

## Contact

For feedback, bug reports and permission requests, email [PropanVibe](mailto:propanvibe@gmail.com). Include the app version and your desktop environment for bug reports. Remove private file paths and media links from logs before sharing.

## License

Developed by **PropanVibe**. © 2026 Propan.

[MPL-2.0](LICENSE) covers the code, scripts, tests, translations, the Track app icon, desktop entry, documentation text and packaging.

The [PropanVibe wing](BRANDING.md) has separate terms. You can show it in articles, reviews, tutorials, videos and thumbnails, including on monetized websites. Other uses on third-party websites, such as a site logo or favicon, require prior written permission unless this policy expressly permits them. Including the wing in an independent software product or distributing a fork as a separate product with the wing requires prior written permission. You may keep the original files in a source fork for review or collaboration and mirror unmodified official releases with their notices. The policy text and the six WebP examples remain documentation under MPL-2.0.

Only the contents of the [AppStream MetaInfo file](data/dev.propan.Track.metainfo.xml), including its translations, are under CC0-1.0. System libraries, fonts, theme icons and external media retain their own terms.

> This Source Code Form is subject to the terms of the Mozilla Public
> License, v. 2.0. If a copy of the MPL was not distributed with this
> file, You can obtain one at https://mozilla.org/MPL/2.0/.
