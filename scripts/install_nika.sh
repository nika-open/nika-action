#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# install_nika.sh <version> — download the pinned nika release for this
# runner's platform, check it against the release's published SHA256SUMS,
# verify its GitHub build provenance (the engine's release workflow at this
# exact tag) before extracting it, install into RUNNER_TEMP, append to
# GITHUB_PATH. An engine is installed only when both checks pass. Needs gh
# 2.68.0 or later (GitHub-hosted runners include it) and GH_TOKEN.
set -euo pipefail

VERSION="${1:?usage: install_nika.sh <version, e.g. 0.126.1>}"
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
  echo "::error::invalid engine version: ${VERSION}"
  exit 1
fi

# Releases before 0.105.0 carry no build attestation, and 0.106.0 and
# 0.106.1 none made at their release tag: none of them can be verified.
unverifiable() {
  awk -v v="$1" 'BEGIN {
    split(v, a, ".")
    exit !(a[1] == 0 && (a[2] < 105 || a[2] == 106))
  }'
}
if unverifiable "$VERSION"; then
  echo "::error::nika ${VERSION} has no build provenance this action can verify; set engine-version to 0.105.0, or to 0.107.0 or later"
  exit 1
fi

if ! command -v gh > /dev/null; then
  echo "::error::gh is required to verify the nika build provenance (GitHub-hosted runners include it)"
  exit 1
fi
# `gh attestation verify --source-ref` first ships in gh 2.68.0.
gh_version="$({ gh --version 2> /dev/null || true; } | sed -n '1s/^gh version \([0-9][0-9]*\.[0-9][0-9]*\.[0-9][0-9]*\).*/\1/p')"
IFS=. read -r gh_major gh_minor _ <<< "${gh_version:-0.0.0}"
if [ "$gh_major" -lt 2 ] || { [ "$gh_major" -eq 2 ] && [ "$gh_minor" -lt 68 ]; }; then
  echo "::error::nika-action needs gh 2.68.0 or later to verify the engine (found ${gh_version:-an unreadable version}); upgrade gh on this runner"
  exit 1
fi

case "$(uname -s)/$(uname -m)" in
  Linux/x86_64)   PLATFORM="linux-x64" ;;
  Linux/aarch64)  PLATFORM="linux-arm64" ;;
  Darwin/arm64)   PLATFORM="macos-arm64" ;;
  Darwin/x86_64)  PLATFORM="macos-x64" ;;
  *) echo "::error::unsupported runner platform: $(uname -s)/$(uname -m)"; exit 1 ;;
esac

ASSET="nika-${PLATFORM}-${VERSION}.tar.gz"
BASE="https://github.com/nika-open/nika/releases/download/v${VERSION}"
DEST="${RUNNER_TEMP:-/tmp}/nika-bin"
# A folder left by an earlier install on a reused runner starts empty, so
# only this release's files can end up on the PATH.
rm -rf "${DEST}"
mkdir -p "${DEST}"
cd "${DEST}"

curl -fsSL --retry 3 "${BASE}/${ASSET}" -o "${ASSET}"
curl -fsSL --retry 3 "${BASE}/SHA256SUMS" -o SHA256SUMS

# verify: the line naming exactly our asset, in text or binary mode
# (`<hash>  name` or `<hash> *name`), checked with whatever checksum tool the
# runner has (linux: sha256sum · macos: shasum -a 256)
awk -v asset="${ASSET}" '$2 == asset || $2 == "*" asset' SHA256SUMS > expected.sums
if [ ! -s expected.sums ]; then
  echo "::error::${ASSET} is not listed in the release's SHA256SUMS; refusing to install"
  exit 1
fi
if command -v sha256sum > /dev/null; then
  sha256sum -c expected.sums
else
  shasum -a 256 -c expected.sums
fi

# Releases up to 0.124.4 were built and signed in supernovae-st/nika; GitHub
# serves their attestations under that organization.
signed_before_move() {
  awk -v v="$1" 'BEGIN {
    split(v, a, ".")
    exit !(a[1] == 0 && (a[2] < 124 || (a[2] == 124 && a[3] + 0 <= 4)))
  }'
}
if signed_before_move "$VERSION"; then
  identity=(--owner supernovae-st --signer-workflow supernovae-st/nika/.github/workflows/release.yml)
else
  identity=(--repo nika-open/nika --signer-workflow nika-open/nika/.github/workflows/release.yml)
fi
if ! gh attestation verify "${ASSET}" "${identity[@]}" \
  --source-ref "refs/tags/v${VERSION}" --deny-self-hosted-runners > /dev/null; then
  echo "::error::the build provenance of ${ASSET} did not verify for v${VERSION}; refusing to install"
  exit 1
fi

tar --no-same-owner -xzf "${ASSET}"
if [ -L nika ] || [ ! -f nika ]; then
  echo "::error::${ASSET} holds no regular file named nika; refusing to install"
  exit 1
fi
chmod +x nika
echo "${DEST}" >> "${GITHUB_PATH:-/dev/null}"
echo "installed nika ${VERSION} (${PLATFORM}) → ${DEST}/nika (SHA256 and build provenance verified)"
# The engine needs no GitHub token to print its version.
env -u GH_TOKEN "${DEST}/nika" --version
