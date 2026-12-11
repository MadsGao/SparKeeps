import asyncio
import socket

import httpx
import uvicorn
from fastapi import FastAPI

from lgk import routines
from lgk.__main__ import DesktopServer


def test_desktop_shutdown_drains_open_presence_connections():
    async def run():
        app = FastAPI()
        app.include_router(routines.router)
        server = DesktopServer(uvicorn.Config(app, log_level="warning"))

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            serving = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(5):
                    while not server.started:
                        if serving.done():
                            await serving
                            raise AssertionError("desktop server stopped before it was ready")
                        await asyncio.sleep(0.01)

                async with httpx.AsyncClient(trust_env=False) as client:
                    url = f"http://127.0.0.1:{port}/api/v1/iris/routines/presence"
                    async with client.stream("GET", url) as panel:
                        panel.raise_for_status()
                        stream = panel.aiter_lines()
                        assert await anext(stream) == ": panel open"
                        assert await anext(stream) == ""

                        server.should_exit = True
                        assert await asyncio.wait_for(anext(stream, None), 3) is None
                        await asyncio.wait_for(asyncio.shield(serving), 3)
                        assert not routines.panels
            finally:
                server.should_exit = True
                await asyncio.wait_for(serving, 5)

    asyncio.run(run())
