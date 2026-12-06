#!/system/bin/sh
# 停止果壳碰碰板端服务（娃娃的记忆都在 data/ 目录里，停服务不会丢）
HERE=$(cd "$(dirname "$0")" && pwd)
GUOKE_HOME="${GUOKE_HOME:-$HERE}"
cd "$GUOKE_HOME" || exit 1
pkill -f "app.py" 2>/dev/null
pkill -f "llm.sh" 2>/dev/null
pkill -f "oellm_run" 2>/dev/null
rm -f run/guoke.pid
sleep 1
if ps -ef | grep -q "[a]pp.py"; then
	echo "还有残留进程："; ps -ef | grep "[a]pp.py"
else
	echo "已停止"
fi
