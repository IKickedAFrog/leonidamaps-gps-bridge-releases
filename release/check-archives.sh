#!/usr/bin/env bash
# Compare exactly the three expected downloads in canonical SHA256SUMS order.
set -euo pipefail
expected=${1:?Pass the reviewed SHA256SUMS file}
downloads=${2:?Pass the directory containing the three release archives}
observed=$(cd -- "$downloads" && sha256sum -- \
    LeonidaMapsGPS-Linux-x64.tar.gz \
    LeonidaMapsGPS-Windows-x64.zip \
    LeonidaMapsGPS-source.zip)
if ! printf '%s\n' "$observed" | cmp -s -- "$expected" -; then
    echo 'Release archives differ from the reviewed SHA256SUMS file.' >&2
    exit 1
fi
echo 'All three downloads match the reviewed release checksums.'
