#!/bin/bash
# stage.sh DIR: adds the WreckBox fonts, backdrop and settings to a Rockbox folder
set -e; P=$(dirname "$(readlink -f "$0")"); R=$1/.rockbox; test -d "$R"; mkdir -p "$R"/{fonts,backdrops,themes}
cp "$P"/fonts/*.fnt "$R/fonts/"; cp "$P/theme/wreckbox.bmp" "$R/backdrops/"; cp "$P/theme/wreckbox.cfg" "$R/themes/"; cp "$P/theme/wreckbox.cfg" "$R/config.cfg"
