"""
语雀下载器 · 本地服务器
提供网页界面 + 下载任务管理（支持整库批量、进度轮询）
"""
from __future__ import annotations

import asyncio
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import core

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"

TASKS: dict[str, dict] = {}
TASKS_LOCK = threading.Lock()


def log_to_task(task_id: str, msg: str):
    with TASKS_LOCK:
        t = TASKS.get(task_id)
        if t:
            t["log"].append(msg)
            t["log"] = t["log"][-200:]  # 限制长度


def run_task(task_id: str, config: dict):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def log(msg):
        log_to_task(task_id, msg)

    try:
        result = loop.run_until_complete(core.run(config, log))
        with TASKS_LOCK:
            TASKS[task_id]["result"] = result
            TASKS[task_id]["done"] = True
            TASKS[task_id]["status"] = "完成"
    except Exception as e:
        with TASKS_LOCK:
            TASKS[task_id]["error"] = str(e)
            TASKS[task_id]["done"] = True
            TASKS[task_id]["status"] = "出错"
    finally:
        try:
            loop.close()
        except Exception:
            pass


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path):
        data = path.read_bytes()
        ctype = "text/html; charset=utf-8"
        if path.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif path.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        self._send(200, data, ctype)

    def do_GET(self):
        from urllib.parse import urlparse, unquote
        p = urlparse(self.path)
        path = p.path
        if path == "/" or path == "/index.html":
            self._send_file(STATIC / "index.html")
            return
        if path.startswith("/static/"):
            fp = (STATIC / path[len("/static/"):]).resolve()
            if fp.exists() and STATIC in fp.parents:
                self._send_file(fp)
                return
        if path.startswith("/api/progress/"):
            tid = path.split("/")[-1]
            with TASKS_LOCK:
                t = TASKS.get(tid)
            if not t:
                self._send(404, json.dumps({"error": "任务不存在"}).encode("utf-8"))
                return
            self._send(200, json.dumps({
                "status": t["status"],
                "done": t["done"],
                "log": t["log"],
                "result": t.get("result"),
                "error": t.get("error"),
            }, ensure_ascii=False).encode("utf-8"))
            return
        self._send(404, b"not found")

    def do_POST(self):
        from urllib.parse import urlparse
        p = urlparse(self.path)
        if p.path == "/api/download":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length) if length else b"{}"
            try:
                config = json.loads(raw.decode("utf-8"))
            except Exception:
                config = {}
            task_id = uuid.uuid4().hex
            with TASKS_LOCK:
                TASKS[task_id] = {
                    "status": "进行中",
                    "done": False,
                    "log": [],
                    "result": None,
                    "error": None,
                }
            th = threading.Thread(target=run_task, args=(task_id, config),
                                  daemon=True)
            th.start()
            self._send(200, json.dumps({"task_id": task_id}).encode("utf-8"))
            return
        if p.path == "/api/open_folder":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
                path = str(data.get("path", ""))
            except Exception:
                path = ""
            ok, msg = open_folder(path)
            self._send(200, json.dumps({"ok": ok, "msg": msg},
                                       ensure_ascii=False).encode("utf-8"))
            return
        self._send(404, b"not found")

    def log_message(self, *args):
        pass


def open_folder(path: str):
    """在用户本机打开输出文件夹（服务器运行在本机）。"""
    from pathlib import Path
    p = Path(path).expanduser().absolute()
    if not p.exists():
        return False, f"目录不存在：{p}"
    try:
        import os
        if os.name == "nt":
            os.startfile(str(p))
        elif os.uname().sysname == "Darwin":
            os.system(f'open "{p}"')
        else:
            os.system(f'xdg-open "{p}"')
        return True, str(p)
    except Exception as e:
        return False, f"无法打开：{e}"


def main():
    import argparse
    import socket
    import webbrowser
    import os
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()

    host = args.host
    port = args.port

    def port_free(p: int) -> bool:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind((host, p))
            return True
        except OSError:
            return False
        finally:
            s.close()

    if not port_free(port):
        # 不支持多开：端口已被本工具的实例占用，直接打开现有界面并退出
        print(f"检测到端口 {port} 已有实例在运行（不支持多开），正在打开浏览器...")
        if os.environ.get("YUQUE_AUTOBROWSE", "1") != "0":
            try:
                webbrowser.open(f"http://{host}:{port}/")
            except Exception:
                pass
        return

    server = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"

    # 把真实端口写入文件，供 start.bat 读取
    _port_file = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "yuque_port.txt")
    try:
        with open(_port_file, "w", encoding="utf-8") as _f:
            _f.write(str(port))
    except Exception:
        pass

    print("=" * 50)
    print("语雀下载器已启动")
    print(f"浏览器地址：{url}")
    print("按 Ctrl+C 退出")
    print("=" * 50)

    # 启动后自动打开浏览器（仅在直接命令行运行时；bat 启动会设
    # YUQUE_AUTOBROWSE=0 由 bat 自己负责打开，避免重复弹窗）
    if os.environ.get("YUQUE_AUTOBROWSE", "1") != "0":
        def _open_browser():
            import time
            time.sleep(1.5)
            try:
                webbrowser.open(url)
            except Exception:
                pass

        threading.Thread(target=_open_browser, daemon=True).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出。")


if __name__ == "__main__":
    main()
