#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

echo "=================================================="
echo "  语雀加密文档获取工具（支持密码保护的语雀文档）"
echo "  语雀限制手动下载/复制，本工具自动帮你获取内容"
echo "=================================================="
echo

# ---- 步骤 1：查找 Python ----
echo "[步骤 1/4] 正在检查 Python 环境..."
if command -v python3 >/dev/null 2>&1; then PY=python3
elif command -v python >/dev/null 2>&1; then PY=python
else echo "未找到 Python，请先安装 Python 3.10+。"; exit 1; fi
echo "  已找到 Python：$PY"
echo

# ---- 步骤 2：虚拟环境 / 依赖 ----
if [ ! -d ".venv" ]; then
  echo "[步骤 2/4] 首次运行：正在创建虚拟环境并安装依赖（只需一次，请稍候）..."
  "$PY" -m venv .venv
  .venv/bin/python -m pip install --upgrade pip -q
  .venv/bin/python -m pip install -r requirements.txt
  .venv/bin/python -m playwright install chromium
  echo "  依赖安装完成。"
else
  echo "[步骤 2/4] 虚拟环境已存在，跳过安装。"
fi
echo

# ---- 步骤 3：检查是否已运行（不支持多开）----
echo "[步骤 3/4] 正在检查是否已有实例在运行..."
ALREADY=0
if (exec 3<>/dev/tcp/127.0.0.1/8765) 2>/dev/null; then
  echo "  检测到已有实例在运行（不支持多开），将直接打开现有界面。"
  PORT=8765
  ALREADY=1
else
  echo "  正在启动本地服务器..."
  YUQUE_AUTOBROWSE=0 .venv/bin/python server.py --port 8765 > server_run.log 2>&1 &
  SRV=$!
  sleep 5
  PORT=8765
  [ -f yuque_port.txt ] && PORT=$(cat yuque_port.txt)
fi
echo

# ---- 步骤 4：打开浏览器 ----
echo "[步骤 4/4] 正在打开浏览器界面..."
URL="http://127.0.0.1:${PORT}/"
if command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL"
elif command -v open >/dev/null 2>&1; then open "$URL"
elif command -v start >/dev/null 2>&1; then start "" "$URL"
else echo "  请手动打开：$URL"; fi
echo
echo "=================================================="
echo "  已完成！界面地址：$URL"
if [ "$ALREADY" = "0" ]; then
  echo "  此窗口保持打开；按 Ctrl+C 停止服务。"
  echo "=================================================="
  wait $SRV
else
  echo "  （已存在实例，关闭本窗口不会影响正在运行的服务）"
  echo "=================================================="
  read -p "  按回车关闭本窗口..."
fi
