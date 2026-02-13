"""Viessmann Vitocal 222-S Anbindung via PyViCare / ViCare Cloud API.

Nutzt die PyViCare-Bibliothek für OAuth2-authentifizierten Zugriff
auf die Viessmann ViCare API über das Vitoconnect OPTO2 Modul.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from solartherm.config import ViessmannConfig
from solartherm.models import HeatPumpData, HeatPumpMode

logger = logging.getLogger(__name__)


class ViessmannClient:
    """Wrapper um PyViCare für die Vitocal 222-S Wärmepumpe."""

    def __init__(self, config: ViessmannConfig) -> None:
        self._config = config
        self._vicare = None
        self._device = None
        self._connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def connect(self) -> None:
        """Verbindung zur ViCare API herstellen."""
        try:
            from PyViCare.PyViCare import PyViCare  # type: ignore[import-untyped]
        except ImportError:
            logger.error(
                "PyViCare nicht installiert. Bitte 'pip install PyViCare' ausführen."
            )
            raise

        if not self._config.client_id or not self._config.email:
            logger.error("Viessmann Credentials nicht konfiguriert")
            return

        try:
            self._vicare = PyViCare()
            self._vicare.initWithCredentials(
                self._config.email,
                self._config.password,
                self._config.client_id,
                "/tmp/viessmann_token.save",
            )

            device_list = self._vicare.devices
            if not device_list:
                logger.error("Keine Viessmann-Geräte gefunden")
                return

            # Erstes Gerät verwenden (Vitocal 222-S)
            self._device = device_list[0]
            self._connected = True
            logger.info(
                "Verbunden mit Viessmann Gerät: %s (Serial: %s)",
                getattr(self._device, "getModel", lambda: "unbekannt")(),
                getattr(self._device, "getSerial", lambda: "unbekannt")(),
            )
        except Exception:
            logger.exception("Fehler beim Verbinden mit ViCare API")
            self._connected = False

    def _get_heat_pump(self):
        """Gibt das Wärmepumpen-Objekt zurück (asHeatPump)."""
        if self._device is None:
            return None
        try:
            return self._device.asHeatPump()
        except Exception:
            logger.debug("Gerät unterstützt asHeatPump() nicht, verwende asGeneric()")
            return self._device.asAutoDetectDevice()

    def read_status(self) -> HeatPumpData:
        """Aktuellen Status der Wärmepumpe auslesen."""
        data = HeatPumpData(timestamp=datetime.now(timezone.utc))

        if not self._connected or self._device is None:
            return data

        hp = self._get_heat_pump()
        if hp is None:
            return data

        # Temperaturen auslesen
        data.supply_temperature = self._safe_read(
            hp, "getSupplyTemperature"
        )
        data.return_temperature = self._safe_read(
            hp, "getReturnTemperature"
        )
        data.outside_temperature = self._safe_read(
            hp, "getOutsideTemperature"
        )

        # Warmwasser-Temperatur
        data.dhw_temperature = self._safe_read(
            hp, "getDomesticHotWaterStorageTemperature"
        ) or self._safe_read(hp, "getDomesticHotWaterTemperature")

        # Betriebsmodus
        mode_str = self._safe_read(hp, "getActiveMode")
        if mode_str:
            mode_map = {
                "normal": HeatPumpMode.NORMAL,
                "reduced": HeatPumpMode.REDUCED,
                "comfort": HeatPumpMode.COMFORT,
                "standby": HeatPumpMode.STANDBY,
            }
            data.mode = mode_map.get(str(mode_str).lower(), HeatPumpMode.NORMAL)

        # Kompressor
        compressor = self._safe_read(hp, "getCompressorActive")
        data.compressor_active = bool(compressor) if compressor is not None else False

        # Solltemperaturen
        heating_setpoint = self._safe_read(
            hp, "getDesiredTemperatureForProgram", "normal"
        )
        if heating_setpoint is not None:
            data.heating_setpoint = float(heating_setpoint)

        dhw_setpoint = self._safe_read(
            hp, "getDomesticHotWaterDesiredTemperature"
        )
        if dhw_setpoint is not None:
            data.dhw_setpoint = float(dhw_setpoint)

        logger.debug(
            "WP Status: VL=%.1f°C, RL=%s°C, WW=%.1f°C, AT=%.1f°C, Kompressor=%s",
            data.supply_temperature or 0,
            data.return_temperature,
            data.dhw_temperature or 0,
            data.outside_temperature or 0,
            data.compressor_active,
        )
        return data

    def set_heating_temperature(self, program: str, temperature: float) -> bool:
        """Heizkreis-Solltemperatur für ein Programm setzen.

        Args:
            program: "normal", "reduced" oder "comfort"
            temperature: Solltemperatur in °C
        """
        hp = self._get_heat_pump()
        if hp is None:
            return False

        try:
            hp.setDesiredTemperatureForProgram(program, temperature)
            logger.info(
                "Heizkreis-Solltemperatur '%s' auf %.1f°C gesetzt",
                program, temperature,
            )
            return True
        except Exception:
            logger.exception("Fehler beim Setzen der Heiztemperatur")
            return False

    def activate_dhw_once(self) -> bool:
        """Warmwasser-Einmalladung (Boost) aktivieren.

        Nutzt die Einmalladungs-Funktion der Vitocal 222-S,
        die den integrierten WW-Speicher als Energiepuffer nutzt.
        """
        hp = self._get_heat_pump()
        if hp is None:
            return False

        try:
            hp.activateOneTimeDhwCharge()
            logger.info("WW-Einmalladung aktiviert")
            return True
        except AttributeError:
            # Fallback: DomesticHotWater
            try:
                hp.setDomesticHotWaterTemperature(58)
                logger.info("WW-Temperatur auf 58°C angehoben (Fallback)")
                return True
            except Exception:
                logger.exception("Fehler beim WW-Boost (Fallback)")
                return False
        except Exception:
            logger.exception("Fehler beim Aktivieren der WW-Einmalladung")
            return False

    def deactivate_dhw_once(self) -> bool:
        """Warmwasser-Einmalladung deaktivieren."""
        hp = self._get_heat_pump()
        if hp is None:
            return False

        try:
            hp.deactivateOneTimeDhwCharge()
            logger.info("WW-Einmalladung deaktiviert")
            return True
        except Exception:
            logger.exception("Fehler beim Deaktivieren der WW-Einmalladung")
            return False

    def set_mode(self, mode: str) -> bool:
        """Betriebsmodus der Wärmepumpe setzen.

        Args:
            mode: "normal", "reduced", "comfort" oder "standby"
        """
        hp = self._get_heat_pump()
        if hp is None:
            return False

        try:
            hp.setMode(mode)
            logger.info("Betriebsmodus auf '%s' gesetzt", mode)
            return True
        except Exception:
            logger.exception("Fehler beim Setzen des Betriebsmodus")
            return False

    @staticmethod
    def _safe_read(device, method: str, *args):
        """Sicherer Aufruf einer PyViCare-Methode mit Fehlerbehandlung."""
        try:
            func = getattr(device, method, None)
            if func is None:
                return None
            return func(*args) if args else func()
        except Exception:
            logger.debug("Fehler beim Lesen von %s", method)
            return None
