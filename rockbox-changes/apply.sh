#!/bin/bash
# apply.sh: puts our changes into a fresh ../rockbox at the commit in BASE
set -e; H=$(dirname "$(readlink -f "$0")"); R=${1:-$H/../rockbox}
[ -d "$R" ] || git clone --filter=blob:none https://github.com/Rockbox/rockbox.git "$R"
cd "$R"; git checkout "$(cat "$H/BASE")"; git apply --binary "$H/changes.patch"; cp -r "$H/new/." .
