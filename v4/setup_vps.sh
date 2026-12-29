#!/usr/bin/env bash
# 腾讯云轻量应用服务器（中国香港/新加坡，Ubuntu 22.04/24.04）一键安装 v4 执行器
# 用法（在云服务器「网页终端」里执行）：
#   curl -fsSL https://raw.githubusercontent.com/YYYcjj/okx-monitor/main/v4/setup_vps.sh | sudo bash
set -euo pipefail

DIR=/opt/v4
REPO=https://github.com/YYYcjj/okx-monitor.git

if [ "$(id -u)" != "0" ]; then
  echo "请用 sudo 运行"; exit 1
fi

echo "== 1/4 安装依赖"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y -qq
apt-get install -y -qq python3 python3-requests python3-numpy git ca-certificates curl

echo "== 2/4 拉取 v4 代码"
mkdir -p "$DIR"
if [ -d "$DIR/okx-monitor/.git" ]; then
  cd "$DIR/okx-monitor" && git pull --ff-only -q || true
else
  git clone --depth 1 -q "$REPO" "$DIR/okx-monitor"
fi
cd "$DIR/okx-monitor/v4"
cp paper_executor.py v4_cloud.py    # v4_exec.py 通过 import v4_cloud 复用信号评估

echo "== 3/4 写入 key 模板（如不存在）"
if [ ! -f "$DIR/v4_keys.env" ]; then
  cat > "$DIR/v4_keys.env" <<'EOF'
# OKX 模拟盘 API key（模拟盘 → API 管理创建，权限只需「交易」；先不要用实盘 key）
OKX_API_KEY=
OKX_API_SECRET=
OKX_API_PASSPHRASE=
OKX_DEMO=1
EOF
  chmod 600 "$DIR/v4_keys.env"
fi
ln -sf "$DIR/v4_keys.env" "$DIR/okx-monitor/v4/v4_keys.env"

echo "== 4/4 安装每小时定时任务（整点后 30 秒执行）"
(crontab -l 2>/dev/null | grep -v "v4_exec.py" || true; \
 echo "0 * * * * sleep 30; cd $DIR/okx-monitor/v4 && /usr/bin/python3 v4_exec.py step --demo >> $DIR/exec.log 2>&1") | crontab -
crontab -l

echo
echo "安装完成。接下来："
echo "  1) sudo nano $DIR/v4_keys.env   填 OKX_API_KEY / OKX_API_SECRET / OKX_API_PASSPHRASE（保留 OKX_DEMO=1）"
echo "  2) cd $DIR/okx-monitor/v4 && sudo python3 v4_exec.py check --demo    验证账户连接"
echo "  3) 模拟盘观察 2 周：tail -f $DIR/exec.log"
echo "  4) 实盘时把 v4_keys.env 换成实盘 key、OKX_DEMO=0，并把 crontab 里的 --demo 去掉"
