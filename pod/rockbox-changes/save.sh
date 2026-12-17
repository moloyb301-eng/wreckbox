#!/bin/bash
# save.sh: copies our changes out of ../rockbox into this folder
set -e; H=$(dirname "$(readlink -f "$0")"); cd "$H/../rockbox"
git rev-parse HEAD > "$H/BASE"; git diff --binary HEAD > "$H/changes.patch"; rm -rf "$H/new"; mkdir "$H/new"
git ls-files --others --exclude-standard | grep -E '^(apps|firmware|uisimulator)/' | xargs cp --parents -t "$H/new"
