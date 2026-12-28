import math
import os
from pathlib import Path
from waitress import serve
from flask import Flask, request, jsonify, render_template_string, redirect
from contextlib import closing
import sqlite3
from datetime import datetime, timezone, timedelta
from urllib import request as urlrequest

app = Flask(__name__)

DATABASE = Path(__file__).resolve().with_name("barometer.db")
SENSOR_ALTITUDE_METRES = float(os.getenv("SENSOR_ALTITUDE_METRES", "0"))
if not -500 <= SENSOR_ALTITUDE_METRES <= 9000:
    raise ValueError("Sensor altitude must be between -500 and 9000 metres")
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "").strip()

# Send an alert when pressure changes by this amount within the window.
PRESSURE_ALERT_THRESHOLD = 3.0
PRESSURE_ALERT_WINDOW_HOURS = 3

# Prevent repeated alerts during the same pressure event.
PRESSURE_ALERT_COOLDOWN_HOURS = 3


# =========================================================
# PRESSURE CALCULATIONS
# =========================================================

def sea_level_pressure(station_pressure, temperature):
    """
    Convert station pressure to approximate mean-sea-level pressure.
    """

    temp_kelvin = temperature + 273.15

    return station_pressure * (
        1 - (
            0.0065 * SENSOR_ALTITUDE_METRES
            / (temp_kelvin + 0.0065 * SENSOR_ALTITUDE_METRES)
        )
    ) ** -5.257


# =========================================================
# DATABASE
# =========================================================

