#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
"${SHADOW_SETUP_PYTHON:-python3}" -m office_pack --destination vendor/libreoffice
