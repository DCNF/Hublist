#!/usr/bin/env bash
# Download a pinned dcping release and verify its SHA-256 checksum.
#
# Usage: scripts/fetch-dcping.sh [output-path]
# Environment:
#   DCPING_VERSION  release tag to fetch (default: v0.27.0)
#   DCPING_BASE_URL override release download base URL
set -euo pipefail

VERSION="${DCPING_VERSION:-v0.27.0}"
OUT="${1:-./dcping}"
BASE_URL="${DCPING_BASE_URL:-https://github.com/DCNF/dcping/releases/download/${VERSION}}"

case "$(uname -s)" in
  Linux) os=linux ;;
  Darwin) os=darwin ;;
  *) echo "unsupported OS: $(uname -s)" >&2; exit 1 ;;
esac
case "$(uname -m)" in
  x86_64|amd64) arch=amd64 ;;
  arm64|aarch64) arch=arm64 ;;
  *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
esac

version_no_v="${VERSION#v}"
archive="dcping_${version_no_v}_${os}_${arch}.tar.gz"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

echo "Downloading ${archive} (${VERSION})..."
curl -fsSL --proto '=https' --tlsv1.2 -o "${tmp}/${archive}" "${BASE_URL}/${archive}"
curl -fsSL --proto '=https' --tlsv1.2 -o "${tmp}/checksums.txt" "${BASE_URL}/checksums.txt"

expected="$(awk -v name="${archive}" '$2 == name { print $1 }' "${tmp}/checksums.txt")"
if [ -z "${expected}" ]; then
  echo "no checksum entry for ${archive} in checksums.txt" >&2
  exit 1
fi
if command -v sha256sum >/dev/null 2>&1; then
  actual="$(sha256sum "${tmp}/${archive}" | awk '{ print $1 }')"
else
  actual="$(shasum -a 256 "${tmp}/${archive}" | awk '{ print $1 }')"
fi
if [ "${actual}" != "${expected}" ]; then
  echo "checksum mismatch for ${archive}: got ${actual}, want ${expected}" >&2
  exit 1
fi

tar -xzf "${tmp}/${archive}" -C "${tmp}"
if [ ! -f "${tmp}/dcping" ]; then
  echo "archive does not contain a dcping binary" >&2
  exit 1
fi
mkdir -p "$(dirname "${OUT}")"
install -m 0755 "${tmp}/dcping" "${OUT}"
echo "Installed ${VERSION} to ${OUT}"
"${OUT}" version
