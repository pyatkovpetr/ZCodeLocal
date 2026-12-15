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
attempt=0
bytes=0
delay=0
mode=download
status=000
work=
child=
metadata() {
  printf '"download":{"artifact":"python","downloadedBytes":%s,"totalBytes":null,"attempt":%s,"maxAttempts":6,"retryAfterMs":%s,"mode":"%s"}' "$bytes" "$attempt" "$((delay * 1000))" "$mode"
}
fail() {
  printf '{"type":"result","version":1,"action":"install","ok":false,"errorCode":"%s","error":"%s",' "$1" "$2"
  case "$status" in [1-5][0-9][0-9]) printf '"httpStatus":%s,' "$status" ;; esac
  metadata
  printf '}\n'
  exit 1
}
cleanup() {
  # 临时提取目录归本次操作所有；持久 partial 不属于清理范围。
  if [ -n "$work" ]; then /bin/rm -rf -- "$work"; fi
}
cancel() {
  trap '' INT TERM
  if [ -n "$child" ]; then kill "$child" 2>/dev/null || :; wait "$child" 2>/dev/null || :; fi
  fail cancelled 'Setup cancelled; retry to resume the managed Python download.'
}
trap cleanup EXIT
trap cancel INT TERM
# 逐段拒绝符号链接（包括悬空链接），不先 mkdir 或解析为链接目标。
safe_path() {
  rest=${1#/}
  prefix=
  while [ -n "$rest" ]; do
    part=${rest%%/*}
    case "$rest" in */*) rest=${rest#*/} ;; *) rest= ;; esac
    case "$part" in ''|.) continue ;; ..) fail disk 'Parent traversal is not allowed in the managed runtime path.' ;; esac
    prefix="$prefix/$part"
    [ ! -L "$prefix" ] || fail disk 'Symlinked managed runtime paths are not allowed; choose a private directory.'
    if [ -n "$rest" ] && [ -e "$prefix" ] && [ ! -d "$prefix" ]; then
      fail disk 'A managed runtime path component is not a directory; repair the private directory.'
    fi
  done
}
safe_path "$root/bootstrap"
# 已存在 Python 仅用于运行可信 stdlib 安装器；模型环境仍由安装器固定版本。
if command -v python3 >/dev/null 2>&1 && python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
  exec python3 -I "$script" --root "$root" install
fi
version=cpython-3.13.12-20260211
python="$root/bootstrap/$version/python/bin/python3.13"
safe_path "$python"
if [ -e "$root/bootstrap/$version" ]; then
  [ -d "$root/bootstrap/$version" ] && [ -f "$python" ] && [ -x "$python" ] || fail disk 'Managed Python destination is incomplete; remove or repair that version directory before retrying.'
