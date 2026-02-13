"""Tests für die Steuerlogik mit Hysterese und Kompressorschutz."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from solartherm.controller import Controller
from solartherm.models import BoostState


class TestControllerBasicRules:
    """Tests für die grundlegenden Steuerregeln."""

    def test_idle_no_surplus(self, app_config, mock_viessmann, make_meter_data):
        """Kein Überschuss → bleibt im IDLE."""
        ctrl = Controller(app_config, mock_viessmann)
        now = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

        ctrl.evaluate(make_meter_data(feedin=100), now=now)

        assert ctrl.status.state == BoostState.IDLE
        assert not ctrl.status.heating_boosted
        mock_viessmann.set_heating_temperature.assert_not_called()

    def test_heating_boost_on_surplus(self, app_config, mock_viessmann, make_meter_data):
        """Überschuss > surplus_on → Heizung-Boost aktiviert."""
        ctrl = Controller(app_config, mock_viessmann)
        now = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

        ctrl.evaluate(make_meter_data(feedin=600), now=now)

        assert ctrl.status.heating_boosted
        assert ctrl.status.state == BoostState.HEATING_BOOST
        mock_viessmann.set_heating_temperature.assert_called_once_with("normal", 23.0)

    def test_ww_boost_on_high_surplus(self, app_config, mock_viessmann, make_meter_data):
        """Überschuss > ww_boost → WW-Boost UND Heizung-Boost."""
        ctrl = Controller(app_config, mock_viessmann)
        now = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

        ctrl.evaluate(make_meter_data(feedin=2500), now=now)

        assert ctrl.status.ww_boosted
        assert ctrl.status.heating_boosted
        assert ctrl.status.state == BoostState.WW_BOOST
        mock_viessmann.activate_dhw_once.assert_called_once()

    def test_no_action_without_meter_data(self, app_config, mock_viessmann):
        """Ohne Meter-Daten wird nichts unternommen."""
        ctrl = Controller(app_config, mock_viessmann)
        now = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

        ctrl.evaluate(None, now=now)

        assert ctrl.status.state == BoostState.IDLE
        mock_viessmann.set_heating_temperature.assert_not_called()

    def test_surplus_at_exact_threshold(self, app_config, mock_viessmann, make_meter_data):
        """Überschuss genau am Schwellenwert → Boost aktiv."""
        ctrl = Controller(app_config, mock_viessmann)
        now = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

        ctrl.evaluate(make_meter_data(feedin=500), now=now)  # Exakt surplus_on

        assert ctrl.status.heating_boosted


class TestControllerDeactivation:
    """Tests für die Rücknahme-Logik (Regel 3)."""

    def test_deactivate_after_min_run_time(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Boost wird nach Mindestlaufzeit zurückgenommen wenn Überschuss sinkt."""
        ctrl = Controller(app_config, mock_viessmann)

        # Boost aktivieren
        t0 = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=600), now=t0)
        assert ctrl.status.heating_boosted

        # Nach 15 Min: Überschuss unter Schwelle → Rücknahme
        t1 = t0 + timedelta(seconds=900)
        ctrl.evaluate(make_meter_data(feedin=100), now=t1)

        assert not ctrl.status.heating_boosted
        assert ctrl.status.state == BoostState.IDLE

    def test_no_deactivate_before_min_run_time(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Boost bleibt aktiv wenn Mindestlaufzeit noch nicht erreicht."""
        ctrl = Controller(app_config, mock_viessmann)

        t0 = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=600), now=t0)
        assert ctrl.status.heating_boosted

        # Nach 10 Min (< 15 Min Mindestlaufzeit): Überschuss weg
        t1 = t0 + timedelta(seconds=600)
        ctrl.evaluate(make_meter_data(feedin=50), now=t1)

        # Boost muss noch aktiv sein (Kompressorschutz!)
        assert ctrl.status.heating_boosted

    def test_deactivate_resets_setpoint(self, app_config, mock_viessmann, make_meter_data):
        """Bei Rücknahme wird der normale Sollwert wiederhergestellt."""
        ctrl = Controller(app_config, mock_viessmann)

        t0 = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=600), now=t0)

        t1 = t0 + timedelta(seconds=900)
        ctrl.evaluate(make_meter_data(feedin=50), now=t1)

        # Zweiter Aufruf setzt Normal-Temperatur
        calls = mock_viessmann.set_heating_temperature.call_args_list
        assert len(calls) == 2
        assert calls[1] == (("normal", 20.0),)  # Normal-Soll zurückgesetzt


class TestControllerHysteresis:
    """Tests für die Hysterese (Kompressorschutz)."""

    def test_min_pause_prevents_reactivation(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Mindestpause verhindert sofortige Reaktivierung nach Deaktivierung."""
        ctrl = Controller(app_config, mock_viessmann)

        # 1. Boost aktivieren
        t0 = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=600), now=t0)
        assert ctrl.status.heating_boosted

        # 2. Boost deaktivieren (nach min_run_time)
        t1 = t0 + timedelta(seconds=900)
        ctrl.evaluate(make_meter_data(feedin=50), now=t1)
        assert not ctrl.status.heating_boosted

        # 3. Sofort wieder Überschuss → darf NICHT sofort aktivieren (Pause!)
        t2 = t1 + timedelta(seconds=300)  # Nur 5 Min Pause (< 10 Min)
        mock_viessmann.set_heating_temperature.reset_mock()
        ctrl.evaluate(make_meter_data(feedin=800), now=t2)

        assert not ctrl.status.heating_boosted  # Noch in Pausenphase

    def test_reactivation_after_pause(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Nach Ablauf der Mindestpause kann wieder aktiviert werden."""
        ctrl = Controller(app_config, mock_viessmann)

        # Aktivieren
        t0 = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=600), now=t0)

        # Deaktivieren
        t1 = t0 + timedelta(seconds=900)
        ctrl.evaluate(make_meter_data(feedin=50), now=t1)

        # Nach vollständiger Pause (10 Min) → darf aktivieren
        t2 = t1 + timedelta(seconds=600)
        mock_viessmann.set_heating_temperature.reset_mock()
        ctrl.evaluate(make_meter_data(feedin=800), now=t2)

        assert ctrl.status.heating_boosted

    def test_hysteresis_between_thresholds(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Überschuss zwischen surplus_off und surplus_on → keine Änderung."""
        ctrl = Controller(app_config, mock_viessmann)
        now = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

        # 300W ist über surplus_off (200) aber unter surplus_on (500)
        ctrl.evaluate(make_meter_data(feedin=300), now=now)

        assert not ctrl.status.heating_boosted  # Nicht aktiviert
        mock_viessmann.set_heating_temperature.assert_not_called()


class TestControllerTimeWindow:
    """Tests für das konfigurierbare Zeitfenster."""

    def test_no_boost_outside_active_hours(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Außerhalb des Zeitfensters wird kein Boost aktiviert."""
        ctrl = Controller(app_config, mock_viessmann)

        # 06:00 → außerhalb [8, 20]
        now = datetime(2024, 6, 15, 6, 0, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=3000), now=now)

        assert not ctrl.status.heating_boosted
        assert not ctrl.status.ww_boosted

    def test_no_boost_after_active_hours(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Nach dem Zeitfenster wird kein Boost aktiviert."""
        ctrl = Controller(app_config, mock_viessmann)

        # 21:00 → außerhalb [8, 20]
        now = datetime(2024, 6, 15, 21, 0, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=3000), now=now)

        assert not ctrl.status.heating_boosted

    def test_boost_at_start_of_window(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Am Anfang des Zeitfensters funktioniert der Boost."""
        ctrl = Controller(app_config, mock_viessmann)

        now = datetime(2024, 6, 15, 8, 0, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=600), now=now)

        assert ctrl.status.heating_boosted

    def test_boost_at_end_of_window(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Um 19:59 funktioniert der Boost noch (< 20:00)."""
        ctrl = Controller(app_config, mock_viessmann)

        now = datetime(2024, 6, 15, 19, 59, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=600), now=now)

        assert ctrl.status.heating_boosted

    def test_deactivate_when_leaving_window(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """Aktiver Boost wird beim Verlassen des Zeitfensters zurückgenommen."""
        ctrl = Controller(app_config, mock_viessmann)

        # Boost innerhalb des Fensters
        t0 = datetime(2024, 6, 15, 19, 30, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=600), now=t0)
        assert ctrl.status.heating_boosted

        # Außerhalb des Fensters → Deaktivierung
        t1 = datetime(2024, 6, 15, 20, 30, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=600), now=t1)
        assert not ctrl.status.heating_boosted


