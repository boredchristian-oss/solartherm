"""SMA Energy Meter – Speedwire/Multicast Protokoll Anbindung.

Empfängt UDP-Multicast-Pakete vom SMA Energy Meter auf 239.12.255.254:9522
und dekodiert das SMA Speedwire Binärprotokoll.

Protokollstruktur (SMA Energy Meter Telegramm):
  Offset  Größe  Beschreibung
  0       4      "SMA\0" Magic Bytes
  4       2      Gesamtlänge der Nutzdaten
  6       2      Tag-Typ (0x02A0 = SMA-Net 2.0)
  8       2      Tag-Gruppe
  10      2      Payload-Länge
  12      2      Protokoll-ID (0x6069 = Energy Meter)
  14      2      SUSy-ID
  16      4      Seriennummer
  20      4      Zeitstempel (ms seit Mitternacht)

  Ab Offset 28: OBIS-basierte Messwerte
    Byte 0: Kanal (1=Summe, 21/41/61=L1/L2/L3)
    Byte 1: Messindex
    Byte 2: Datentyp (4=Momentanwert 4 Byte, 8=Zählerstand 8 Byte)
    Byte 3: Tarif
    Bytes 4-7 bzw. 4-11: Messwert (Big-Endian)
  Ende: Alle 4 OBIS-Bytes = 0x00
"""

from __future__ import annotations

import asyncio
import logging
import socket
import struct
from datetime import datetime, timezone

from solartherm.models import SMAMeterData

logger = logging.getLogger(__name__)

# SMA Speedwire Konstanten
SMA_MAGIC = b"SMA\0"
PROTOCOL_EM = 0x6069  # Energy Meter Protokoll-ID
HEADER_SIZE = 28       # Bytes bis zum Beginn der Messdaten

# OBIS-Kanal-Zuordnung: (Kanal, Index) → Beschreibung
# Datentyp 4 = Momentanwert (0.1 W), Datentyp 8 = Zählerstand (Ws)
OBIS_POWER_CONSUMPTION = (1, 4)    # Wirkleistung Bezug, 0.1 W
OBIS_POWER_FEEDIN = (2, 4)         # Wirkleistung Einspeisung, 0.1 W
OBIS_ENERGY_CONSUMPTION = (1, 8)   # Wirkenergie Bezug, Ws
OBIS_ENERGY_FEEDIN = (2, 8)        # Wirkenergie Einspeisung, Ws
OBIS_POWER_L1_CONSUMPTION = (21, 4)
OBIS_POWER_L1_FEEDIN = (22, 4)
OBIS_POWER_L2_CONSUMPTION = (41, 4)
OBIS_POWER_L2_FEEDIN = (42, 4)
OBIS_POWER_L3_CONSUMPTION = (61, 4)
OBIS_POWER_L3_FEEDIN = (62, 4)


def parse_speedwire_packet(data: bytes) -> SMAMeterData | None:
    """Dekodiert ein SMA Speedwire Energy Meter Telegramm.

    Args:
        data: Rohe UDP-Paketdaten.

    Returns:
        SMAMeterData bei Erfolg, None bei ungültigem Paket.
    """
    if len(data) < HEADER_SIZE:
        return None

    # Magic-Bytes prüfen
    if data[0:4] != SMA_MAGIC:
        return None

    # Protokoll-ID prüfen (Energy Meter = 0x6069)
    protocol_id = struct.unpack_from(">H", data, 12)[0]
    if protocol_id != PROTOCOL_EM:
        logger.debug("Kein EM-Paket, Protokoll-ID: 0x%04X", protocol_id)
        return None

    # Header-Felder extrahieren
    susy_id = struct.unpack_from(">H", data, 14)[0]
    serial = struct.unpack_from(">I", data, 16)[0]
    _timestamp_ms = struct.unpack_from(">I", data, 20)[0]

    # OBIS-Messwerte dekodieren
    values: dict[tuple[int, int], float] = {}
    pos = HEADER_SIZE

    while pos + 4 <= len(data):
        channel = data[pos]
        index = data[pos + 1]
        dtype = data[pos + 2]
        _tariff = data[pos + 3]

        # Ende-Markierung: alle Bytes 0
        if channel == 0 and index == 0 and dtype == 0 and _tariff == 0:
            break

        if dtype == 4 and pos + 8 <= len(data):
            # Momentanwert: 4 Bytes, Big-Endian, unsigned
            raw_value = struct.unpack_from(">I", data, pos + 4)[0]
            values[(channel, index)] = raw_value
            pos += 8
        elif dtype == 8 and pos + 12 <= len(data):
            # Zählerstand: 8 Bytes, Big-Endian, unsigned
            raw_value = struct.unpack_from(">Q", data, pos + 4)[0]
            values[(channel, index)] = raw_value
            pos += 12
        else:
            # Unbekannter Datentyp, 4 Bytes überspringen
            pos += 8

    # Messwerte in physikalische Einheiten umrechnen
    power_consumption = values.get(OBIS_POWER_CONSUMPTION, 0) / 10.0  # W
    power_feedin = values.get(OBIS_POWER_FEEDIN, 0) / 10.0            # W

    # Zählerstände: Ws → kWh (÷ 3_600_000)
    energy_consumption = values.get(OBIS_ENERGY_CONSUMPTION, 0) / 3_600_000.0
    energy_feedin = values.get(OBIS_ENERGY_FEEDIN, 0) / 3_600_000.0

    # Netzleistung mit Vorzeichen: positiv = Bezug, negativ = Einspeisung
    power_grid = power_consumption - power_feedin

    return SMAMeterData(
        timestamp=datetime.now(timezone.utc),
        power_consumption=round(power_consumption, 1),
        power_feedin=round(power_feedin, 1),
        power_grid=round(power_grid, 1),
        energy_consumption=round(energy_consumption, 3),
        energy_feedin=round(energy_feedin, 3),
        serial=serial,
        susy_id=susy_id,
    )