else
  safe_path "$root/bootstrap/downloads"
  /bin/mkdir -p "$root/bootstrap/downloads" || fail disk 'Cannot create the managed Python download cache; check space and permissions.'
  expected=fdf98aad59d6fb99a0fc42a0392956bd7f246793003c1789b798f20e38b8ae75
  archive="$root/bootstrap/downloads/$expected.partial"
  safe_path "$archive"
  [ ! -e "$archive" ] || [ -f "$archive" ] || fail disk 'Managed Python partial must be a regular file; repair the cache.'
  work=$(/usr/bin/mktemp -d "$root/bootstrap/download.XXXXXXXX") || fail disk 'Cannot create managed Python staging directory; check space and permissions.'
  verified() {
    [ -f "$archive" ] || return 1
    digest=$(/usr/bin/shasum -a 256 "$archive") || fail disk 'Cannot read managed Python partial; check cache permissions.'
    [ "${digest%% *}" = "$expected" ]
  }
  size() {
    bytes=0
    if [ -f "$archive" ]; then
      bytes=$(/usr/bin/stat -f %z "$archive") || fail disk 'Cannot inspect managed Python partial.'
    fi
  }
  progress() {
    printf '{"type":"progress","stage":"python","message":"Preparing managed Python 3.13",'
    metadata
    printf '}\n'
  }
  checksum_retries=0
  range_reset=0
  start=$(/bin/date +%s)
  deadline=$((start + 2400))
  size
  if verified; then
    mode=reuse
    progress
  else
    while :; do
      safe_path "$archive"
      size
      now=$(/bin/date +%s)
      [ "$now" -lt "$deadline" ] || fail timeout 'Managed Python setup deadline reached; retry to resume.'
      [ "$attempt" -lt 6 ] || fail exhausted 'Managed Python download exhausted six attempts; check connectivity and retry to resume.'
      attempt=$((attempt + 1))
      mode=download
      [ "$bytes" -eq 0 ] || mode=resume
      delay=0
      progress
      remaining=$((deadline - now))
      [ "$remaining" -le 400 ] || remaining=400
      code=0
      # curl 自己验证 Range，忽略 Range 的 200 返回 33，绝不把完整响应追加进 partial。
      # 禁止 curlrc、非 HTTPS 重定向和内部重试；总预算只由此循环拥有。
      /usr/bin/curl --disable --silent --show-error --fail --location --proto '=https' --proto-redir '=https' --tlsv1.2 --connect-timeout 30 --max-time "$remaining" --speed-limit 1 --speed-time 60 --continue-at - --dump-header "$work/headers" --write-out '%{http_code}' --output "$archive" 'https://github.com/astral-sh/python-build-standalone/releases/download/20260211/cpython-3.13.12%2B20260211-aarch64-apple-darwin-install_only_stripped.tar.gz' > "$work/status" 2> "$work/curl-error" &
      child=$!
      wait "$child" || code=$?
      child=
      status=000
      IFS= read -r status < "$work/status" || :
      case "$status" in [0-5][0-9][0-9]) ;; *) status=000 ;; esac
      size
      if [ "$code" -eq 0 ] || [ "$status" = 416 ]; then
        if verified; then break; fi
        # 只有完整响应的哈希失败或 416 已证实缓存不可用时才丢弃。
        /bin/rm -f -- "$archive" || fail disk 'Cannot discard corrupt managed Python partial.'
        if [ "$status" != 416 ]; then
          [ "$checksum_retries" -eq 0 ] || fail checksum 'Managed Python checksum failed twice; no archive was extracted. Check the download source and retry.'
          checksum_retries=1
        else
          [ "$range_reset" -eq 0 ] || fail http 'Server repeatedly rejected the managed Python range; retry later.'
          range_reset=1
        fi
      elif [ "$code" -eq 33 ]; then
        [ "$range_reset" -eq 0 ] || fail http 'Server cannot resume the managed Python download; retry later.'
        range_reset=1
        /bin/rm -f -- "$archive" || fail disk 'Cannot restart the managed Python download.'
      else
        case "$code" in
          23|26|27) fail disk 'Cannot write managed Python download; check free space and cache permissions.' ;;
          60|51|58|59|77|83|90|91) fail network 'Managed Python TLS verification failed; check system trust and network configuration.' ;;
        esac
        case "$status" in
          408|429|5??) ;;
          [3-5]??) fail http 'Managed Python server rejected the request; check access or retry later.' ;;
          *) case "$code" in
            5|6|7|16|18|28|35|52|55|56|92|95|96) ;;
            *) fail network 'Managed Python download failed; check network and curl configuration.' ;;
          esac ;;
        esac
      fi
      [ "$attempt" -lt 6 ] || fail exhausted 'Managed Python download exhausted six attempts; retry to resume.'
      delay=$((1 << (attempt - 1)))
      # 只接受最终响应的有限整数秒；超长值封顶，HTTP-date/畸形值使用有界退避。
      if [ -f "$work/headers" ]; then
        retry=$(/usr/bin/awk 'BEGIN {v=""} /^HTTP\// {v=""} tolower($0) ~ /^retry-after:[ \t]*/ {s=$0; sub(/^[^:]*:[ \t]*/, "", s); sub(/[\r \t]+$/, "", s); if (s ~ /^[0-9]+$/) v=(length(s)>2 || s+0>30) ? 30 : s+0} END {print v}' "$work/headers")
        case "$retry" in ''|*[!0-9]*) ;; *) [ "$retry" -le "$delay" ] || delay=$retry ;; esac
      fi
      now=$(/bin/date +%s)
      [ "$((now + delay))" -lt "$deadline" ] || fail timeout 'Managed Python setup deadline reached; retry to resume.'
      mode=wait
      progress
      /bin/sleep "$delay" &
      child=$!
      wait "$child" || :
      child=
    done
  fi
  /bin/mkdir "$work/extracted" || fail disk 'Cannot create managed Python extraction directory.'
  /usr/bin/tar -xzf "$archive" -C "$work/extracted" || fail disk 'Verified managed Python archive could not be extracted; check free space.'
  [ -f "$work/extracted/python/bin/python3.13" ] && [ -x "$work/extracted/python/bin/python3.13" ] || fail disk 'Verified managed Python archive has no executable interpreter; repair required.'
  # Main 串行化安装；不覆盖现有 runtime，失败时保留上次版本和已验证缓存。
  safe_path "$python"
  [ ! -e "$root/bootstrap/$version" ] || fail disk 'Managed Python destination already exists; repair required.'
  /bin/mv "$work/extracted" "$root/bootstrap/$version" || fail disk 'Cannot promote managed Python; check space and permissions.'
  cleanup
  work=
fi
trap - EXIT INT TERM
exec "$python" -I "$script" --root "$root" install
