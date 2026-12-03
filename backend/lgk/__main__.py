import os
import subprocess
import threading
import urllib.request

import uvicorn


def open_panel():
    with urllib.request.urlopen("http://127.0.0.1:8765/healthz", timeout=4) as response:
        if response.status == 200:
            subprocess.Popen(["open", "http://127.0.0.1:8765/"])


if __name__ == "__main__":
    if os.environ.get("LGK_NO_OPEN") != "1":
        timer = threading.Timer(2, open_panel)
        timer.daemon = True
        timer.start()
    uvicorn.run("lgk.app:application", host="127.0.0.1", port=int(os.environ.get("LGK_DESKTOP_PORT", "8765")), access_log=False)
