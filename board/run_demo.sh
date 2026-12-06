#!/system/bin/sh
# 果壳碰碰 · 板端一键部署 / 启动（比赛交付用，可重复执行）
#
#   sh run_demo.sh            部署到 /data/local/tmp/guoke-board 并启动
#   sh run_demo.sh stop       停止
#   sh run_demo.sh status     看状态
#
# 板子说明：
#   - 操作系统是 RDK S100 的出厂测试固件（OHOS / toybox），不是 Ubuntu；
#   - Python 解释器在 /data/local/release/bin/python3（3.12），需要库路径；
#   - 根分区只读，可写目录是 /data；
#   - 交付目录按官方规范放在 /data/local/tmp/<队名>/。

set -e

HERE=$(cd "$(dirname "$0")" && pwd)
TARGET="${GUOKE_HOME:-/data/local/tmp/guoke-board}"
PYTHON_BIN="${GUOKE_PYTHON:-/data/local/release/bin/python3}"
LIB_DIR="${GUOKE_LIB_DIR:-/data/local/release/lib:/data/local/release/lib64}"

stop_service() {
  [ -f "$TARGET/stop.sh" ] && sh "$TARGET/stop.sh" || true
}

case "${1:-start}" in
  stop)
    stop_service
    ;;
  status)
    [ -f "$TARGET/status.sh" ] && sh "$TARGET/status.sh" || echo "还没部署"
    ;;
  start|*)
    stop_service
    mkdir -p "$TARGET"
    cp "$HERE"/*.py "$HERE"/*.sh "$HERE"/*.html "$TARGET/" 2>/dev/null || true
    mkdir -p "$TARGET/pybin" "$TARGET/data" "$TARGET/logs" "$TARGET/run"

    # python3 包装脚本：带上板子需要的库路径
    cat > "$TARGET/pybin/python3" <<EOF
#!/system/bin/sh
export LD_LIBRARY_PATH="$LIB_DIR:\$LD_LIBRARY_PATH"
exec $PYTHON_BIN "\$@"
EOF
    chmod 755 "$TARGET/pybin/python3"

    # 云端连接配置（不覆盖已有配置）
    if [ ! -f "$TARGET/cloud.env" ] && [ -f "$HERE/cloud.env.example" ]; then
      cp "$HERE/cloud.env.example" "$TARGET/cloud.env"
      echo "已生成 cloud.env，请按现场情况填写云端地址后重启"
    fi

    sh "$TARGET/start.sh"
    echo
    echo "板端资料："
    echo "  服务目录 $TARGET"
    echo "  数据目录 $TARGET/data（云端记录、分析结果都在这里，断电不丢）"
    ;;
esac