class SMAEnergyMeter:
    """Asynchroner Listener für SMA Energy Meter Speedwire-Daten."""

    def __init__(
        self,
        multicast_group: str = "239.12.255.254",
        multicast_port: int = 9522,
        energy_meter_ip: str = "",
    ) -> None:
        self.multicast_group = multicast_group
        self.multicast_port = multicast_port
        self.energy_meter_ip = energy_meter_ip
        self._latest: SMAMeterData | None = None
        self._running = False
        self._socket: socket.socket | None = None

    @property
    def latest(self) -> SMAMeterData | None:
        return self._latest

    def _create_multicast_socket(self) -> socket.socket:
        """Erstellt und konfiguriert den Multicast-UDP-Socket."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        # Auf macOS SO_REUSEPORT setzen
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except AttributeError:
            pass

        sock.bind(("", self.multicast_port))

        # Multicast-Gruppe beitreten
        mreq = struct.pack(
            "4s4s",
            socket.inet_aton(self.multicast_group),
            socket.inet_aton("0.0.0.0"),
        )
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        sock.setblocking(False)
        return sock

    async def start(self) -> None:
        """Startet den Multicast-Listener als asynchrone Task."""
        self._running = True
        self._socket = self._create_multicast_socket()
        logger.info(
            "SMA Speedwire Listener gestartet auf %s:%d",
            self.multicast_group,
            self.multicast_port,
        )

        loop = asyncio.get_event_loop()
        while self._running:
            try:
                data = await asyncio.wait_for(
                    loop.run_in_executor(None, self._socket.recv, 1024),
                    timeout=5.0,
                )
                meter_data = parse_speedwire_packet(data)
                if meter_data is not None:
                    # Optional: Seriennummer filtern
                    self._latest = meter_data
                    logger.debug(
                        "EM Daten: Bezug=%.1fW, Einspeisung=%.1fW, Netz=%.1fW",
                        meter_data.power_consumption,
                        meter_data.power_feedin,
                        meter_data.power_grid,
                    )
            except TimeoutError:
                continue
            except BlockingIOError:
                await asyncio.sleep(0.1)
            except OSError as exc:
                if self._running:
                    logger.error("Socket-Fehler: %s", exc)
                    await asyncio.sleep(1.0)

    def stop(self) -> None:
        """Stoppt den Listener und schließt den Socket."""
        self._running = False
        if self._socket:
            try:
                # Multicast-Gruppe verlassen
                mreq = struct.pack(
                    "4s4s",
                    socket.inet_aton(self.multicast_group),
                    socket.inet_aton("0.0.0.0"),
                )
                self._socket.setsockopt(
                    socket.IPPROTO_IP, socket.IP_DROP_MEMBERSHIP, mreq
                )
            except OSError:
                pass
            self._socket.close()
            self._socket = None
        logger.info("SMA Speedwire Listener gestoppt")