def create_database():

    with closing(sqlite3.connect(DATABASE)) as conn, conn:

        # Existing pressure readings table.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                pressure REAL NOT NULL,
                temperature REAL NOT NULL
            )
        """)

        # New migraine table.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS migraines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL
            )
        """)

        # Keeps notification cooldown information across server restarts.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS pressure_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                pressure_change REAL NOT NULL,
                current_pressure REAL NOT NULL
            )
        """)


# =========================================================
# HELPER: GET READING CLOSEST TO A TIME
# =========================================================

def get_pressure_before(conn, target_time):

    row = conn.execute("""
        SELECT *
        FROM readings
        WHERE timestamp <= ?
        ORDER BY timestamp DESC
        LIMIT 1
    """, (target_time.isoformat(),)).fetchone()

    return row


# =========================================================
# HELPER: CALCULATE PRESSURE CHANGE
# =========================================================

def pressure_change(conn, latest, hours):

    if not latest:
        return None

    target = (
        datetime.fromisoformat(latest["timestamp"])
        - timedelta(hours=hours)
    )

    old = get_pressure_before(conn, target)

    if not old:
        return None

    return latest["pressure"] - old["pressure"]


# =========================================================
# HELPER: DISPLAY CHANGE
# =========================================================

def describe_change(change):

    if change is None:
        return {
            "value": None,
            "text": "Collecting data",
            "level": "unknown"
        }

    absolute_change = abs(change)

    if change > 0:
        arrow = "↑"
    elif change < 0:
        arrow = "↓"
    else:
        arrow = "→"

    if absolute_change >= 5:
        level = "large"
        description = "Large pressure change"

    elif absolute_change >= 2:
        level = "noticeable"
        description = "Noticeable change"

    else:
        level = "small"
        description = "Small change"

    return {
        "value": change,
        "text": f"{arrow} {change:+.2f} hPa",
        "description": description,
        "level": level
    }


# =========================================================
# PRESSURE NOTIFICATIONS
# =========================================================

def notifications_are_configured():

    return (
        NTFY_TOPIC
        and NTFY_TOPIC != "replace-with-your-private-topic"
    )


def send_pressure_notification(change, current_pressure):

    if not notifications_are_configured():
        print(
            "Pressure alert detected, but NTFY_TOPIC "
            "has not been configured."
        )
        return False

    direction = "risen" if change > 0 else "fallen"

    message = (
        f"Air pressure has {direction} by "
        f"{abs(change):.2f} hPa over the last "
        f"{PRESSURE_ALERT_WINDOW_HOURS} hours.\n"
        f"Current station pressure: "
        f"{current_pressure:.2f} hPa."
    )

    notification_request = urlrequest.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        method="POST",
        headers={
            "Title": "Rapid pressure change",
            "Priority": "high",
            "Tags": "warning,cloud"
        }
    )

    try:
        with urlrequest.urlopen(
            notification_request,
            timeout=10
        ) as response:
            response.read()

        print(
            f"Pressure notification sent: "
            f"{change:+.2f} hPa"
        )

        return True

    except Exception as error:
        print(
            f"Could not send pressure notification: "
            f"{error}"
        )

        return False


def check_pressure_notification(conn, latest):

    if not latest:
        return

    latest_time = datetime.fromisoformat(
        latest["timestamp"]
    )

    target_time = (
        latest_time
        - timedelta(
            hours=PRESSURE_ALERT_WINDOW_HOURS
        )
    )

    old = get_pressure_before(
        conn,
        target_time
    )

    if not old:
        return

    pressure_change_value = (
        latest["pressure"]
        - old["pressure"]
    )

    if (
        abs(pressure_change_value)
        < PRESSURE_ALERT_THRESHOLD
    ):
        return

    previous_alert = conn.execute("""
        SELECT timestamp
        FROM pressure_alerts
        ORDER BY id DESC
        LIMIT 1
    """).fetchone()

    if previous_alert:

        previous_alert_time = datetime.fromisoformat(
            previous_alert["timestamp"]
        )

        cooldown = timedelta(
            hours=PRESSURE_ALERT_COOLDOWN_HOURS
        )

        if latest_time - previous_alert_time < cooldown:
            return

    notification_sent = send_pressure_notification(
        pressure_change_value,
        latest["pressure"]
    )

    if notification_sent:

        conn.execute("""
            INSERT INTO pressure_alerts (
                timestamp,
                pressure_change,
                current_pressure
            )
            VALUES (?, ?, ?)
        """, (
            latest_time.isoformat(),
            pressure_change_value,
            latest["pressure"]
        ))


# =========================================================
# ESP32 API
# =========================================================

@app.route("/reading", methods=["POST"])
def add_reading():

    data = request.get_json()

    if not isinstance(data, dict) or not data:
        return jsonify({"error": "No JSON supplied"}), 400

    pressure = data.get("pressure")
    temperature = data.get("temperature")

    if pressure is None or temperature is None:
        return jsonify({
            "error": "Missing pressure or temperature"
        }), 400

    try:
        pressure = float(pressure)
        temperature = float(temperature)

    except (TypeError, ValueError, OverflowError):
        return jsonify({
            "error": "Pressure and temperature must be numbers"
        }), 400

    if not (math.isfinite(pressure) and 0 < pressure <= 2000 and -100 <= temperature <= 150):
        return jsonify(error="Reading outside supported range"), 400

    timestamp = datetime.now(timezone.utc).isoformat()

    with closing(sqlite3.connect(DATABASE)) as conn, conn:

        conn.row_factory = sqlite3.Row

        cursor = conn.execute("""
            INSERT INTO readings
            (timestamp, pressure, temperature)
            VALUES (?, ?, ?)
        """, (
            timestamp,
            pressure,
            temperature
        ))

        latest = conn.execute("""
            SELECT *
            FROM readings
            WHERE id = ?
        """, (
            cursor.lastrowid,
        )).fetchone()

        check_pressure_notification(
            conn,
            latest
        )

    return jsonify({"status": "saved"})


# =========================================================
# READINGS API FOR GRAPH
# =========================================================

@app.route("/readings")
def get_readings():

    hours = request.args.get(
        "hours",
        24,
        type=int
    )

    if not 1 <= hours <= 87600:
        return jsonify(error="Use 1 to 87600 hours"), 400

    cutoff = (
        datetime.now(timezone.utc)
        - timedelta(hours=hours)
    ).isoformat()

    with closing(sqlite3.connect(DATABASE)) as conn, conn:

        conn.row_factory = sqlite3.Row

        rows = conn.execute("""
            SELECT *
            FROM readings
            WHERE timestamp >= ?
            ORDER BY timestamp ASC
        """, (cutoff,)).fetchall()

    results = []

    for row in rows:

        reading = dict(row)

        reading["sea_level_pressure"] = sea_level_pressure(
            reading["pressure"],
            reading["temperature"]
        )

        results.append(reading)

    return jsonify(results)


# =========================================================
# RECORD A MIGRAINE
# =========================================================

@app.route("/migraine", methods=["POST"])
def record_migraine():

    timestamp = datetime.now(timezone.utc).isoformat()

    with closing(sqlite3.connect(DATABASE)) as conn, conn:

        conn.execute("""
            INSERT INTO migraines (timestamp)
            VALUES (?)
        """, (timestamp,))

    return redirect("/")


# =========================================================
# DASHBOARD
# =========================================================

@app.route("/")
def dashboard():

    with closing(sqlite3.connect(DATABASE)) as conn, conn:

        conn.row_factory = sqlite3.Row

        latest = conn.execute("""
            SELECT *
            FROM readings
            ORDER BY id DESC
            LIMIT 1
        """).fetchone()

        # ---------------------------------------------
        # Current values
        # ---------------------------------------------

        pressure = None
        sea_pressure = None
        temperature = None

        if latest:

            pressure = latest["pressure"]
            temperature = latest["temperature"]

            sea_pressure = sea_level_pressure(
                pressure,
                temperature
            )

        # ---------------------------------------------
        # Pressure changes
        # ---------------------------------------------

        changes = {}

        for hours in [3, 6, 12, 24]:

            change = pressure_change(
                conn,
                latest,
                hours
            )

            changes[hours] = describe_change(change)

        # ---------------------------------------------
        # Migraine history
        # ---------------------------------------------

        migraine_rows = conn.execute("""
            SELECT *
            FROM migraines
            ORDER BY timestamp DESC
            LIMIT 20
        """).fetchall()

        migraines = []

        for migraine in migraine_rows:

            migraine_time = datetime.fromisoformat(
                migraine["timestamp"]
            )

            reading = get_pressure_before(
                conn,
                migraine_time
            )

            migraine_data = {
                "id": migraine["id"],
                "timestamp": migraine_time,
                "pressure": None,
                "sea_pressure": None,
                "changes": {}
            }

            if reading:

                migraine_data["pressure"] = reading["pressure"]

                migraine_data["sea_pressure"] = sea_level_pressure(
                    reading["pressure"],
                    reading["temperature"]
                )

                for hours in [3, 6, 12, 24]:

                    old_time = (
                        migraine_time
                        - timedelta(hours=hours)
                    )

                    old_reading = get_pressure_before(
                        conn,
                        old_time
                    )

                    if old_reading:

                        change = (
                            reading["pressure"]
                            - old_reading["pressure"]
                        )

                        migraine_data["changes"][hours] = (
                            describe_change(change)
                        )

                    else:

                        migraine_data["changes"][hours] = (
                            describe_change(None)
                        )

            migraines.append(migraine_data)

    return render_template_string(
        DASHBOARD,
        pressure=pressure,
        sea_pressure=sea_pressure,
        temperature=temperature,
        changes=changes,
        migraines=migraines,
        altitude=SENSOR_ALTITUDE_METRES
    )


# =========================================================
# HTML
# =========================================================

DASHBOARD = """
<!DOCTYPE html>

