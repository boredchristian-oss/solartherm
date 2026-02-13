"""Pydantic-Datenmodelle für API und interne Datenstrukturen."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel


# --- SMA Energy Meter ---

class SMAMeterData(BaseModel):
    """Messdaten vom SMA Energy Meter."""
    timestamp: datetime
    power_consumption: float = 0.0   # Bezug in W (positiv)
    power_feedin: float = 0.0        # Einspeisung in W (positiv)
    power_grid: float = 0.0          # Netzleistung mit Vorzeichen (+ Bezug, - Einspeisung)
    energy_consumption: float = 0.0  # Zählerstand Bezug in kWh
    energy_feedin: float = 0.0       # Zählerstand Einspeisung in kWh
    serial: int = 0
    susy_id: int = 0


# --- Viessmann Wärmepumpe ---

class HeatPumpMode(str, Enum):
    NORMAL = "normal"
    REDUCED = "reduced"
    COMFORT = "comfort"
    STANDBY = "standby"


class HeatPumpData(BaseModel):
    """Statusdaten der Viessmann Wärmepumpe."""
    timestamp: datetime
    supply_temperature: float | None = None     # Vorlauftemperatur °C
    return_temperature: float | None = None     # Rücklauftemperatur °C
    dhw_temperature: float | None = None        # Warmwassertemperatur °C
    outside_temperature: float | None = None    # Außentemperatur °C
    mode: HeatPumpMode = HeatPumpMode.NORMAL
    compressor_active: bool = False
    heating_setpoint: float = 20.0              # Heizkreis-Solltemperatur °C
    dhw_setpoint: float = 48.0                  # WW-Solltemperatur °C
    cop: float | None = None                    # Leistungszahl


# --- Controller ---

class BoostState(str, Enum):
    IDLE = "idle"
    HEATING_BOOST = "heating_boost"
    WW_BOOST = "ww_boost"


class ControllerStatus(BaseModel):
    """Aktueller Zustand der Steuerlogik."""
    state: BoostState = BoostState.IDLE
    heating_boosted: bool = False
    ww_boosted: bool = False
    surplus_watts: float = 0.0
    last_boost_start: datetime | None = None
    last_boost_end: datetime | None = None
    active: bool = False  # Innerhalb des Zeitfensters


# --- API ---

class SystemStatus(BaseModel):
    """Gesamtstatus für API und WebSocket."""
    sma: SMAMeterData | None = None
    heatpump: HeatPumpData | None = None
    controller: ControllerStatus
    config_active: bool = True


class ConfigUpdate(BaseModel):
    """Konfigurationsänderung via API."""
    surplus_on: int | None = None
    surplus_off: int | None = None
    ww_boost: int | None = None
    heating_normal: float | None = None
    heating_boost: float | None = None
    ww_normal: float | None = None
    ww_boost_temp: float | None = None
    active_hours: list[int] | None = None


class ConfigResponse(BaseModel):
    """Aktuelle Konfiguration als API-Antwort."""
    thresholds: dict
    temperatures: dict
    timing: dict
