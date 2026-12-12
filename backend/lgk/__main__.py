import errno
import os
from pathlib import Path
import socket
import subprocess
import threading
import urllib.request

import uvicorn


class DesktopServer(uvicorn.Server):
    async def shutdown(self, sockets=None):
        from .routines import close_presence_streams

        close_presence_streams()
        await super().shutdown(sockets=sockets)


def open_panel(port):
    url = f"http://127.0.0.1:{port}/"
    with urllib.request.urlopen(url + "healthz", timeout=4) as response:
        if response.status == 200:
            subprocess.Popen(["open", url])


if __name__ == "__main__":
    host = "127.0.0.1"
    port = int(os.environ.get("LGK_DESKTOP_PORT", "8765"))
    port_file = os.environ.get("LGK_DESKTOP_PORT_FILE")
    config = uvicorn.Config("lgk.app:application", host=host, port=port, access_log=False)
    server = DesktopServer(config)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((host, port))
        except OSError as error:
            if not port_file or error.errno != errno.EADDRINUSE:
                raise
            listener.bind((host, 0))
        listener.listen(config.backlog)
        bound_port = listener.getsockname()[1]
        if port_file:
            Path(port_file).write_text(str(bound_port))
        if os.environ.get("LGK_NO_OPEN") != "1":
            timer = threading.Timer(2, open_panel, args=(bound_port,))
            timer.daemon = True
            timer.start()
        server.run(sockets=[listener])
