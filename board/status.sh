#!/system/bin/sh
# 查看服务状态
HERE=$(cd "$(dirname "$0")" && pwd)
GUOKE_HOME="${GUOKE_HOME:-$HERE}"
cd "$GUOKE_HOME" || exit 1
PORT="${GUOKE_PORT:-8080}"

if [ -x "$GUOKE_HOME/pybin/python3" ]; then
  PY="$GUOKE_HOME/pybin/python3"
elif [ -x /data/local/release/bin/python3 ]; then
  PY="/data/local/release/bin/python3"
  LD_LIBRARY_PATH="/data/local/release/lib:/data/local/release/lib64:$LD_LIBRARY_PATH"
  export LD_LIBRARY_PATH
else
  PY="python3"
fi

echo "== 进程 =="
if ps -ef | grep -q "[a]pp.py"; then
	echo "服务进程在运行"
else
	echo "服务进程没在运行"
fi
echo "== 健康检查 =="
GUOKE_PORT="$PORT" "$PY" "$GUOKE_HOME/health.py" 2>/dev/null
echo "== 日志末尾 =="
tail -n 8 "$GUOKE_HOME/logs/server.log" 2>/dev/null | grep -v "^ln: "
