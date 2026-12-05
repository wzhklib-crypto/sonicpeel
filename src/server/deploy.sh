#!/usr/bin/env bash
# SonicPeel 后端一键部署脚本（在云服务器上以 root 运行）
# 用法：sudo bash deploy.sh
set -e

APP_DIR="/opt/sonicpeel-server"
PORT_CONF="$APP_DIR/config.json"
SERVICE="/etc/systemd/system/sonicpeel.service"

echo "==> 1/6 检查 Python3"
if ! command -v python3 >/dev/null 2>&1; then
  echo "未找到 python3，正在安装..."
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -y && apt-get install -y python3 python3-venv
  elif command -v yum >/dev/null 2>&1; then
    yum install -y python3
  else
    echo "无法自动安装 python3，请手动安装后重试"; exit 1
  fi
fi
python3 --version

echo "==> 2/6 创建目录 $APP_DIR"
mkdir -p "$APP_DIR"

echo "==> 3/6 复制程序文件（从本脚本所在目录）"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cp -f "$SCRIPT_DIR/server.py" "$APP_DIR/server.py"
cp -f "$SCRIPT_DIR/admin.html" "$APP_DIR/admin.html"
if [ ! -f "$PORT_CONF" ]; then
  cp -f "$SCRIPT_DIR/config.json" "$PORT_CONF"
  echo "已生成默认 config.json —— 请务必修改其中的 admin_password！"
fi

echo "==> 4/6 开放防火墙端口"
PORT=$(python3 -c "import json;print(json.load(open('$PORT_CONF')).get('port',8899))")
if command -v ufw >/dev/null 2>&1; then
  ufw allow "$PORT/tcp" >/dev/null 2>&1 || true
fi
if command -v firewall-cmd >/dev/null 2>&1; then
  firewall-cmd --permanent --add-port="$PORT/tcp" >/dev/null 2>&1 || true
  firewall-cmd --reload >/dev/null 2>&1 || true
fi
echo "端口 $PORT"

echo "==> 5/6 创建 systemd 服务（开机自启 + 崩溃自动重启）"
cat > "$SERVICE" <<EOF
[Unit]
Description=SonicPeel Auth Server
After=network.target

[Service]
Type=simple
WorkingDirectory=$APP_DIR
ExecStart=/usr/bin/python3 $APP_DIR/server.py
Restart=always
RestartSec=3
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable sonicpeel.service
systemctl restart sonicpeel.service

echo "==> 6/6 验证"
sleep 2
systemctl is-active sonicpeel.service && echo "服务运行中"
curl -sS "http://127.0.0.1:$PORT/api/health" && echo

echo ""
echo "============================================"
echo " 部署完成！"
echo " 后台地址：http://<服务器公网IP>:$PORT/"
echo " 管理员密码：$(python3 -c "import json;print(json.load(open('$PORT_CONF')).get('admin_password'))")"
echo ""
echo " 下一步（重要）："
echo " 1. 去云厂商控制台的安全组，放行 TCP $PORT 端口"
echo " 2. 修改 $PORT_CONF 里的 admin_password 后：systemctl restart sonicpeel"
echo " 3. 把客户端包内 server.txt 改成 http://<公网IP>:$PORT"
echo "============================================"
