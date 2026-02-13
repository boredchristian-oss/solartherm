# Solartherm

PV-gesteuerte Wärmepumpenregelung für **Viessmann Vitocal 222-S** mit **SMA Energy Meter**.

Nutzt den PV-Überschuss intelligent zum Heizen und zur Warmwasserbereitung – der integrierte Speicher der Vitocal 222-S dient dabei als thermischer Energiepuffer.

## Hardware-Setup

| Komponente | Modell | Anbindung |
|---|---|---|
| Wärmepumpe | Viessmann Vitocal 222-S | Vitoconnect OPTO2 → ViCare Cloud API |
| PV-Monitoring | SMA Energy Meter | Speedwire Multicast (UDP 239.12.255.254:9522) |

## Funktionsweise

1. **SMA Energy Meter** sendet per Multicast aktuelle Netzleistung (Bezug/Einspeisung)
2. **Controller** prüft alle 30s ob genug PV-Überschuss vorhanden ist
3. Bei Überschuss > 500W → Heizkreis-Solltemperatur wird angehoben
4. Bei Überschuss > 2000W → WW-Einmalladung (Boost) wird aktiviert
5. Bei Unterschreitung → Sollwerte werden zurückgesetzt
6. **Hysterese** schützt den Kompressor: 15 Min Mindestlaufzeit, 10 Min Mindestpause

## Installation

### 1. Viessmann Developer Portal

1. Account erstellen: https://developer.viessmann.com/
2. Neue Anwendung (Client) anlegen
3. Redirect-URI: `vicare://oauth-callback/everest`
4. Client-ID notieren

### 2. Projekt einrichten

```bash
cd solartherm
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 3. Konfiguration

Credentials in `.env` anlegen (siehe `.env.example`):

```bash
cp .env.example .env
# .env bearbeiten: VIESSMANN_CLIENT_ID, VIESSMANN_EMAIL, VIESSMANN_PASSWORD
```

Schwellenwerte in `config.yaml` anpassen.

### 4. Starten

```bash
# Direkt
uvicorn solartherm.main:app --host 0.0.0.0 --port 8000

# Oder mit Docker
docker compose up -d
```

### 5. Dashboard

Dashboard im Browser öffnen: `http://<IP>:8000`

## API-Endpunkte

| Methode | Pfad | Beschreibung |
|---|---|---|
| GET | `/api/status` | Aktueller Systemzustand |
| GET | `/api/config` | Aktuelle Konfiguration |
| POST | `/api/config` | Schwellenwerte ändern |
| POST | `/api/boost` | Manuellen WW-Boost auslösen |
| WS | `/ws` | Live-Daten (alle 2s) |

## Konfiguration (config.yaml)

```yaml
thresholds:
  surplus_on: 500      # W – Heizung-Boost ab dieser Einspeisung
  surplus_off: 200     # W – Rücknahme unter dieser Einspeisung
  ww_boost: 2000       # W – WW-Einmalladung ab dieser Einspeisung

temperatures:
  heating_normal: 20   # °C Raumsoll normal
  heating_boost: 23    # °C Raumsoll bei PV-Überschuss

timing:
  min_run_time: 900    # 15 Min Mindestlaufzeit (Kompressorschutz)
  min_pause_time: 600  # 10 Min Mindestpause
  active_hours: [8, 20]
```

## Tests

```bash
pytest -v
```

## Deployment (Raspberry Pi)

```bash
# docker-compose.yml nutzt network_mode: host für Multicast-Empfang
docker compose up -d
docker compose logs -f solartherm
```

## Projektstruktur

```
solartherm/
├── config.yaml              # Konfiguration
├── pyproject.toml
├── docker-compose.yml
├── solartherm/
│   ├── main.py              # FastAPI Backend + WebSocket
│   ├── sma_client.py        # SMA Speedwire Multicast Listener
│   ├── viessmann_client.py  # PyViCare Wrapper
│   ├── controller.py        # Steuerlogik mit Hysterese
│   ├── config.py            # Konfigurationslader
│   └── models.py            # Pydantic-Datenmodelle
└── tests/
    ├── test_sma_client.py   # Speedwire-Protokoll Tests
    ├── test_controller.py   # Steuerlogik Tests
    └── test_viessmann_client.py
```

## Lizenz

MIT
