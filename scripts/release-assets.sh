#!/usr/bin/env bash
# Writes what a GitHub release offers besides the APK: the server as an archive, the client setup
# and the setup part of the release notes. Run by .github/workflows/android.yml.
#   scripts/release-assets.sh vX.Y.Z owner/repo <output directory>
set -euo pipefail

tag=$1 repo=$2 out=$3 version=${1#v}
cd "$(git rev-parse --show-toplevel)"
mkdir -p "$out"
# Always unpacks to switchboard/, so an update lands on the old version and Compose sees the same project.
git archive --format=tar.gz --prefix=switchboard/ -o "$out/switchboard-server-$version.tar.gz" "$tag" \
    AGENTS.md README.md LICENSE Dockerfile .dockerignore compose.yaml quickstart.sh connect \
    cli deploy skill switchboard web
cp scripts/client-setup.sh "$out/switchboard-client-setup.sh"
sed -e "s|@REPO@|$repo|g" -e "s|@TAG@|$tag|g" -e "s|@VERSION@|$version|g" .github/release-notes.md > "$out/notes.md"