<html>

<head>

<title>Home Barometer</title>

<meta
    name="viewport"
    content="width=device-width, initial-scale=1"
>

<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.9/dist/chart.umd.min.js"></script>

<style>

body {
    font-family: Arial, sans-serif;
    max-width: 1100px;
    margin: auto;
    padding: 30px;
    background: #111827;
    color: white;
}

h1 {
    font-size: 36px;
    margin-bottom: 5px;
}

h2 {
    margin-top: 35px;
}

.subtitle {
    color: #9ca3af;
    margin-bottom: 30px;
}

.cards {
    display: flex;
    gap: 20px;
    flex-wrap: wrap;
}

.card {
    background: #1f2937;
    padding: 25px;
    border-radius: 15px;
    min-width: 190px;
    flex: 1;
}

.value {
    font-size: 32px;
    font-weight: bold;
    margin-top: 8px;
}

.label {
    color: #9ca3af;
    font-size: 15px;
}

.description {
    color: #9ca3af;
    margin-top: 8px;
}

.change-large {
    border: 2px solid #ef4444;
}

.change-noticeable {
    border: 2px solid #f59e0b;
}

.change-small {
    border: 2px solid #374151;
}

.graph {
    background: white;
    margin-top: 25px;
    padding: 20px;
    border-radius: 15px;
}

.controls {
    margin-top: 20px;
}

.controls button {
    padding: 10px 16px;
    margin-right: 5px;
    cursor: pointer;
    border: none;
    border-radius: 6px;
}

.migraine-area {
    margin-top: 35px;
    background: #1f2937;
    padding: 25px;
    border-radius: 15px;
    text-align: center;
}

.migraine-button {
    background: #dc2626;
    color: white;
    border: none;
    padding: 16px 30px;
    border-radius: 10px;
    font-size: 18px;
    font-weight: bold;
    cursor: pointer;
}

.migraine-button:hover {
    background: #b91c1c;
}

.migraine-history {
    margin-top: 25px;
}

.migraine-entry {
    background: #1f2937;
    padding: 20px;
    border-radius: 12px;
    margin-bottom: 15px;
}

.migraine-date {
    font-size: 20px;
    font-weight: bold;
    margin-bottom: 12px;
}

.migraine-details {
    color: #d1d5db;
    line-height: 1.8;
}

</style>

</head>


<body>


<h1>Home Barometer</h1>

<div class="subtitle">
Sensor at approximately {{ altitude }} m above sea level
</div>


<!-- CURRENT READINGS -->

<div class="cards">


<div class="card">

<div class="label">
Station Pressure
</div>

