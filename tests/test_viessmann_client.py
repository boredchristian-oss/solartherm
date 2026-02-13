"""Tests für den Viessmann-Client (ohne echte API-Verbindung)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from solartherm.config import ViessmannConfig
from solartherm.models import HeatPumpMode
from solartherm.viessmann_client import ViessmannClient


class TestViessmannClientInit:
    """Tests für Client-Initialisierung."""

    def test_initial_state(self):
        config = ViessmannConfig(client_id="test", email="a@b.com", password="pw")
        client = ViessmannClient(config)
        assert not client.connected

    def test_missing_credentials(self):
        config = ViessmannConfig()
        client = ViessmannClient(config)
        client.connect()
        assert not client.connected


class TestViessmannClientReadStatus:
    """Tests für Status-Auslesen mit Mock-Gerät."""

    def test_read_status_disconnected(self):
        """Gibt Standardwerte zurück wenn nicht verbunden."""
        config = ViessmannConfig()
        client = ViessmannClient(config)
        data = client.read_status()
        assert data.supply_temperature is None
        assert data.outside_temperature is None
        assert not data.compressor_active

    def test_read_status_with_mock_device(self):
        """Liest korrekt aus einem Mock-WP-Gerät."""
        config = ViessmannConfig(client_id="test", email="a@b.com", password="pw")
        client = ViessmannClient(config)

        # Mock-Device aufsetzen
        mock_hp = MagicMock()
        mock_hp.getSupplyTemperature.return_value = 35.2
        mock_hp.getReturnTemperature.return_value = 28.1
        mock_hp.getOutsideTemperature.return_value = 12.5
        mock_hp.getDomesticHotWaterStorageTemperature.return_value = 52.3
        mock_hp.getActiveMode.return_value = "normal"
        mock_hp.getCompressorActive.return_value = True
        mock_hp.getDesiredTemperatureForProgram.return_value = 21.0
        mock_hp.getDomesticHotWaterDesiredTemperature.return_value = 50.0

        mock_device = MagicMock()
        mock_device.asHeatPump.return_value = mock_hp
        client._device = mock_device
        client._connected = True

        data = client.read_status()

        assert data.supply_temperature == 35.2
        assert data.return_temperature == 28.1
        assert data.outside_temperature == 12.5
        assert data.dhw_temperature == 52.3
        assert data.mode == HeatPumpMode.NORMAL
        assert data.compressor_active is True
        assert data.heating_setpoint == 21.0
        assert data.dhw_setpoint == 50.0


class TestViessmannClientCommands:
    """Tests für Steuerungsbefehle."""

    def _make_connected_client(self) -> tuple[ViessmannClient, MagicMock]:
        config = ViessmannConfig(client_id="test", email="a@b.com", password="pw")
        client = ViessmannClient(config)
        mock_hp = MagicMock()
        mock_device = MagicMock()
        mock_device.asHeatPump.return_value = mock_hp
        client._device = mock_device
        client._connected = True
        return client, mock_hp

    def test_set_heating_temperature(self):
        client, mock_hp = self._make_connected_client()
        result = client.set_heating_temperature("normal", 23.0)
        assert result is True
        mock_hp.setDesiredTemperatureForProgram.assert_called_once_with("normal", 23.0)

    def test_activate_dhw_once(self):
        client, mock_hp = self._make_connected_client()
        result = client.activate_dhw_once()
        assert result is True
        mock_hp.activateOneTimeDhwCharge.assert_called_once()

    def test_deactivate_dhw_once(self):
        client, mock_hp = self._make_connected_client()
        result = client.deactivate_dhw_once()
        assert result is True
        mock_hp.deactivateOneTimeDhwCharge.assert_called_once()

    def test_set_mode(self):
        client, mock_hp = self._make_connected_client()
        result = client.set_mode("comfort")
        assert result is True
        mock_hp.setMode.assert_called_once_with("comfort")

    def test_dhw_fallback_on_attribute_error(self):
        """Fallback auf Temperatur-Erhöhung wenn OneTimeDhwCharge nicht verfügbar."""
        client, mock_hp = self._make_connected_client()
        mock_hp.activateOneTimeDhwCharge.side_effect = AttributeError
        result = client.activate_dhw_once()
        assert result is True
        mock_hp.setDomesticHotWaterTemperature.assert_called_once_with(58)

    def test_command_without_device(self):
        config = ViessmannConfig()
        client = ViessmannClient(config)
        assert client.set_heating_temperature("normal", 23.0) is False
        assert client.activate_dhw_once() is False
        assert client.set_mode("comfort") is False
