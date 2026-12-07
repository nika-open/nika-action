#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
#
# install_nika.sh <version> — download the pinned nika release for this
# runner's platform, check it against the release's published SHA256SUMS,
# VERIFY its GitHub build provenance (the engine's release workflow at this
# exact tag) before extracting it, install into RUNNER_TEMP, append to
# GITHUB_PATH. An unverified curl|tar into CI is the supply-chain hole this
# action refuses to ship. Needs `gh` (preinstalled on GitHub-hosted runners)
# and GH_TOKEN.
set -euo pipefail

VERSION="${1:?usage: install_nika.sh <version, e.g. 0.98.0>}"
if [[ ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
  echo "::error::invalid engine version: ${VERSION}"
  exit 1
fi
if ! command -v gh > /dev/null; then
  echo "::error::gh is required to verify the nika build provenance (GitHub-hosted runners include it)"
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
mkdir -p "${DEST}"
cd "${DEST}"

curl -fsSL --retry 3 "${BASE}/${ASSET}" -o "${ASSET}"
curl -fsSL --retry 3 "${BASE}/SHA256SUMS" -o SHA256SUMS

# verify: exact line for our asset, checked with whatever checksum tool the
# runner has (linux: sha256sum · macos: shasum -a 256)
grep " ${ASSET}\$" SHA256SUMS > expected.sums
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
  identity=(--owner supernovae-st --signer-repo supernovae-st/nika)
else
  identity=(--repo nika-open/nika --signer-workflow nika-open/nika/.github/workflows/release.yml)
fi
if ! gh attestation verify "${ASSET}" "${identity[@]}" \
  --source-ref "refs/tags/v${VERSION}" --deny-self-hosted-runners > /dev/null; then
  echo "::error::the build provenance of ${ASSET} did not verify for v${VERSION}; refusing to install"
  exit 1
fi

tar xzf "${ASSET}"
chmod +x nika
echo "${DEST}" >> "${GITHUB_PATH:-/dev/null}"
echo "installed nika ${VERSION} (${PLATFORM}) → ${DEST}/nika (SHA256 and build provenance verified)"
"${DEST}/nika" --version
