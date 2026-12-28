#!/usr/bin/env python3
"""Check stored readings independently of Flask; run once per minute."""
import argparse
import os
import json
from contextlib import closing
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib import request

BASE = Path(__file__).resolve().parent
LIMIT_SECONDS = 15 * 60

def get_topic():
    topic = os.getenv('NTFY_TOPIC', '').strip()
    if not topic:
        raise RuntimeError('Set NTFY_TOPIC before running the monitor')
    return topic

def notify(title, message, priority='default'):
    req = request.Request(
        'https://ntfy.sh/' + get_topic(), data=message.encode('utf-8'),
        headers={'Title': title, 'Priority': priority}, method='POST')
    with request.urlopen(req, timeout=15) as response:
        response.read()

def check():
    state_path = BASE / 'barometer_monitor_state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'outage': False}
    now = datetime.now(timezone.utc)
    # Read-only mode prevents accidentally creating an empty readings database.
    with closing(sqlite3.connect((BASE / 'barometer.db').as_uri() + '?mode=ro', uri=True, timeout=10)) as conn, conn:
        row = conn.execute('SELECT timestamp FROM readings ORDER BY id DESC LIMIT 1').fetchone()
    if row:
        latest = datetime.fromisoformat(row[0])
        if latest.tzinfo is None:
            raise RuntimeError('Latest reading has no timezone; check server timestamps')
        age = max(0, (now - latest).total_seconds())
        stale = age >= LIMIT_SECONDS
        detail = f'No readings received for {int(age // 60)} minutes. Last reading: {latest.isoformat()}.'
    else:
        stale = True
        detail = 'The readings database contains no readings.'

    if stale and not state['outage']:
        notify('Barometer: readings stopped', detail + ' Check the ESP32, Wi-Fi and server.', 'high')
        state['outage'] = True
        print('Outage notification sent.', flush=True)
    elif not stale and state['outage']:
        notify('Barometer back online', 'New barometer readings are arriving again.')
        state['outage'] = False
        print('Recovery notification sent.', flush=True)
    else:
        print('Waiting for recovery.' if stale else 'Readings are up to date.', flush=True)
    # Only record transitions after successful notification delivery.
    temporary = state_path.with_suffix('.tmp')
    temporary.write_text(json.dumps(state))
    temporary.replace(state_path)

def main():
    import fcntl
    get_topic()
    parser = argparse.ArgumentParser()
    parser.add_argument('--test', action='store_true', help='Send a test notification only')
    args = parser.parse_args()
    with (BASE / 'barometer_monitor.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.test:
            notify('Barometer monitor test', 'Missing-reading notifications are configured.')
            print('Test notification sent.')
        else:
            check()

if __name__ == '__main__':
    main()
