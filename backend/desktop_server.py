"""Loopback API entry point used by the packaged Stockwise desktop app."""

import argparse
import os
import secrets
from fastapi import Header, HTTPException, Request
import uvicorn
from app.main import app


def _register_desktop_shutdown() -> None:
    if any(getattr(route, "path", None) == "/desktop/shutdown" for route in app.routes):
        return

    @app.post("/desktop/shutdown", tags=["system"], include_in_schema=False)
    def desktop_shutdown(request: Request, x_desktop_shutdown_token: str = Header(default="")):
        expected = os.getenv("DESKTOP_SHUTDOWN_TOKEN", "")
        client_host = request.client.host if request.client else ""
        if not expected or client_host not in {"127.0.0.1", "::1"} or not secrets.compare_digest(x_desktop_shutdown_token, expected):
            raise HTTPException(status_code=403, detail="Forbidden")
        server = getattr(request.app.state, "desktop_server", None)
        if server is None:
            raise HTTPException(status_code=503, detail="Desktop shutdown is unavailable")
        server.should_exit = True
        return {"status": "shutting_down"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Stockwise AI local API service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    if args.host != "127.0.0.1":
        parser.error("The desktop API service must bind to 127.0.0.1")
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535")
    _register_desktop_shutdown()
    configuration = uvicorn.Config(app, host=args.host, port=args.port, log_level="info")
    server = uvicorn.Server(configuration)
    app.state.desktop_server = server
    server.run()


if __name__ == "__main__":
    main()
