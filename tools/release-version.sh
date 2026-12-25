#!/usr/bin/env bash
# Turn a release tag into Android version values, one key=value per line:
#   tools/release-version.sh v1.2.3-beta.1
#   name=1.2.3-beta.1  code=10203  prerelease=true
# PATCH may be left out (v1.2 is 1.2, code 10200).
# versionCode = MAJOR*10000 + MINOR*100 + PATCH, so MINOR and PATCH must stay below 100.
set -euo pipefail
tag="${1:?usage: release-version.sh vMAJOR.MINOR[.PATCH][-suffix]}"
name="${tag#v}"
core="${name%%-*}"
if [[ "$tag" != v* || ! "$core" =~ ^(0|[1-9][0-9]*)\.([0-9]|[1-9][0-9])(\.([0-9]|[1-9][0-9]))?$ ]]; then
    echo "::error::Tag $tag is not vMAJOR.MINOR[.PATCH][-suffix] (MINOR and PATCH 0-99)" >&2
    exit 1
fi
code=$(( BASH_REMATCH[1] * 10000 + BASH_REMATCH[2] * 100 + ${BASH_REMATCH[4]:-0} ))
if (( code < 1 || code > 2100000000 )); then
    echo "::error::Tag $tag gives versionCode $code, outside Android's 1..2100000000" >&2
    exit 1
fi
echo "name=$name"
echo "code=$code"
[[ "$name" == *-* ]] && echo "prerelease=true" || echo "prerelease=false"
