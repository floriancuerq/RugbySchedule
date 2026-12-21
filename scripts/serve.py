#!/usr/bin/env python3
"""Local dev server for the site (stdlib only).

    python3 scripts/serve.py            # http://localhost:8000
    python3 scripts/serve.py 3000       # custom port
    python3 scripts/serve.py --no-open  # don't open the browser

Serves the project root with caching disabled, so a reload always shows your
latest edits. Also prints a LAN URL so you can test on your phone (same Wi-Fi).
"""
import functools
import http.server
import socket
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".json": "application/json", ".webp": "image/webp"}

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):
        if not str(args[1]).startswith(("2", "3")):  # only log errors
            super().log_message(fmt, *args)


def lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    port = int(args[0]) if args else 8000
    if not (ROOT / "data.json").exists():
        print("⚠️  data.json missing — run: python3 scripts/update_data.py\n")
    handler = functools.partial(Handler, directory=str(ROOT))
    server = http.server.ThreadingHTTPServer(("0.0.0.0", port), handler)
    url = f"http://localhost:{port}"
    print(f"🏉 Serving {ROOT.name} at {url}")
    if ip := lan_ip():
        print(f"   On your phone (same Wi-Fi): http://{ip}:{port}")
    print("   Ctrl+C to stop")
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
