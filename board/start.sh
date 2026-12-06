#!/system/bin/sh
# 启动果壳碰碰板端服务（后台常驻）
#
# 用法：sh start.sh        端口默认 8080，可用 GUOKE_PORT=9000 sh start.sh 改
#
# 目录自己决定，不用改脚本：脚本按自身所在目录工作（GUOKE_HOME 可覆盖）。
# 云端连接设置写在同目录的 cloud.env 里：
#   GUOKE_CLOUD_URL    云端地址，例如 http://192.168.127.100:9310
#   GUOKE_CLOUD_TOKEN  板端令牌（与云端 BOARD_SYNC_TOKEN 对应，可留空）
#   GUOKE_DEVICE_ID   本机设备编号，默认 rdk-s100-01
#
# Python：板上的解释器在 /data/local/release/bin/python3，需要带上库路径。
# 若已有 pybin/python3 包装脚本（本仓库 run_demo.sh 会生成），优先用它。

HERE=$(cd "$(dirname "$0")" && pwd)
GUOKE_HOME="${GUOKE_HOME:-$HERE}"
cd "$GUOKE_HOME" || exit 1
mkdir -p run logs data

[ -f "$GUOKE_HOME/cloud.env" ] && . "$GUOKE_HOME/cloud.env"
# 必须是 export，子进程（服务本体）才拿得到
export GUOKE_CLOUD_URL GUOKE_CLOUD_TOKEN GUOKE_DEVICE_ID

PORT="${GUOKE_PORT:-8080}"

# 选一个能用的 python3
if [ -x "$GUOKE_HOME/pybin/python3" ]; then
  PY="$GUOKE_HOME/pybin/python3"
elif [ -x /data/local/release/bin/python3 ]; then
  PY="/data/local/release/bin/python3"
  LD_LIBRARY_PATH="/data/local/release/lib:/data/local/release/lib64:$LD_LIBRARY_PATH"
  export LD_LIBRARY_PATH
else
  PY="python3"
fi

if GUOKE_PORT="$PORT" "$PY" "$GUOKE_HOME/health.py" 2>/dev/null; then
	echo "服务已经在运行，不用重复启动。要重启请先 sh $GUOKE_HOME/stop.sh"
	exit 0
fi

PYTHONUNBUFFERED=1 GUOKE_PORT="$PORT" \
  setsid sh -c "cd '$GUOKE_HOME' && exec '$PY' app.py" \
  </dev/null >>logs/server.log 2>&1 &

sleep 2
if GUOKE_PORT="$PORT" "$PY" "$GUOKE_HOME/health.py" 2>/dev/null; then
	echo "已启动，端口=$PORT"
else
	echo "启动可能失败，看日志：tail -n 30 $GUOKE_HOME/logs/server.log"
fi
ip -4 -br addr 2>/dev/null | grep -v "^lo" | while read -r _name _state _ip; do
	echo "网址: http://${_ip%/*}:${PORT}"
done
