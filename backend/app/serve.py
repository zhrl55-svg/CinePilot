"""Single-process launcher supporting the local manual shutdown endpoint."""
import argparse

import uvicorn

from app.services.lifecycle import bind_server


def main() -> None:
    parser = argparse.ArgumentParser(description="启动 CinePilot 本地后端")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = uvicorn.Server(uvicorn.Config("app.main:app", host=args.host, port=args.port, workers=1))
    bind_server(server)
    try:
        server.run()
    finally:
        bind_server(None)


if __name__ == "__main__":
    main()
