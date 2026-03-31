"""
予約モニター Web ダッシュボード - HTTPサーバー
Python http.server ベース。Railway デプロイ対応。
"""

import json
import os
import glob
from http.server import HTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse


DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class Handler(SimpleHTTPRequestHandler):

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path == "" or path == "/index.html":
            self._serve_file(os.path.join(STATIC_DIR, "index.html"), "text/html")
        elif path == "/api/status":
            self._serve_json_file(os.path.join(DATA_DIR, "master_status.json"))
        elif path.startswith("/api/project/"):
            project_name = path.split("/api/project/")[1]
            self._serve_project(project_name)
        elif path.startswith("/api/detail/"):
            filename = path.split("/api/detail/")[1]
            self._serve_detail(filename)
        else:
            # 静的ファイルのフォールバック
            file_path = os.path.join(STATIC_DIR, path.lstrip("/"))
            if os.path.isfile(file_path):
                self._serve_file(file_path)
            else:
                self.send_error(404, "Not Found")

    def _serve_detail(self, filename):
        """source_file名で直接ファイルを返す"""
        from urllib.parse import unquote
        filename = unquote(filename)
        filepath = os.path.join(DATA_DIR, filename)
        if not os.path.isfile(filepath):
            self.send_error(404, f"File not found: {filename}")
            return
        self._serve_json_file(filepath)

    def _serve_project(self, project_name):
        # data/<project_name>_*.json を探す
        pattern = os.path.join(DATA_DIR, f"{project_name}_*.json")
        matches = sorted(glob.glob(pattern))
        if not matches:
            self.send_error(404, f"No data for project: {project_name}")
            return
        # 最新のファイルを返す
        self._serve_json_file(matches[-1])

    def _serve_json_file(self, filepath):
        if not os.path.isfile(filepath):
            self.send_error(404, "File not found")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        with open(filepath, "rb") as f:
            self.wfile.write(f.read())

    def _serve_file(self, filepath, content_type=None):
        if not os.path.isfile(filepath):
            self.send_error(404, "File not found")
            return
        if content_type is None:
            if filepath.endswith(".html"):
                content_type = "text/html; charset=utf-8"
            elif filepath.endswith(".css"):
                content_type = "text/css; charset=utf-8"
            elif filepath.endswith(".js"):
                content_type = "application/javascript; charset=utf-8"
            else:
                content_type = "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.end_headers()
        with open(filepath, "rb") as f:
            self.wfile.write(f.read())

    def log_message(self, format, *args):
        print(f"[{self.log_date_time_string()}] {format % args}")


def main():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), Handler)
    print(f"Server running on http://0.0.0.0:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
