# WreckBox Pod

An iPod nano (3rd gen) as the screen and controls of a music player on a Raspberry Pi 5 with an IQaudIO DAC+.
The iPod runs Rockbox with a screen of our own in the WreckBox look; the Pi finds, streams and plays the music.

Sources: a folder of own music, WreckBox's music on an Android phone (USB), Spotify (Web Playback SDK, Premium) and YouTube Music (its own site, Premium).

## Where things are

| | |
|---|---|
| `pilink/` | The player on the Pi. `player.py` is the start; `library.py` own music, `phone.py` the phone, `services.py` Spotify and YouTube Music, `browser.py` the browser they play in, `web.py` the page for signing in, `audio.py` mpv |
| `pilink/fonts`, `pilink/theme` | Fonts and theme for the iPod (`stage.sh` adds them to a Rockbox folder) |
| `pilink/simtest.py`, `simsteps.py`, `sheet.py` | Runs the iPod's screen in Rockbox's simulator and takes screenshots |
| `pilink/old/` | Earlier stages |
| `rockbox-changes/` | Our changes to Rockbox: `apply.sh` puts them into a fresh copy, `save.sh` takes them out again. The screen is `new/apps/pilink.c`; the protocol is described at its top |
| `ramboot.dfu`, `update-and-run.sh` | Copies a build to the iPod, then starts it from memory |

## State on 2026-12-17 (development paused)

Works on the iPod, screen version 3: browsing and playing from all four sources, wheel as the only volume.

Done, tested in the simulator only, **screen version 4**: larger text, icons and covers, and albums as covers side by side.
It is not yet built for the iPod. `pilink/` already speaks version 4 and ignores an iPod with version 3; the player for version 3 is `pilink/old/player-v3.py` (covers were 112 and 28 pixels then, see `library.py`).

Next:
1. Build version 4 for the iPod, copy it over, try how smooth it is.
2. Loss of contact for about 20 s, seen once on 2026-12-17 after opening a list. Cause unknown.
3. "On this iPod": its own songs through the headphone jack when it is not docked, with "Save to iPod".
4. Permanent installation next to Apple's software. Rockbox for this iPod is experimental; back up first.
5. Start the player with the Pi.

## Building

The scripts expect this folder at `~/rockbox-dev`.

Rockbox needs its own ARM compiler (`rockbox/tools/rockboxdev.sh`, target `a`).

```sh
rockbox-changes/apply.sh
mkdir rockbox/build-nano3g-ro && cd rockbox/build-nano3g-ro
../tools/configure --target=ipodnano3g --type=n     # type s in build-sim for the simulator
# EXTRA_DEFINES in the Makefile: -DFTL_FORCE_READONLY   (Rockbox then never writes to the iPod's storage)
make && make fullzip                                 # unpack into stage-ro/, then pilink/stage.sh stage-ro
```

On the Pi: `apt install mpv adb chromium libwidevinecdm0 python3-mutagen python3-pil`, then

```sh
python3 -m venv --system-site-packages pilink/venv && pilink/venv/bin/pip install -r pilink/requirements.txt
pilink/venv/bin/python pilink/player.py --web PRIVATE-ADDRESS:8095
```

Sign-ins are kept in `~/.config/wreckbox-pod` and covers in `~/.cache/wreckbox-pod`. Neither belongs in this repository, nor do music, iPod backups or builds.

## Licences

- `rockbox-changes/`, `ramboot.dfu` and `pilink/old/pilink-v3.c`: GPL 2 or later, as Rockbox is. See `rockbox-changes/COPYING`. Source: <https://github.com/Rockbox/rockbox> at the commit in `rockbox-changes/BASE`, with these changes.
- Urbanist and Doto: SIL Open Font License, see `pilink/fonts`.
- The rest: MIT, like the rest of WreckBox.
