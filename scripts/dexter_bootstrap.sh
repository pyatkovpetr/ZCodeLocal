#!/bin/sh
# macOS 有时没有 Python；仅在用户确认后准备应用私有的固定版本解释器。
set -eu
[ "$#" -eq 3 ] && [ "$1" = '--root' ] && [ "$3" = 'install' ] || exit 64
root=$2
case "$root" in /*) ;; *) exit 64 ;; esac
[ "$(/usr/bin/uname -s)" = 'Darwin' ] && [ "$(/usr/bin/uname -m)" = 'arm64' ] || exit 69
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
script="$script_dir/dexter_runtime.py"
[ -f "$script" ] || exit 66
umask 077
mkdir -p "$root/bootstrap"
# 已存在 Python 仅用于运行可信 stdlib 安装器；模型环境仍由安装器固定版本。
if command -v python3 >/dev/null 2>&1 && python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
  exec python3 -I "$script" --root "$root" install
fi
version=cpython-3.13.12-20260211
python="$root/bootstrap/$version/python/bin/python3.13"
if [ ! -x "$python" ]; then
  printf '%s\n' '{"type":"progress","stage":"python","message":"Preparing managed Python 3.13"}'
  work=$(/usr/bin/mktemp -d "$root/bootstrap/download.XXXXXXXX")
  trap '/bin/rm -rf "$work"' EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
  archive="$work/python.tar.gz"
  /usr/bin/curl --fail --location --proto '=https' --tlsv1.2 --connect-timeout 30 --max-time 1200 --retry 2 --output "$archive" 'https://github.com/astral-sh/python-build-standalone/releases/download/20260211/cpython-3.13.12%2B20260211-aarch64-apple-darwin-install_only_stripped.tar.gz'
  digest=$(/usr/bin/shasum -a 256 "$archive")
  [ "${digest%% *}" = fdf98aad59d6fb99a0fc42a0392956bd7f246793003c1789b798f20e38b8ae75 ] || { printf '%s\n' 'Managed Python checksum mismatch' >&2; exit 65; }
  mkdir "$work/extracted"
  /usr/bin/tar -xzf "$archive" -C "$work/extracted"
  [ -x "$work/extracted/python/bin/python3.13" ] || exit 65
  # Main 串行化安装；不覆盖现有 runtime，失败时保留上次版本。
  [ ! -e "$root/bootstrap/$version" ] || { printf '%s\n' 'Managed Python destination already exists; repair required' >&2; exit 73; }
  /bin/mv "$work/extracted" "$root/bootstrap/$version"
  /bin/rm -rf "$work"
  trap - EXIT INT TERM
fi
exec "$python" -I "$script" --root "$root" install
