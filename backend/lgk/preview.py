"""Local frontend development server. Run via the project preview launcher."""
import threading
import time
import urllib.request
import webbrowser

import uvicorn
from fastapi.responses import HTMLResponse, PlainTextResponse

from .app import ASSETS, app, application

URL = "http://localhost:8766"
HEADERS = {"Cache-Control": "no-store"}


def revision():
    files = (p for p in ASSETS.rglob("*") if p.is_file())
    return str(max(p.stat().st_mtime_ns for p in files))


@app.get("/__preview_revision")
def preview_revision():
    return PlainTextResponse(revision(), headers=HEADERS)


@app.get("/__preview")
def preview():
    watcher = """
    <script>
    const initialRevision = 'REVISION';
    async function watchPreview() {
      try {
        const response = await fetch('/__preview_revision', {cache: 'no-store'});
        if (response.ok && await response.text() !== initialRevision) {
          location.reload();
          return;
        }
      } catch { /* Retry after a development server restart. */ }
      setTimeout(watchPreview, 1200);
    }
    setTimeout(watchPreview, 1200);
    </script>"""
    page = (ASSETS / "index.html").read_text()
    return HTMLResponse(page.replace("</body>", watcher.replace("REVISION", revision()) + "</body>"), headers=HEADERS)


@app.middleware("http")
async def disable_asset_cache(request, call_next):
    response = await call_next(request)
    response.headers.update(HEADERS)
    return response


def open_when_ready():
    for _ in range(40):
        try:
            with urllib.request.urlopen(URL + "/__preview_revision", timeout=1) as response:
                if response.read().isdigit():
                    webbrowser.open(URL + "/__preview#/overview")
                    return
        except OSError:
            time.sleep(0.25)


if __name__ == "__main__":
    threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run(application, host="127.0.0.1", port=8766, access_log=False)
