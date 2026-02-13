"""Steuerlogik – PV-Überschuss-abhängige Wärmepumpenregelung.

Regeln:
  1. PV-Überschuss-Heizen: Einspeisung > surplus_on → Heizkreis-Soll anheben
  2. WW-Solar-Boost: Einspeisung > ww_boost → WW-Einmalladung aktivieren
  3. Rücknahme: Einspeisung < surplus_off → Sollwerte zurücksetzen

Hysterese:
  - Mindestlaufzeit 15 Min nach Boost-Start
  - Mindestpause 10 Min nach Boost-Ende
  - Schutz vor Kompressor-Taktung
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from solartherm.config import AppConfig
from solartherm.models import BoostState, ControllerStatus, SMAMeterData
from solartherm.viessmann_client import ViessmannClient

logger = logging.getLogger(__name__)


class Controller:
    """Zentrale Steuerlogik für PV-optimierten Wärmepumpenbetrieb."""

    def __init__(self, config: AppConfig, viessmann: ViessmannClient) -> None:
        self._config = config
        self._viessmann = viessmann

        # Zustand
        self._state = BoostState.IDLE
        self._heating_boosted = False
        self._ww_boosted = False
        self._last_boost_start: datetime | None = None
        self._last_boost_end: datetime | None = None
        self._surplus_watts: float = 0.0

    @property
    def status(self) -> ControllerStatus:
        return ControllerStatus(
            state=self._state,
            heating_boosted=self._heating_boosted,
            ww_boosted=self._ww_boosted,
            surplus_watts=self._surplus_watts,
            last_boost_start=self._last_boost_start,
            last_boost_end=self._last_boost_end,
            active=self._is_active_time(),
        )

    def update_config(self, config: AppConfig) -> None:
        """Konfiguration zur Laufzeit aktualisieren."""
        self._config = config

    def evaluate(self, meter_data: SMAMeterData | None, now: datetime | None = None) -> None:
        """Zyklische Bewertung: prüft Regeln und steuert die WP.

        Args:
            meter_data: Aktuelle SMA Energy Meter Daten.
            now: Aktueller Zeitpunkt (für Testbarkeit).
        """
        if now is None:
            now = datetime.now(timezone.utc)

        if meter_data is None:
            logger.debug("Keine SMA-Daten verfügbar, überspringe Zyklus")
            return

        # PV-Überschuss = Einspeisung (positive Werte = ins Netz)
        # power_feedin ist bereits positiv wenn eingespeist wird
        surplus = meter_data.power_feedin
        self._surplus_watts = surplus

        # Außerhalb des Zeitfensters → alles zurücksetzen
        if not self._is_active_time(now):
            if self._heating_boosted or self._ww_boosted:
                logger.info("Außerhalb Zeitfenster – Boost wird zurückgenommen")
                self._deactivate_all(now)
            return

        # Mindestpause nach letztem Boost-Ende prüfen
        if not self._pause_elapsed(now):
            logger.debug(
                "Mindestpause aktiv, noch %.0fs verbleibend",
                self._remaining_pause(now),
            )
            return

        # --- Regel 2: WW-Solar-Boost ---
        if surplus >= self._config.thresholds.ww_boost:
            if not self._heating_boosted:
                self._activate_heating_boost(now)
            if not self._ww_boosted:
                self._activate_ww_boost(now)
            return

        # --- Regel 1: PV-Überschuss-Heizen ---
        if surplus >= self._config.thresholds.surplus_on:
            if not self._heating_boosted:
                self._activate_heating_boost(now)
            # WW-Boost beenden falls Überschuss unter ww_boost gefallen
            if self._ww_boosted and self._min_run_elapsed(now):
                self._deactivate_ww_boost(now)
            return

        # --- Regel 3: Rücknahme ---
        if surplus < self._config.thresholds.surplus_off:
            if (self._heating_boosted or self._ww_boosted) and self._min_run_elapsed(now):
                logger.info(
                    "Überschuss (%.0fW) unter Schwelle (%dW) – Rücknahme",
                    surplus,
                    self._config.thresholds.surplus_off,
                )
                self._deactivate_all(now)

    # --- Aktivierung / Deaktivierung ---

    def _activate_heating_boost(self, now: datetime) -> None:
        """Heizkreis-Solltemperatur anheben."""
        target = self._config.temperatures.heating_boost
        success = self._viessmann.set_heating_temperature("normal", target)
        if success:
            self._heating_boosted = True
            if self._last_boost_start is None:
                self._last_boost_start = now
            self._state = BoostState.HEATING_BOOST
            logger.info(
                "Heizung-Boost aktiviert: Soll=%.1f°C (Überschuss: %.0fW)",
                target,
                self._surplus_watts,
            )

    def _activate_ww_boost(self, now: datetime) -> None:
        """WW-Einmalladung aktivieren."""
        success = self._viessmann.activate_dhw_once()
        if success:
            self._ww_boosted = True
            if self._last_boost_start is None:
                self._last_boost_start = now
            self._state = BoostState.WW_BOOST
            logger.info(
                "WW-Boost aktiviert (Überschuss: %.0fW)",
                self._surplus_watts,
            )

    def _deactivate_heating_boost(self, now: datetime) -> None:
        """Heizkreis-Solltemperatur zurücksetzen."""
        target = self._config.temperatures.heating_normal
        self._viessmann.set_heating_temperature("normal", target)
        self._heating_boosted = False
        logger.info("Heizung-Boost deaktiviert: Soll=%.1f°C", target)

    def _deactivate_ww_boost(self, now: datetime) -> None:
        """WW-Einmalladung deaktivieren."""
        self._viessmann.deactivate_dhw_once()
        self._ww_boosted = False
        logger.info("WW-Boost deaktiviert")

    def _deactivate_all(self, now: datetime) -> None:
        """Alle Boosts deaktivieren."""
        if self._heating_boosted:
            self._deactivate_heating_boost(now)
        if self._ww_boosted:
            self._deactivate_ww_boost(now)
        self._state = BoostState.IDLE
        self._last_boost_end = now
        self._last_boost_start = None

    def force_ww_boost(self) -> bool:
        """Manueller WW-Boost (unabhängig vom PV-Überschuss)."""
        success = self._viessmann.activate_dhw_once()
        if success:
            self._ww_boosted = True
            self._last_boost_start = datetime.now(timezone.utc)
            self._state = BoostState.WW_BOOST
        return success

    # --- Hysterese-Prüfungen ---

    def _min_run_elapsed(self, now: datetime) -> bool:
        """Prüft ob die Mindestlaufzeit seit Boost-Start vergangen ist."""
        if self._last_boost_start is None:
            return True
        elapsed = (now - self._last_boost_start).total_seconds()
        return elapsed >= self._config.timing.min_run_time

    def _pause_elapsed(self, now: datetime) -> bool:
        """Prüft ob die Mindestpause seit letztem Boost-Ende vergangen ist."""
        if self._last_boost_end is None:
            return True
        # Wenn aktuell ein Boost aktiv ist, keine Pausenprüfung
        if self._heating_boosted or self._ww_boosted:
            return True
        elapsed = (now - self._last_boost_end).total_seconds()
        return elapsed >= self._config.timing.min_pause_time

    def _remaining_pause(self, now: datetime) -> float:
        """Verbleibende Pausenzeit in Sekunden."""
        if self._last_boost_end is None:
            return 0.0
        elapsed = (now - self._last_boost_end).total_seconds()
        remaining = self._config.timing.min_pause_time - elapsed
        return max(0.0, remaining)

    def _is_active_time(self, now: datetime | None = None) -> bool:
        """Prüft ob die aktuelle Uhrzeit im konfigurierten Zeitfenster liegt."""
        if now is None:
            now = datetime.now()
        hour = now.hour
        start_hour, end_hour = self._config.timing.active_hours
        return start_hour <= hour < end_hour