class TestControllerWWBoost:
    """Tests für die WW-Einmalladung."""

    def test_ww_boost_threshold(self, app_config, mock_viessmann, make_meter_data):
        """WW-Boost erst ab konfiguriertem Schwellenwert."""
        ctrl = Controller(app_config, mock_viessmann)
        now = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

        # 1500W < 2000W WW-Schwelle → kein WW-Boost
        ctrl.evaluate(make_meter_data(feedin=1500), now=now)
        assert not ctrl.status.ww_boosted
        assert ctrl.status.heating_boosted  # Aber Heizung-Boost aktiv

    def test_ww_deactivated_when_surplus_drops(
        self, app_config, mock_viessmann, make_meter_data
    ):
        """WW-Boost wird beendet wenn Überschuss unter WW-Schwelle fällt."""
        ctrl = Controller(app_config, mock_viessmann)

        # WW-Boost aktivieren
        t0 = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)
        ctrl.evaluate(make_meter_data(feedin=2500), now=t0)
        assert ctrl.status.ww_boosted

        # Überschuss fällt auf 800W (> surplus_on, < ww_boost) nach min_run_time
        t1 = t0 + timedelta(seconds=900)
        ctrl.evaluate(make_meter_data(feedin=800), now=t1)

        assert not ctrl.status.ww_boosted
        assert ctrl.status.heating_boosted  # Heizung bleibt

    def test_manual_ww_boost(self, app_config, mock_viessmann):
        """Manueller WW-Boost unabhängig vom Überschuss."""
        ctrl = Controller(app_config, mock_viessmann)

        success = ctrl.force_ww_boost()

        assert success
        assert ctrl.status.ww_boosted
        assert ctrl.status.state == BoostState.WW_BOOST
        mock_viessmann.activate_dhw_once.assert_called_once()


class TestControllerConfigUpdate:
    """Tests für Live-Konfigurationsänderungen."""

    def test_update_thresholds(self, app_config, mock_viessmann, make_meter_data):
        """Geänderte Schwellenwerte werden sofort wirksam."""
        ctrl = Controller(app_config, mock_viessmann)
        now = datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)

        # 400W < 500W Schwelle → kein Boost
        ctrl.evaluate(make_meter_data(feedin=400), now=now)
        assert not ctrl.status.heating_boosted

        # Schwelle auf 300W senken
        app_config.thresholds.surplus_on = 300
        ctrl.update_config(app_config)

        # 400W > 300W neue Schwelle → Boost!
        ctrl.evaluate(make_meter_data(feedin=400), now=now)
        assert ctrl.status.heating_boosted
