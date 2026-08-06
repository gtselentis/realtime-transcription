from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket

from .config import Settings
from .logging_conf import configure_logging
from .ws_handler import handle_connection

settings = Settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging(settings.log_level)
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """ALB target group health check target."""
    return {"status": "ok"}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await handle_connection(websocket, settings)
