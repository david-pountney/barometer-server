# Barometer Server

Turn readings from an ESP32 and BMP390, or any device that can post JSON, into a local pressure and temperature dashboard. Compare station pressure with estimated sea-level pressure, see changes over 3, 6, 12 and 24 hours, and optionally record migraine timestamps alongside the weather history.

The server uses Flask, Waitress and SQLite. You can try it without hardware. For live readings, follow the [ESP32 and BMP390 wiring and firmware guide](firmware/README.md).

## First run

Install Git and Python 3.12 with pip and venv. On Ubuntu 24.04 you can use `sudo apt install git python3 python3-venv`. In a terminal, run

```sh
git clone https://github.com/david-pountney/barometer-server.git
cd barometer-server
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python server.py
```

On Windows, run the same Git commands in PowerShell, then use

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe server.py
```

Open [the dashboard](http://127.0.0.1:5001/). The first launch creates an empty `barometer.db` beside the server. Leave the terminal running. Press Ctrl+C to stop it.

### Send a reading without a sensor

From a second terminal on the same machine, send one sample. It becomes a real row in your history, so skip this step if you want sensor data only.

```sh
curl -X POST http://127.0.0.1:5001/reading -H 'Content-Type: application/json' -d '{"pressure":1012.4,"temperature":21.0}'
```

PowerShell equivalent

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:5001/reading -ContentType application/json -Body '{"pressure":1012.4,"temperature":21.0}'
```

Expect `{"status":"saved"}`. Refresh the dashboard and check [the last hour of readings](http://127.0.0.1:5001/readings?hours=1). Send a second, slightly different reading to draw a line. Trend cards need an older reading at or before each comparison time.

## Connect a sensor

**Keep the service private.** There is no login or HTTPS. Anyone who can reach it can view history, including migraine events, and submit data. Avoid public port forwarding. Restrict network access to trusted devices.

1. Find the server's LAN address and give it a stable DHCP reservation. Stop the local server.
2. Set `BAROMETER_HOST` to that address and restart. For example, in an activated Linux shell run `BAROMETER_HOST=10.0.0.20 SENSOR_ALTITUDE_METRES=125 python server.py`. Substitute your own address and sensor elevation above sea level. In PowerShell set `$env:BAROMETER_HOST = "10.0.0.20"` before starting Python.
3. Use that address in the dashboard URL and the sensor's POST URL. Repeat the sample request from a trusted device. If needed, allow TCP 5001 from that device in the host firewall.
4. Send raw station pressure in **hPa** (divide Pa by 100) and temperature in **°C** every minute. Send both in one JSON object as above. The server timestamps arrivals in UTC and treats all senders as one time series.

| Request | Result |
| --- | --- |
| GET / | Dashboard and event history |
| POST /reading | Stores pressure and temperature. Missing fields or out-of-range values return 400. Use application/json. |
| GET /readings?hours=24 | Oldest first, including timestamp, pressure, temperature and sea_level_pressure. Default 24 hours, range 1–87600. |
| POST /migraine | Records the current time and redirects to the dashboard. No body needed. |

## Settings and alerts

Set environment variables before starting Python. Restart after making changes.

| Variable | Default | Purpose |
| --- | --- | --- |
| BAROMETER_HOST | 127.0.0.1 | Interface to listen on |
| BAROMETER_PORT | 5001 | HTTP port |
| SENSOR_ALTITUDE_METRES | 0 | Sensor elevation in metres, including its height above ground. At zero, sea-level and station pressure match. |
| NTFY_TOPIC | empty | Enables notifications through ntfy.sh when set |

For alerts, generate a random topic with `python -c "import secrets; print(secrets.token_hex(24))"`. Subscribe to that topic in the ntfy app. Keep it private as anyone with the topic can read or post messages. Set `NTFY_TOPIC` to the same value for both processes. Alert messages send pressure changes or reading status and timing to ntfy.sh.

- The server alerts on a rise or fall of at least 3 hPa compared with the latest sample at or before three hours ago. Successful alerts start a three-hour cooldown. Long gaps can extend the comparison interval.
- The optional Linux monitor reads SQLite independently. It sends one alert for an empty database or after 15 minutes without data, then one on recovery. It cannot report a powered-off host. Run it only after the server has created the database and the sensor is sending data.

## Run at login or boot on Linux

The supplied systemd user units expect the clone at `~/barometer-server` with the virtual environment above. Stop the manual server first. Run these commands from the clone as the account that owns it.

```sh
mkdir -p ~/.config/systemd/user
touch ~/.config/barometer.env
chmod 600 ~/.config/barometer.env
cp barometer.service barometer-monitor.service barometer-monitor.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now barometer.service
systemctl --user status barometer.service
```

For LAN access or alerts, edit `~/.config/barometer.env` with one `NAME=value` per line, without `export`. Only the systemd units load this file. Run `systemctl --user restart barometer.service` after edits. To run before login, enable lingering with `sudo loginctl enable-linger "$USER"`.

After configuring NTFY_TOPIC, send a test from the clone using the service settings, then enable the minute timer once the notification arrives.

```sh
systemd-run --user --wait --pipe -p "EnvironmentFile=$HOME/.config/barometer.env" "$PWD/.venv/bin/python" "$PWD/barometer_monitor.py" --test
systemctl --user enable --now barometer-monitor.timer
systemctl --user list-timers barometer-monitor.timer
```

Check logs with `journalctl --user -u barometer.service -u barometer-monitor.service -n 50`. To stop automatic runs use `systemctl --user disable --now barometer-monitor.timer barometer.service`.

## Maintenance and troubleshooting

- **Blank graph** — Check /readings first. The browser needs access to cdn.jsdelivr.net for Chart.js. The API and storage work without the chart.
- **Connection refused** — Check the listening address and port printed at startup. A loopback address only works on the host. If the port is occupied, set BAROMETER_PORT and update the sensor URL too.
- **Database error** — The account running Python needs write access to the project directory. For backups, stop the server and timer, copy barometer.db to private storage, then restart. Restore with both stopped. Keep databases, monitor state and settings out of Git and issue reports.
- **Verify a change** — Run `python -m unittest -v` in the activated environment. Tests use temporary databases and simulated notifications.
