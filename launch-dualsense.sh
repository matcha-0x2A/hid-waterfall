#!/usr/bin/env bash
# Launch Packetry and one waterfall window for every reports[] entry in a profile.
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
profile="${1:-dualsense-hid.json}"

if [[ ! -f "$profile" ]]; then
    printf 'Profil introuvable : %s\n' "$profile" >&2
    exit 2
fi
if [[ ! -x ./packetry-bridge/target/debug/packetry ]]; then
    printf 'Bridge Packetry absent : compile packetry-bridge avec cargo build.\n' >&2
    exit 2
fi

PACKETRY_HID_CONFIG="$profile" ./packetry-bridge/target/debug/packetry \
    | python3 ./hid_waterfall.py --source packetry-json --profile "$profile"
