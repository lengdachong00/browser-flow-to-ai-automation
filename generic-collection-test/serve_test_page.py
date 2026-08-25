from __future__ import annotations

import functools
import http.server
import pathlib
import threading
import webbrowser


HOST = "127.0.0.1"
PORT = 8765
ROOT = pathlib.Path(__file__).resolve().parent


def main() -> None:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(ROOT))
    try:
        server = http.server.ThreadingHTTPServer((HOST, PORT), handler)
    except OSError as error:
        raise SystemExit(f"无法启动本地测试页：{error}") from error

    url = f"http://{HOST}:{PORT}/"
    threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    print(f"通用集合测试页已启动：{url}")
    print("录制完成后关闭此窗口即可停止服务器。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