<div class="value">

{% if pressure is not none %}

{{ "%.2f"|format(pressure) }} hPa

{% else %}

Waiting...

{% endif %}

</div>

</div>


<div class="card">

<div class="label">
Sea-Level Pressure
</div>

<div class="value">

{% if sea_pressure is not none %}

{{ "%.2f"|format(sea_pressure) }} hPa

{% else %}

Waiting...

{% endif %}

</div>

</div>


<div class="card">

<div class="label">
Temperature
</div>

<div class="value">

{% if temperature is not none %}

{{ "%.2f"|format(temperature) }} °C

{% else %}

Waiting...

{% endif %}

</div>

</div>


</div>


<!-- PRESSURE CHANGES -->

<h2>Pressure Change</h2>

<div class="cards">

{% for hours in [3, 6, 12, 24] %}

<div class="card change-{{ changes[hours].level }}">

<div class="label">
{{ hours }} Hour Change
</div>

<div class="value">

{% if changes[hours].value is not none %}

{{ changes[hours].text }}

{% else %}

Waiting...

{% endif %}

</div>

{% if changes[hours].value is not none %}

<div class="description">
{{ changes[hours].description }}
</div>

{% else %}

<div class="description">
Collecting enough history
</div>

{% endif %}

</div>

{% endfor %}

</div>


<!-- MIGRAINE BUTTON -->

<div class="migraine-area">

<h2 style="margin-top:0;">
Migraine Tracker
</h2>

<p>
Press this when a migraine begins.
</p>

<form
    method="POST"
    action="/migraine"
    onsubmit="return confirm('Record a migraine at the current time?');"
>

<button
    class="migraine-button"
    type="submit"
>
Record Migraine
</button>

</form>

</div>


<!-- GRAPH -->

<h2>Pressure History</h2>

<div class="controls">

<button onclick="loadData(6)">
6 Hours
</button>

<button onclick="loadData(24)">
24 Hours
</button>

<button onclick="loadData(168)">
7 Days
</button>

</div>


<div class="graph">

<canvas id="pressureChart"></canvas>

</div>


<!-- MIGRAINE HISTORY -->

<h2>Recorded Migraines</h2>

<div class="migraine-history">

{% if migraines %}

{% for migraine in migraines %}

<div class="migraine-entry">

<div class="migraine-date">

{{ migraine.timestamp.strftime("%d %b %Y %H:%M") }}

</div>

<div class="migraine-details">

{% if migraine.pressure is not none %}

Station pressure:
{{ "%.2f"|format(migraine.pressure) }} hPa

<br>

Sea-level pressure:
{{ "%.2f"|format(migraine.sea_pressure) }} hPa

<br><br>

Pressure change before migraine:

<br>

3 hours:
{{ migraine.changes[3].text }}

<br>

6 hours:
{{ migraine.changes[6].text }}

<br>

12 hours:
{{ migraine.changes[12].text }}

<br>

24 hours:
{{ migraine.changes[24].text }}

{% else %}

No pressure reading was available.

{% endif %}

</div>

</div>

{% endfor %}

{% else %}

<div class="card">

No migraines have been recorded yet.

</div>

{% endif %}

</div>


<script>

let chart;


async function loadData(hours)
{

    const response =
        await fetch(
            '/readings?hours=' + hours
        );

    const data =
        await response.json();


    const labels =
        data.map(
            x =>
            new Date(
                x.timestamp
            ).toLocaleString()
        );


    const pressure =
        data.map(
            x =>
            x.sea_level_pressure
        );


    if (chart)
    {
        chart.destroy();
    }


    chart = new Chart(
        document.getElementById(
            'pressureChart'
        ),
        {

            type: 'line',

            data: {

                labels: labels,

                datasets: [
                    {

                        label:
                            'Sea-Level Pressure (hPa)',

                        data:
                            pressure,

                        tension:
                            0.2,

                        pointRadius:
                            2

                    }
                ]

            },

            options: {

                responsive: true,

                interaction: {
                    intersect: false,
                    mode: 'index'
                },

                plugins: {

                    title: {

                        display: true,

                        text:
                            'Atmospheric Pressure'

                    }

                },

                scales: {

                    y: {

                        title: {

                            display: true,

                            text: 'hPa'

                        }

                    }

                }

            }

        }
    );

}


loadData(24);

</script>


</body>

</html>
"""


# =========================================================
# START SERVER
# =========================================================

if __name__ == "__main__":

    create_database()

    host = os.getenv("BAROMETER_HOST", "127.0.0.1")
    port = int(os.getenv("BAROMETER_PORT", "5001"))
    print(f"Barometer listening on http://{host}:{port}", flush=True)
    serve(app, host=host, port=port)

