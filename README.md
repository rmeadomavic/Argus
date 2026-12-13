# Argus

Argus shows which wireless devices are nearby, how active they are, and which
channels they share. A Raspberry Pi collects the readings. The dashboard runs
in a browser on your phone or computer.

<img src="docs/screenshots/live.png" alt="Argus live view with a searchable device list, packet counts and recent activity">

**Live view** · This example shows 48 devices. The list on the left shows
individual readings. The bars on the right compare packet counts.

<img src="docs/screenshots/spectrum.png" alt="Channel chart with peaks on channels 1, 6 and 11 and a breakdown of devices by band and type">

**Spectrum** · Channels 1, 6 and 11 each have six devices in this sample.
The two charts below split the same 48 devices by frequency band and type.

<details>
<summary>See both views on a phone</summary>

<img width="285" src="docs/screenshots/live-phone.png" alt="Phone view of the survey totals and device list"> <img width="285" src="docs/screenshots/spectrum-phone.png" alt="Phone view of the channel chart">

</details>

All examples use fictional device names and simulated readings. Open
**Survey controls** to see the profile and capture settings.

[Settings](#settings-preview) · [Try a settings change](#try-a-settings-change) · [Offline checks](#offline-checks) · [Hardware](#hardware)

## Architecture

```mermaid
graph TD
    Operator["Operator Browser<br/>phone / laptop"]
    Overview["Overview Console<br/>multi-device"]
    Dashboard["Argus Dashboard<br/>FastAPI :8080"]
    Kismet["Kismet<br/>Wireless Monitor :2501"]
    WiFi["WiFi<br/>wlan0"]
    BT["Bluetooth<br/>hci0"]
    SDR["SDR<br/>RTL2832U"]
    LTE["LTE Modem<br/>SixFab LE910Cx"]
    GPS["GPS<br/>NMEA via modem"]
    Battery["PiSugar<br/>5000mAh"]

    Operator -- ":8080" --> Dashboard
    Overview -- ":8080/overview" --> Dashboard
    Dashboard -- ":2501" --> Kismet
    Kismet --> WiFi
    Kismet --> BT
    Kismet --> SDR
    Dashboard --> LTE
    Dashboard --> GPS
    Dashboard --> Battery

    style Operator fill:#3a4a3b,color:#b8ccb0,stroke:#5a7751
    style Overview fill:#3a4a3b,color:#b8ccb0,stroke:#5a7751
    style Dashboard fill:#2d3a2e,color:#c8d8c0,stroke:#4a6741
    style Kismet fill:#2d3a2e,color:#c8d8c0,stroke:#4a6741
    style WiFi fill:#404040,color:#c0c0c0,stroke:#606060
    style BT fill:#404040,color:#c0c0c0,stroke:#606060
    style SDR fill:#404040,color:#c0c0c0,stroke:#606060
    style LTE fill:#404040,color:#c0c0c0,stroke:#606060
    style GPS fill:#404040,color:#c0c0c0,stroke:#606060
    style Battery fill:#404040,color:#c0c0c0,stroke:#606060
```

## Quick Start

```bash
# 1. Flash Kali Linux ARM64 onto SD card (use RPi Imager)
# 2. Clone the repo
git clone https://github.com/rmeadomavic/argus.git
cd argus

# 3. Run the one-click installer
sudo bash scripts/argus-setup.sh

# 4. Open the dashboard
# http://<pi-ip>:8080
```

## Hardware

| Component | Model | Purpose |
|-----------|-------|---------|
| SBC | Raspberry Pi 4 8GB | Main compute |
| OS | Kali Linux ARM64 | Base operating system |
| LTE | SixFab LE910Cx hat | Cellular connectivity |
| Battery | PiSugar 5000mAh | Portable power |
| SDR | Nooelec SMART (RTL2832U) | RF reception |
| Storage | 128GB+ SD card | OS + capture data |

## Settings preview

![Device settings showing a pending edit and the save and reload buttons](docs/screenshots/settings.png)

<details>
<summary>Phone settings and sign-in screens</summary>

[<img src="docs/screenshots/settings-phone.png" width="260" alt="Settings on a phone">](docs/screenshots/settings-phone.png) [<img src="docs/screenshots/argus-login-phone.png" width="260" alt="Sign-in on a phone">](docs/screenshots/argus-login-phone.png)

[Full-size desktop sign-in](docs/screenshots/argus-login.png)

</details>

The screenshots use sample settings and simulated API responses. **Save changes**
sends edited fields. **Reload** discards edits after confirmation. **Check saved
settings** validates the file on disk without saving the form. Imports are
validated before replacement. Exports mask passwords, so keep an independent
private backup if you need to recover those values.

### Try a settings change

In **Settings → General**, change **Callsign** to `Workshop`. The status
changes to **Unsaved changes**. **Save changes** sends only the edited field.
For example, the JSON body for `POST /api/config/full` is

```json
{"general": {"callsign": "Workshop"}}
```

Use **Reload** to read back the saved value. To undo the last save, open
**Restore backup or reset defaults** and choose **Restore previous backup**.
A successful restore replaces the whole file, including settings in other tabs.

If a value would change when the INI file is read back, or if an edited setting
violates the schema (such as a blank hostname or an out-of-range port), the
dashboard rejects the edit before touching the active file or backup and keeps
the draft open. Check for surrounding whitespace, inline comments, line breaks
or percent signs. For example, `Studio#2` works and `Studio #2` would lose the
text after the space.

The config writer uses a persistent sibling lock and same-directory temporary
files on Linux, rejecting symlinks on both the lock and active path before
reading or writing. The service needs write access to the configuration
directory. Use a regular config file and keep the lock file in place.

At startup the dashboard cleans up stale temporary files before reading its
password. If the active file is missing, malformed, or lacks dashboard login
settings, it tries `.bak` and then `.factory`. Automatic recovery requires a
nonempty password in the replacement. If neither file qualifies, startup stops.
Restore a valid `argus.ini` manually to resume. An explicitly blank password
in a valid active file still permits open access.

A failed save or factory reset rolls back the backup if the active file could
not be replaced. A directory sync failure after replacement can leave the new
file visible with its matching backup. If the dashboard cannot
confirm a save, import, or recovery action, copy pending edits and reload before
retrying. Use **Restore backup or reset defaults** to roll back to `.bak` or
factory defaults.

For Windows development, install the dependencies from `requirements-test.txt`
(or `requirements.lock`, which includes `pywin32` for Windows) and run
`python -m pytest -q`. Tests isolate `ARGUS_LOG_DIR` into temporary directories
automatically so `/opt/argus/logs` is never touched during test runs. The writer
uses a Windows byte-range lock, copies the active file's access rules and
restricts backups to the owner. Windows flushes file contents before
replacement. Directory sync after replacement is available on Linux only.

## Dashboard

### Operations
- **Live View** — Search devices and compare readings, packet counts and recent activity.
- **Hunt Mode** — Track target by SSID or MAC address with WARMER/COLDER feedback (WiFi + Bluetooth)
- **Spectrum** — Channel utilization chart, band donut, device type donut, signal heatmap
- **Most packets** — Compare the eight devices with the highest packet counts.
- **Map** — Leaflet map with logarithmic bubble markers, rich popups, GPS breadcrumb trail
- **Export** — CSV for analysis, with live device/GPS status bar
- **RF Mission Profiles** — Switch between WiFi Survey, Bluetooth Recon, TPMS, ADS-B, Full Spectrum

### Settings
- **Config Editor** — Edit all settings from the browser (APN, Kismet sources, GPS, WiFi)
- **APN Management** — Carrier dropdown with common APNs (T-Mobile, AT&T, Verizon, FirstNet)
- **Password** — Set a dashboard login password for public network access
- **Import/Export** — Share configurations between devices
- **WiFi Capture Toggle** — Switch wlan0 between connectivity and monitor mode from the UI

### Preflight
- **Visual Checklist** — Hardware, services, network, and config checks with pass/warn/fail/N/A indicators
- **Auto-refresh** — Continuous monitoring of system health
- **18 checks** — Disk space, NTP sync, GPS fix, Kismet credentials, adapter conflicts, and more

### Overview Console
- **Multi-Device View** — Monitor all Pi payloads from a single browser tab
- **Real-time Status** — Kismet, GPS, LTE, battery, device count per Pi
- **Access:** `http://<any-pi-ip>:8080/overview`

### Password Protection

Set `password` in `[dashboard]` of `argus.ini` to require login. Leave blank for open access.
When set, the dashboard requires a session. Sign-in, sign-out, static assets and `/api/status` remain accessible without a session.
Sessions expire after `session_timeout_min` minutes (default: 480 = 8 hours).

### Security
- **Token Auth** — Optional bearer token for control endpoints; dashboard bypasses via same-origin
- **TLS Support** — HTTPS available for production deployments
- **Event logging** — A truncated SHA-256 chain checks record consistency. It cannot establish authorship or detect a complete rewrite.

### ATAK Integration
- **CoT Export** — `/api/cot` generates MIL-STD-2525 Cursor-on-Target XML for all GPS-located devices
- **Per-Device CoT** — `/api/cot/{mac}` for targeting specific devices
- **Waypoint Export** — `/api/waypoints` generates Mission Planner compatible waypoint files

## RF Mission Profiles

| Profile | Sources | Use Case |
|---------|---------|----------|
| WiFi Survey | WiFi + Bluetooth | Scan all access points and clients |
| Bluetooth Recon | Bluetooth only | BLE and Classic device discovery |
| TPMS Monitoring | Bluetooth + RTL-433 @ 433MHz | Vehicle tire pressure sensors |
| ADS-B Aircraft | Bluetooth + ADS-B @ 1090MHz | Aircraft transponder tracking |
| Full Spectrum | All sources | Complete RF survey |

## Reference Missions

| # | Mission | Objective | Expected Outcome |
|---|---------|-----------|------------------|
| 1 | RF Survey | Fly the payload over an area, map all WiFi/BT devices | CSV export contains the survey records |
| 2 | WiFi Hunt | Locate a hidden access point using Hunt Mode | Signal strength reaches > -50 dBm; operator identifies the AP's physical location |
| 3 | RF Recording | Capture raw RF signals with GQRX and RTL-SDR | Saved `.raw` recording file viewable in GQRX waterfall display |
| 4 | TPMS Monitoring | Detect vehicle tire pressure sensors at 433 MHz | TPMS device entries appear in the Live View device list |
| 5 | Cellular Recon | Use gr-gsm and IMSI-catcher | Cell tower list and subscriber data captured |

## Configuration

All settings live in `config/argus.ini`. Edit via the dashboard Settings tab
or directly on the Pi:

```bash
nano /opt/argus/config/argus.ini
```

Key settings:

| Key | Section | Purpose |
|-----|---------|---------|
| `apn` | `[lte]` | Carrier APN — blank for interactive prompt |
| `source_wifi` | `[kismet]` | WiFi adapter for monitor mode |
| `hostname` | `[general]` | mDNS hostname (e.g., `argus-pi.local`) |
| `password` | `[dashboard]` | Dashboard login password (empty = no login) |

See [docs/configuration.md](docs/configuration.md) for the full reference.

## Remote Access

```bash
# Set up Tailscale VPN
sudo bash scripts/setup-tailscale.sh

# SSH from anywhere
ssh <user>@<tailscale-ip>

# Dashboard from anywhere
http://<tailscale-ip>:8080
```

## Headless Field-Boot

Power on and the dashboard is ready — no monitor, no keyboard.

```bash
# With WiFi
sudo bash scripts/argus-headless.sh --ssid "MyWiFi" --password "s3cret"

# LTE only
sudo bash scripts/argus-headless.sh --ethernet-only

# Custom hostname
sudo bash scripts/argus-headless.sh --hostname argus-pi-03
```

## Service Management

| Service | Purpose | Depends On |
|---------|---------|------------|
| `argus-boot` | GPS init, Avahi startup | ModemManager |
| `kismet` | Wireless monitoring | argus-boot |
| `argus-dashboard` | Web UI on :8080 | kismet |

```mermaid
graph LR
    MM["ModemManager"]
    Boot["argus-boot<br/>GPS + Avahi"]
    K["kismet<br/>RF monitoring"]
    Dash["argus-dashboard<br/>Web UI :8080"]

    MM --> Boot --> K --> Dash

    style MM fill:#404040,color:#c0c0c0,stroke:#606060
    style Boot fill:#2d3a2e,color:#c8d8c0,stroke:#4a6741
    style K fill:#2d3a2e,color:#c8d8c0,stroke:#4a6741
    style Dash fill:#2d3a2e,color:#c8d8c0,stroke:#4a6741
```

```bash
# Check all services
systemctl status kismet argus-dashboard argus-boot

# View logs
journalctl -u argus-dashboard -f
journalctl -u kismet -f

# Restart services
sudo systemctl restart argus-dashboard
```

## API Endpoints

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/api/status` | GET | System health (Kismet, modem, GPS, battery, Tailscale, device count) |
| `/api/devices` | GET | All WiFi/BT devices from Kismet |
| `/api/target/{query}` | GET | Hunt Mode: live RSSI for target SSID or MAC |
| `/api/gps` | GET | Current GPS position |
| `/api/activity` | GET | Recent device discoveries, new/min rate |
| `/api/profiles` | GET | List RF mission profiles |
| `/api/profiles/switch` | POST | Switch active profile |
| `/api/config/full` | GET/POST | Read masked settings or save edited fields |
| `/api/config/schema` | GET | List field types and required fields |
| `/api/config/validate` | GET | Check saved settings without writing |
| `/api/config/export` | GET | Download masked JSON |
| `/api/config/import` | POST | Validate and import a JSON file |
| `/api/config/restore-backup` | POST | Restore the previous file |
| `/api/config/factory-reset` | POST | Restore factory defaults |
| `/api/export/csv` | GET | Export as CSV |
| `/api/cot` | GET | CoT XML for all GPS-located devices (ATAK) |
| `/api/cot/{mac}` | GET | CoT XML for a single device |
| `/api/waypoints` | GET | Mission Planner waypoint file |
| `/api/wifi-capture/toggle` | POST | Toggle WiFi between connectivity and capture |
| `/api/preflight` | GET | Run hardware/service checks |

Full OpenAPI schema available at `/docs` when running.

The [committed schema](docs/api/openapi.json) predates this branch and includes
routes absent here. Use the running app’s `/openapi.json` for its current routes.

## Troubleshooting

| Issue | Fix |
|-------|-----|
| No devices in Live View | Check Kismet: `systemctl status kismet` |
| LTE not connecting | Verify APN in Settings tab. Modem index auto-detected. |
| No GPS fix | Move to open sky area, check preflight GPS Fix status |
| Dashboard not loading | Check: `systemctl status argus-dashboard` |
| Dashboard requires login | Password is set in `[dashboard] password`. Clear it to disable. |
| SDR not detected | Replug the Nooelec dongle, check `lsusb` |
| Bluetooth missing | Run `sudo hciconfig hci0 up`, check `hciconfig` |
| WiFi capture 0 packets | Onboard brcmfmac is unreliable; use external USB adapter (Alpha cards) |
| Session expired | Re-enter password at `/login`. Timeout is `session_timeout_min` in config. |

## Offline checks

From the repository root, validate the bundled [factory settings](config/argus.ini.factory)
without opening the dashboard or writing to the device.

```bash
python -c "from argus.config_schema import validate; r = validate('config/argus.ini.factory'); print(r.ok, len(r.errors), len(r.warnings))"
```

Expected output is `True 0 0`. To exercise saving, authentication and recovery
with temporary files, install the test dependencies in a virtual environment.

```bash
python -m pip install -r requirements-test.txt
python -m pytest -q tests/test_config_durability.py tests/test_settings_http.py
```

These tests simulate storage errors. They do not exercise a physical power loss.

## Device validation

```bash
# Full preflight check
bash scripts/argus-preflight.sh

# JSON output (used by dashboard)
bash scripts/argus-preflight.sh --json
```

