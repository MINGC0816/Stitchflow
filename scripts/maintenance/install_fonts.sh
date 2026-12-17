#!/usr/bin/env bash
# Install CJK fonts and map the Windows family names Stitchflow's ASS uses.
# Run once per host after deployment; safe to re-run.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/../.."

sudo apt-get install -y -qq fonts-noto-cjk fonts-wqy-zenhei fontconfig
mkdir -p "$HOME/.config/fontconfig"
cp resources/fontconfig/fonts.conf "$HOME/.config/fontconfig/fonts.conf"
fc-cache -f >/dev/null
echo "Microsoft YaHei -> $(fc-match -f '%{family}' 'Microsoft YaHei')"
echo "SimSun          -> $(fc-match -f '%{family}' 'SimSun')"
