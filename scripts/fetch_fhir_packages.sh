#!/bin/sh
# Download the pinned FHIR packages listed in infrastructure/packages/packages.lock and verify SHA-256.
set -eu
dir="$(cd "$(dirname "$0")/../infrastructure/packages" && pwd)"
grep -v '^#' "$dir/packages.lock" | while read -r name version sha; do
  file="$dir/$name-$version.tgz"
  [ -f "$file" ] || curl -sSfL -o "$file" "https://packages.fhir.org/$name/$version"
  actual="$(shasum -a 256 "$file" | cut -d' ' -f1)"
  if [ "$actual" != "$sha" ]; then echo "SHA-256 mismatch for $file: $actual" >&2; rm -f "$file"; exit 1; fi
  echo "ok $name#$version"
done
