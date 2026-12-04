"""One-click BLS Bot Dashboard.

Run:  python dashboard.py
Open: http://localhost:8080

Starts a web UI to control the bot. The bot connects to your real Chrome
via CDP (Chrome must be running with --remote-debugging-port=9222) to
bypass Cloudflare's TLS fingerprinting.
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
import threading
import time
from pathlib import Path

from http.server import HTTPServer, BaseHTTPRequestHandler

log = logging.getLogger("dashboard")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

BOT_DIR = Path(__file__).resolve().parent
PYTHON = str(BOT_DIR / ".venv" / "Scripts" / "python.exe")
CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
BRAVE_EXE = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"


class BotState:
    def __init__(self):
        self.running = False
        self.process: subprocess.Popen | None = None
        self.logs: list[str] = []
        self.max_logs = 200
        self.started_at: float | None = None
        self.chrome_started = False

    def add_log(self, line: str):
        self.logs.append(line)
        if len(self.logs) > self.max_logs:
            self.logs = self.logs[-self.max_logs:]

    def status(self) -> dict:
        uptime = ""
        if self.started_at:
            secs = int(time.time() - self.started_at)
            h, m = divmod(secs, 3600)
            m, s = divmod(m, 60)
            uptime = f"{h}h {m}m {s}s"
        return {
            "running": self.running,
            "chrome": self.chrome_started,
            "uptime": uptime,
            "log_count": len(self.logs),
            "last_logs": self.logs[-30:],
        }


state = BotState()


def _read_output(proc: subprocess.Popen):
    """Read bot process stdout/stderr in a thread."""
    for line in iter(proc.stdout.readline, ""):
        if not line:
            break
        line = line.rstrip()
        state.add_log(line)
        log.info("[bot] %s", line)
    proc.wait()
    state.running = False
    state.add_log(f"[dashboard] Bot stopped (exit code {proc.returncode})")


def start_browser():
    """Launch Brave (or Chrome) with remote debugging port."""
    import os
    exe = BRAVE_EXE if os.path.exists(BRAVE_EXE) else CHROME_EXE
    name = "Brave" if "Brave" in exe else "Chrome"
    try:
        subprocess.Popen(
            [exe, "--remote-debugging-port=9222", "--restore-last-session"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        state.chrome_started = True
        state.add_log(f"[dashboard] {name} started with --remote-debugging-port=9222")
        return True
    except Exception as e:
        state.add_log(f"[dashboard] Failed to start {name}: {e}")
        return False


def start_bot():
    if state.running:
        return {"ok": False, "error": "Bot already running"}

    state.add_log("[dashboard] Starting bot...")
    try:
        proc = subprocess.Popen(
            [PYTHON, "-m", "bls_bot", "run", "--config", "config.yaml", "--state-dir", "state"],
            cwd=str(BOT_DIR),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
        state.process = proc
        state.running = True
        state.started_at = time.time()
        threading.Thread(target=_read_output, args=(proc,), daemon=True).start()
        return {"ok": True}
    except Exception as e:
        state.add_log(f"[dashboard] Failed to start bot: {e}")
        return {"ok": False, "error": str(e)}


def stop_bot():
    if not state.running or state.process is None:
        return {"ok": False, "error": "Bot not running"}
    state.add_log("[dashboard] Stopping bot...")
    state.process.terminate()
    try:
        state.process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        state.process.kill()
    state.running = False
    state.started_at = None
    return {"ok": True}


DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>BLS Slot Monitor</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif;
       background: #0f172a; color: #e2e8f0; min-height: 100vh; }
.container { max-width: 900px; margin: 0 auto; padding: 20px; }
h1 { font-size: 24px; margin-bottom: 20px; }
h1 span { color: #38bdf8; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 16px; margin-bottom: 20px; }
.card { background: #1e293b; border-radius: 12px; padding: 20px; border: 1px solid #334155; }
.card-label { font-size: 12px; color: #94a3b8; text-transform: uppercase; letter-spacing: 1px; margin-bottom: 8px; }
.card-value { font-size: 28px; font-weight: 700; }
.card-value.on { color: #22c55e; }
.card-value.off { color: #ef4444; }
.card-value.waiting { color: #f59e0b; }
.actions { display: flex; gap: 12px; margin-bottom: 20px; flex-wrap: wrap; }
button { padding: 12px 28px; border: none; border-radius: 8px; font-size: 15px; font-weight: 600;
         cursor: pointer; transition: all 0.2s; }
button:hover { transform: translateY(-1px); }
button:active { transform: translateY(0); }
.btn-chrome { background: #3b82f6; color: white; }
.btn-chrome:hover { background: #2563eb; }
.btn-start { background: #22c55e; color: white; }
.btn-start:hover { background: #16a34a; }
.btn-stop { background: #ef4444; color: white; }
.btn-stop:hover { background: #dc2626; }
.btn-start:disabled, .btn-stop:disabled, .btn-chrome:disabled {
  opacity: 0.5; cursor: not-allowed; transform: none; }
.logs { background: #0d1117; border: 1px solid #334155; border-radius: 12px;
        padding: 16px; height: 400px; overflow-y: auto; font-family: 'Cascadia Code', 'Fira Code', monospace;
        font-size: 13px; line-height: 1.6; }
.log-line { color: #8b949e; }
.log-line.error { color: #f87171; }
.log-line.success { color: #4ade80; }
.log-line.info { color: #38bdf8; }
.log-line.warn { color: #fbbf24; }
.footer { margin-top: 20px; text-align: center; color: #475569; font-size: 13px; }
</style>
</head>
<body>
<div class="container">
  <h1>BLS <span>Slot Monitor</span></h1>
  <div class="cards">
    <div class="card">
      <div class="card-label">Bot Status</div>
      <div class="card-value" id="status">--</div>
    </div>
    <div class="card">
      <div class="card-label">Chrome CDP</div>
      <div class="card-value" id="chrome">--</div>
    </div>
    <div class="card">
      <div class="card-label">Uptime</div>
      <div class="card-value" id="uptime" style="font-size:22px;">--</div>
    </div>
  </div>
  <div class="actions">
    <button class="btn-chrome" id="btn-chrome" onclick="api('chrome')">1. Launch Browser</button>
    <button class="btn-start" id="btn-start" onclick="api('start')">2. Start Bot</button>
    <button class="btn-stop" id="btn-stop" onclick="api('stop')">Stop Bot</button>
  </div>
  <div class="logs" id="logs"></div>
  <div class="footer">BLS Slot Monitor Dashboard &mdash; spain-mauritania.blsinternational.com</div>
</div>
<script>
function colorClass(line) {
  const l = line.toLowerCase();
  if (l.includes('error') || l.includes('failed') || l.includes('fraud') || l.includes('blocked'))
    return 'error';
  if (l.includes('success') || l.includes('confirmed') || l.includes('saved') || l.includes('booking'))
    return 'success';
  if (l.includes('warn') || l.includes('backoff') || l.includes('retry'))
    return 'warn';
  if (l.includes('dashboard') || l.includes('started') || l.includes('cdp') || l.includes('connected'))
    return 'info';
  return '';
}

async function api(action) {
  try {
    const r = await fetch('/api/' + action, { method: 'POST' });
    const d = await r.json();
    if (!d.ok && d.error) {
      document.getElementById('logs').innerHTML +=
        `<div class="log-line error">[dashboard] ${d.error}</div>`;
    }
    refresh();
  } catch(e) { console.error(e); }
}

async function refresh() {
  try {
    const r = await fetch('/api/status');
    const d = await r.json();
    const statusEl = document.getElementById('status');
    statusEl.textContent = d.running ? 'Running' : 'Stopped';
    statusEl.className = 'card-value ' + (d.running ? 'on' : 'off');
    const chromeEl = document.getElementById('chrome');
    chromeEl.textContent = d.chrome ? 'Connected' : 'Not started';
    chromeEl.className = 'card-value ' + (d.chrome ? 'on' : 'waiting');
    document.getElementById('uptime').textContent = d.uptime || '--';
    document.getElementById('btn-start').disabled = d.running;
    document.getElementById('btn-stop').disabled = !d.running;
    const logsEl = document.getElementById('logs');
    logsEl.innerHTML = d.last_logs.map(l =>
      `<div class="log-line ${colorClass(l)}">${l.replace(/</g,'&lt;')}</div>`
    ).join('');
    logsEl.scrollTop = logsEl.scrollHeight;
  } catch(e) {}
}

setInterval(refresh, 2000);
refresh();
</script>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/" or self.path == "/index.html":
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(DASHBOARD_HTML.encode())
        elif self.path == "/api/status":
            self._json(state.status())
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path == "/api/start":
            self._json(start_bot())
        elif self.path == "/api/stop":
            self._json(stop_bot())
        elif self.path == "/api/chrome":
            ok = start_browser()
            self._json({"ok": ok})
        else:
            self.send_error(404)

    def _json(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass  # silence HTTP request logging


def main():
    port = 8080
    server = HTTPServer(("0.0.0.0", port), Handler)
    print(f"\n  BLS Bot Dashboard running at http://localhost:{port}\n")
    print("  Steps:")
    print("  1. Click 'Launch Chrome' — opens Chrome with remote debugging")
    print("  2. In Chrome, go to spain-mauritania.blsinternational.com and log in")
    print("  3. Click 'Start Bot' — connects to your Chrome and starts monitoring")
    print()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        if state.running:
            stop_bot()
        print("\nDashboard stopped.")


if __name__ == "__main__":
    main()
