"""Konfiguration aus config.yaml und Umgebungsvariablen laden."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class SMAConfig:
    energy_meter_ip: str = "192.168.1.141"
    multicast_group: str = "239.12.255.254"
    multicast_port: int = 9522


@dataclass
class ViessmannConfig:
    client_id: str = ""
    email: str = ""
    password: str = ""


@dataclass
class ThresholdsConfig:
    surplus_on: int = 500
    surplus_off: int = 200
    ww_boost: int = 2000


@dataclass
class TemperaturesConfig:
    heating_normal: float = 20.0
    heating_boost: float = 23.0
    ww_normal: float = 48.0
    ww_boost: float = 58.0


@dataclass
class TimingConfig:
    min_run_time: int = 900
    min_pause_time: int = 600
    active_hours: list[int] = field(default_factory=lambda: [8, 20])
    check_interval: int = 30


@dataclass
class AppConfig:
    sma: SMAConfig = field(default_factory=SMAConfig)
    viessmann: ViessmannConfig = field(default_factory=ViessmannConfig)
    thresholds: ThresholdsConfig = field(default_factory=ThresholdsConfig)
    temperatures: TemperaturesConfig = field(default_factory=TemperaturesConfig)
    timing: TimingConfig = field(default_factory=TimingConfig)


def load_config(path: str | Path = "config.yaml") -> AppConfig:
    """Konfiguration aus YAML-Datei laden, mit .env-Überschreibung."""
    path = Path(path)
    raw: dict = {}
    if path.exists():
        with open(path) as f:
            raw = yaml.safe_load(f) or {}

    sma_raw = raw.get("sma", {})
    viessmann_raw = raw.get("viessmann", {})
    thresholds_raw = raw.get("thresholds", {})
    temps_raw = raw.get("temperatures", {})
    timing_raw = raw.get("timing", {})

    # Umgebungsvariablen überschreiben Viessmann-Credentials
    viessmann_raw["client_id"] = (
        os.getenv("VIESSMANN_CLIENT_ID") or viessmann_raw.get("client_id", "")
    )
    viessmann_raw["email"] = (
        os.getenv("VIESSMANN_EMAIL") or viessmann_raw.get("email", "")
    )
    viessmann_raw["password"] = (
        os.getenv("VIESSMANN_PASSWORD") or viessmann_raw.get("password", "")
    )

    return AppConfig(
        sma=SMAConfig(**sma_raw),
        viessmann=ViessmannConfig(**viessmann_raw),
        thresholds=ThresholdsConfig(
            surplus_on=thresholds_raw.get("surplus_on", 500),
            surplus_off=thresholds_raw.get("surplus_off", 200),
            ww_boost=thresholds_raw.get("ww_boost", 2000),
        ),
        temperatures=TemperaturesConfig(
            heating_normal=temps_raw.get("heating_normal", 20.0),
            heating_boost=temps_raw.get("heating_boost", 23.0),
            ww_normal=temps_raw.get("ww_normal", 48.0),
            ww_boost=temps_raw.get("ww_boost", 58.0),
        ),
        timing=TimingConfig(
            min_run_time=timing_raw.get("min_run_time", 900),
            min_pause_time=timing_raw.get("min_pause_time", 600),
            active_hours=timing_raw.get("active_hours", [8, 20]),
            check_interval=timing_raw.get("check_interval", 30),
        ),
    )
