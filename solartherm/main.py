"""FastAPI Backend – REST API und WebSocket für Solartherm Dashboard."""

from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from solartherm.config import AppConfig, load_config
from solartherm.controller import Controller
from solartherm.models import (
    BoostState,
    ConfigResponse,
    ConfigUpdate,
    ControllerStatus,
    SystemStatus,
)
from solartherm.sma_client import SMAEnergyMeter
from solartherm.viessmann_client import ViessmannClient

# --- Logging ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("solartherm.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)

# --- Globale Instanzen ---
config: AppConfig = load_config()
sma_meter = SMAEnergyMeter(
    multicast_group=config.sma.multicast_group,
    multicast_port=config.sma.multicast_port,
    energy_meter_ip=config.sma.energy_meter_ip,
)
viessmann = ViessmannClient(config.viessmann)
controller = Controller(config, viessmann)

# WebSocket-Clients
ws_clients: set[WebSocket] = set()


# --- Hintergrund-Tasks ---

async def sma_listener_task() -> None:
    """Startet den SMA Energy Meter Listener."""
    try:
        await sma_meter.start()
    except Exception:
        logger.exception("SMA Listener abgestürzt")


async def control_loop_task() -> None:
    """Zyklische Steuerlogik."""
    while True:
        try:
            controller.evaluate(sma_meter.latest)
        except Exception:
            logger.exception("Fehler im Steuerungszyklus")
        await asyncio.sleep(config.timing.check_interval)


async def websocket_broadcast_task() -> None:
    """Sendet Live-Daten an alle verbundenen WebSocket-Clients."""
    while True:
        if ws_clients:
            status = _build_status()
            data = status.model_dump_json()
            disconnected = set()
            for ws in ws_clients:
                try:
                    await ws.send_text(data)
                except Exception:
                    disconnected.add(ws)
            ws_clients -= disconnected
        await asyncio.sleep(2)


# --- App Lifecycle ---

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startet Hintergrund-Tasks beim App-Start."""
    logger.info("Solartherm wird gestartet...")

    # Viessmann verbinden
    try:
        viessmann.connect()
    except Exception:
        logger.warning("Viessmann-Verbindung fehlgeschlagen, läuft ohne WP-Steuerung")

    # Hintergrund-Tasks starten
    tasks = [
        asyncio.create_task(sma_listener_task()),
        asyncio.create_task(control_loop_task()),
        asyncio.create_task(websocket_broadcast_task()),
    ]
    logger.info("Solartherm gestartet – alle Systeme aktiv")
    yield

    # Aufräumen
    logger.info("Solartherm wird heruntergefahren...")
    sma_meter.stop()
    for task in tasks:
        task.cancel()


# --- FastAPI App ---

app = FastAPI(
    title="Solartherm",
    description="PV-gesteuerte Wärmepumpenregelung",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _build_status() -> SystemStatus:
    """Baut den aktuellen Gesamtstatus zusammen."""
    return SystemStatus(
        sma=sma_meter.latest,
        heatpump=viessmann.read_status() if viessmann.connected else None,
        controller=controller.status,
        config_active=controller.status.active,
    )


# --- REST Endpunkte ---

@app.get("/api/status")
async def get_status() -> SystemStatus:
    """Aktueller Systemzustand (PV, WP, Controller)."""
    return _build_status()


@app.get("/api/config")
async def get_config() -> ConfigResponse:
    """Aktuelle Konfiguration abrufen."""
    return ConfigResponse(
        thresholds=asdict(config.thresholds),
        temperatures=asdict(config.temperatures),
        timing=asdict(config.timing),
    )


@app.post("/api/config")
async def update_config(update: ConfigUpdate) -> ConfigResponse:
    """Schwellenwerte und Temperaturen ändern."""
    global config

    if update.surplus_on is not None:
        config.thresholds.surplus_on = update.surplus_on
    if update.surplus_off is not None:
        config.thresholds.surplus_off = update.surplus_off
    if update.ww_boost is not None:
        config.thresholds.ww_boost = update.ww_boost
    if update.heating_normal is not None:
        config.temperatures.heating_normal = update.heating_normal
    if update.heating_boost is not None:
        config.temperatures.heating_boost = update.heating_boost
    if update.ww_normal is not None:
        config.temperatures.ww_normal = update.ww_normal
    if update.ww_boost_temp is not None:
        config.temperatures.ww_boost = update.ww_boost_temp
    if update.active_hours is not None:
        config.timing.active_hours = update.active_hours

    controller.update_config(config)
    logger.info("Konfiguration aktualisiert: %s", update.model_dump(exclude_none=True))

    return ConfigResponse(
        thresholds=asdict(config.thresholds),
        temperatures=asdict(config.temperatures),
        timing=asdict(config.timing),
    )


@app.post("/api/boost")
async def trigger_boost() -> dict:
    """Manuellen WW-Boost auslösen."""
    success = controller.force_ww_boost()
    return {"success": success, "message": "WW-Boost aktiviert" if success else "Fehler"}


# --- WebSocket ---

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    """WebSocket für Live-Daten (alle 2 Sekunden)."""
    await ws.accept()
    ws_clients.add(ws)
    logger.info("WebSocket-Client verbunden (%d aktiv)", len(ws_clients))
    try:
        while True:
            # Auf Client-Nachrichten warten (Keep-Alive)
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        ws_clients.discard(ws)
        logger.info("WebSocket-Client getrennt (%d aktiv)", len(ws_clients))


# --- Statisches Frontend (optional) ---

frontend_dir = Path(__file__).parent.parent / "frontend"
if frontend_dir.exists():
    app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

    @app.get("/")
    async def serve_frontend():
        index = frontend_dir / "index.html"
        if index.exists():
            return FileResponse(str(index))
        return {"message": "Frontend nicht gefunden"}
