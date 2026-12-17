# WreckBox

DJ library manager: your Spotify and YouTube playlists become one library; tracks are found, analysed
(BPM, key, energy), tagged and filed so Rekordbox and other DJ software see the right data.

| | Windows / Mac | Android (companion) |
|---|---|---|
| Spotify + YouTube playlist import | ✓ | ✓ |
| BPM / key / energy analysis | ✓ | ✓ |
| Writes title, artists, album, BPM, key, ISRC, cover into the files | ✓ | ✓ |
| Organises downloads into `Music/WreckBox/Tracks` ("Artist - Title.ext") | ✓ | ✓ (watches Download/) |
| Missing-track sync with download queue, retries and results | ✓ | – |
| Send tracks computer → phone over Wi-Fi (QR pairing) | ✓ (shares) | ✓ (receives) |
| Dropbox import | – | ✓ |
| In-app bug reports with screenshots | ✓ | ✓ |
| Update check | ✓ | ✓ |

## Layout

```
core/      Rust engine (decoding, analysis, tag writing) — shared by every platform, C ABI for Dart
app/       Flutter app (Windows, macOS, Android)
sidecar/   slsk_sync.py — the track sync helper (bundled with an embedded Python on desktop)
pod/       WreckBox Pod: an iPod nano as the screen and controls of a Raspberry Pi player (in development)
relay/     Cloudflare Worker: bug reports → GitHub issues (→ email)
docs/      Friend guide and release guide
.github/   CI: tests, Windows / Mac / Android builds, releases to the public releases repo
```

See [docs/HOW-WE-WORK.md](docs/HOW-WE-WORK.md) for branches, issues and versions, [docs/RELEASING.md](docs/RELEASING.md) to publish an update and [docs/FRIENDS.md](docs/FRIENDS.md) for the user guide.

## Development

```sh
cargo test --release --manifest-path core/Cargo.toml          # engine tests
cargo build --release --manifest-path core/Cargo.toml
core/target/release/wbcore compare "$HOME/Music/WreckBox/_cache/analysis.json"   # vs. Essentia results

cd app
WRECKBOX_CORE_LIB=../core/target/release/libwreckbox_core.dylib \
WRECKBOX_TEST_LIBRARY="$HOME/Music/DJ Library" flutter test   # tests run on a COPY of the library
../scripts/build-android-core.sh && flutter build apk --release
```

## License

MIT — see [LICENSE](LICENSE). Except the changes to Rockbox in `pod/rockbox-changes/` and `pod/ramboot.dfu`, which are GPL 2 or later
like Rockbox itself, and the fonts, which are under the SIL Open Font License.
