"""Tests für die SMA Speedwire Protokoll-Dekodierung."""

from __future__ import annotations

import struct

from solartherm.sma_client import (
    HEADER_SIZE,
    PROTOCOL_EM,
    SMA_MAGIC,
    parse_speedwire_packet,
)
from tests.conftest import build_speedwire_packet


class TestParseSpeedwirePacket:
    """Tests für parse_speedwire_packet()."""

    def test_valid_packet_with_consumption(self):
        """Paket mit Netzbezug wird korrekt dekodiert."""
        packet = build_speedwire_packet(
            power_consumption_w=1500.0,
            power_feedin_w=0.0,
            energy_consumption_wh=10_000_000,
            energy_feedin_wh=5_000_000,
        )
        result = parse_speedwire_packet(packet)

        assert result is not None
        assert result.power_consumption == 1500.0
        assert result.power_feedin == 0.0
        assert result.power_grid == 1500.0  # Positiv = Bezug
        assert result.serial == 123456789
        assert result.susy_id == 270

    def test_valid_packet_with_feedin(self):
        """Paket mit Einspeisung (PV-Überschuss) wird korrekt dekodiert."""
        packet = build_speedwire_packet(
            power_consumption_w=0.0,
            power_feedin_w=3200.0,
        )
        result = parse_speedwire_packet(packet)

        assert result is not None
        assert result.power_consumption == 0.0
        assert result.power_feedin == 3200.0
        assert result.power_grid == -3200.0  # Negativ = Einspeisung

    def test_valid_packet_mixed_power(self):
        """Paket mit gleichzeitigem Bezug und Einspeisung (verschiedene Phasen)."""
        packet = build_speedwire_packet(
            power_consumption_w=800.0,
            power_feedin_w=2500.0,
        )
        result = parse_speedwire_packet(packet)

        assert result is not None
        assert result.power_consumption == 800.0
        assert result.power_feedin == 2500.0
        assert result.power_grid == -1700.0

    def test_energy_counter_conversion(self):
        """Zählerstände werden korrekt von Ws nach kWh umgerechnet."""
        packet = build_speedwire_packet(
            energy_consumption_wh=12_345_678,  # 12345.678 kWh
            energy_feedin_wh=9_876_543,        # 9876.543 kWh
        )
        result = parse_speedwire_packet(packet)

        assert result is not None
        assert abs(result.energy_consumption - 12345.678) < 0.01
        assert abs(result.energy_feedin - 9876.543) < 0.01

    def test_reject_too_short_packet(self):
        """Zu kurze Pakete werden abgelehnt."""
        assert parse_speedwire_packet(b"") is None
        assert parse_speedwire_packet(b"SMA\0" + b"\x00" * 10) is None
        assert parse_speedwire_packet(b"\x00" * 27) is None

    def test_reject_wrong_magic(self):
        """Pakete ohne SMA-Magic werden abgelehnt."""
        packet = build_speedwire_packet(power_consumption_w=100.0)
        broken = b"XXX\0" + packet[4:]
        assert parse_speedwire_packet(broken) is None

    def test_reject_wrong_protocol(self):
        """Pakete mit falschem Protokoll-ID werden abgelehnt."""
        packet = bytearray(build_speedwire_packet(power_consumption_w=100.0))
        # Protokoll-ID auf Inverter (0x6065) ändern
        struct.pack_into(">H", packet, 12, 0x6065)
        assert parse_speedwire_packet(bytes(packet)) is None

    def test_serial_and_susy_id(self):
        """Seriennummer und SUSy-ID werden korrekt extrahiert."""
        packet = build_speedwire_packet(
            serial=987654321,
            susy_id=349,
        )
        result = parse_speedwire_packet(packet)

        assert result is not None
        assert result.serial == 987654321
        assert result.susy_id == 349

    def test_zero_values(self):
        """Paket mit Nullwerten wird korrekt verarbeitet."""
        packet = build_speedwire_packet(
            power_consumption_w=0.0,
            power_feedin_w=0.0,
            energy_consumption_wh=0,
            energy_feedin_wh=0,
        )
        result = parse_speedwire_packet(packet)

        assert result is not None
        assert result.power_consumption == 0.0
        assert result.power_feedin == 0.0
        assert result.power_grid == 0.0

    def test_fractional_power_values(self):
        """Werte mit 0.1W-Auflösung werden korrekt gerundet."""
        # 123.4 W → raw = 1234 (in 0.1W)
        packet = build_speedwire_packet(power_consumption_w=123.4)
        result = parse_speedwire_packet(packet)

        assert result is not None
        assert result.power_consumption == 123.4

    def test_packet_with_only_end_marker(self):
        """Paket ohne Messwerte (nur Ende-Markierung) wird verarbeitet."""
        header = bytearray(HEADER_SIZE)
        header[0:4] = SMA_MAGIC
        struct.pack_into(">H", header, 12, PROTOCOL_EM)
        struct.pack_into(">H", header, 14, 270)
        struct.pack_into(">I", header, 16, 111)

        # Nur Ende-Markierung
        data = bytes(header) + struct.pack(">BBBB", 0, 0, 0, 0)
        result = parse_speedwire_packet(data)

        assert result is not None
        assert result.power_consumption == 0.0
        assert result.power_feedin == 0.0


class TestSMAEnergyMeter:
    """Tests für die SMAEnergyMeter-Klasse."""

    def test_initial_state(self):
        from solartherm.sma_client import SMAEnergyMeter

        meter = SMAEnergyMeter()
        assert meter.latest is None
        assert meter.multicast_group == "239.12.255.254"
        assert meter.multicast_port == 9522

    def test_custom_config(self):
        from solartherm.sma_client import SMAEnergyMeter

        meter = SMAEnergyMeter(
            multicast_group="239.12.255.100",
            multicast_port=9999,
            energy_meter_ip="10.0.0.1",
        )
        assert meter.multicast_group == "239.12.255.100"
        assert meter.multicast_port == 9999
        assert meter.energy_meter_ip == "10.0.0.1"
