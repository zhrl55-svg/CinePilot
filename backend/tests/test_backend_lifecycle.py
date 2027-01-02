import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx


def test_local_launcher_shutdown_round_trip(tmp_path):
    backend = Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ.copy()
    env.update({
        "PYTHONPATH": str(backend),
        "DATABASE_URL": "sqlite:///" + (tmp_path / "isolated.db").as_posix(),
        "AUTH_ENABLED": "false",
    })
    # Isolate the update state as well as the database from the running installation.
    code = (
        "import sys, runpy; "
        "from app.db import models; from app.db.base import Base, engine; "
        "Base.metadata.create_all(engine); "
        "import app.services.tela_updates as updates; updates.latest_tela_update_job = lambda: {}; "
        f"sys.argv = ['app.serve', '--host', '127.0.0.1', '--port', '{port}']; "
        "runpy.run_module('app.serve', run_name='__main__')"
    )
    process = subprocess.Popen([sys.executable, "-c", code], cwd=tmp_path, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}/api/v1/system/shutdown"
    headers = {"X-CinePilot-Control": "shutdown", "Origin": "http://127.0.0.1:5173"}
    try:
        with httpx.Client(timeout=2, trust_env=False) as client:
            for _ in range(100):
                try:
                    state = client.get(url, headers=headers)
                    if state.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                assert process.poll() is None
                time.sleep(0.1)
            else:
                raise AssertionError("隔离后端未启动")
            assert state.json()["available"] is True
            assert client.post(url, json={"confirm": False}, headers=headers).status_code == 400
            assert client.post(url, json={"confirm": True}).status_code == 403
            response = client.post(url, json={"confirm": True}, headers=headers)
            assert response.status_code == 202
            assert response.json()["requested"] is True
            assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            try:
                httpx.post(url, json={"confirm": True}, headers=headers, timeout=2, trust_env=False)
                process.wait(timeout=15)
            except (httpx.HTTPError, subprocess.TimeoutExpired):
                pass
