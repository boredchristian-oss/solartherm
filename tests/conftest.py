"""Gemeinsame Fixtures für alle Tests."""

from __future__ import annotations

import struct
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from solartherm.config import (
    AppConfig,
    SMAConfig,
    TemperaturesConfig,
    ThresholdsConfig,
    TimingConfig,
    ViessmannConfig,
)
from solartherm.models import SMAMeterData
from solartherm.sma_client import PROTOCOL_EM, SMA_MAGIC
from solartherm.viessmann_client import ViessmannClient


@pytest.fixture
def app_config() -> AppConfig:
    """Standard-Testkonfiguration."""
    return AppConfig(
        sma=SMAConfig(),
        viessmann=ViessmannConfig(),
        thresholds=ThresholdsConfig(
            surplus_on=500,
            surplus_off=200,
            ww_boost=2000,
        ),
        temperatures=TemperaturesConfig(
            heating_normal=20.0,
            heating_boost=23.0,
            ww_normal=48.0,
            ww_boost=58.0,
        ),
        timing=TimingConfig(
            min_run_time=900,
            min_pause_time=600,
            active_hours=[8, 20],
            check_interval=30,
        ),
    )


@pytest.fixture
def mock_viessmann() -> ViessmannClient:
    """Mock-ViessmannClient der keine echte API-Verbindung braucht."""
    client = MagicMock(spec=ViessmannClient)
    client.connected = True
    client.set_heating_temperature.return_value = True
    client.activate_dhw_once.return_value = True
    client.deactivate_dhw_once.return_value = True
    client.set_mode.return_value = True
    return client


def build_speedwire_packet(
    power_consumption_w: float = 0.0,
    power_feedin_w: float = 0.0,
    energy_consumption_wh: float = 0.0,
    energy_feedin_wh: float = 0.0,
    serial: int = 123456789,
    susy_id: int = 270,
) -> bytes:
    """Baut ein synthetisches SMA Speedwire Energy Meter Paket.

    Args:
        power_consumption_w: Bezugsleistung in Watt
        power_feedin_w: Einspeiseleistung in Watt
        energy_consumption_wh: Bezugszähler in Wh
        energy_feedin_wh: Einspeisezähler in Wh
        serial: Seriennummer
        susy_id: SUSy-ID
    """
    # OBIS-Messwerte zusammenbauen
    obis_data = bytearray()

    # Bezugsleistung: Kanal 1, Index 4, Typ 4 (Momentan), Tarif 0
    # Wert in 0.1W
    obis_data += struct.pack(">BBBBI", 1, 4, 4, 0, int(power_consumption_w * 10))

    # Einspeiseleistung: Kanal 2, Index 4, Typ 4, Tarif 0
    obis_data += struct.pack(">BBBBI", 2, 4, 4, 0, int(power_feedin_w * 10))

    # Bezugszähler: Kanal 1, Index 8, Typ 8 (Zähler), Tarif 0
    # Wert in Ws (Wattsekunden)
    energy_consumption_ws = int(energy_consumption_wh * 3600)
    obis_data += struct.pack(">BBBBQ", 1, 8, 8, 0, energy_consumption_ws)

    # Einspeisezähler: Kanal 2, Index 8, Typ 8, Tarif 0
    energy_feedin_ws = int(energy_feedin_wh * 3600)
    obis_data += struct.pack(">BBBBQ", 2, 8, 8, 0, energy_feedin_ws)

    # Ende-Markierung
    obis_data += struct.pack(">BBBB", 0, 0, 0, 0)

    # Header zusammenbauen (28 Bytes)
    payload_len = len(obis_data)
    header = bytearray(28)

    # Magic "SMA\0"
    header[0:4] = SMA_MAGIC

    # Gesamtlänge
    struct.pack_into(">H", header, 4, 28 + payload_len)

    # Tag-Typ SMA-Net 2.0
    struct.pack_into(">H", header, 6, 0x02A0)

    # Gruppe
    struct.pack_into(">H", header, 8, 0x0001)

    # Payload-Länge
    struct.pack_into(">H", header, 10, payload_len + 12)

    # Protokoll-ID (Energy Meter)
    struct.pack_into(">H", header, 12, PROTOCOL_EM)

    # SUSy-ID
    struct.pack_into(">H", header, 14, susy_id)

    # Seriennummer
    struct.pack_into(">I", header, 16, serial)

    # Zeitstempel (ms seit Mitternacht)
    struct.pack_into(">I", header, 20, 43200000)  # 12:00:00

    return bytes(header + obis_data)


@pytest.fixture
def make_meter_data():
    """Factory-Fixture für SMAMeterData mit konfigurierbarem Überschuss."""
    def _make(
        feedin: float = 0.0,
        consumption: float = 0.0,
    ) -> SMAMeterData:
        return SMAMeterData(
            timestamp=datetime.now(timezone.utc),
            power_consumption=consumption,
            power_feedin=feedin,
            power_grid=consumption - feedin,
            energy_consumption=1000.0,
            energy_feedin=500.0,
            serial=123456789,
            susy_id=270,
        )
    return _make
