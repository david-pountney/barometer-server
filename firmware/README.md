# ESP32 and BMP390 setup

Start with [Connect a sensor](../README.md#connect-a-sensor). Check that a second device on the same trusted network can reach the dashboard. The server uses unencrypted HTTP without authentication. Keep it off the public Internet.

## Wire the sensor

Disconnect USB power first. Use an ESP32 development board with GPIO 21 and 22 and a BMP390 breakout that supports 3.3 V power and logic.

| ESP32 | BMP390 breakout |
| --- | --- |
| 3V3 | VIN or VCC (check the board label) |
| GND | GND |
| GPIO 21 | SDA or SDI |
| GPIO 22 | SCL or SCK |

Use I²C mode (CS high). The sketch expects address `0x77` (SDO high). If your board uses `0x76`, change the address in `bmp.begin_I2C()`. Check your board's pinout before using another ESP32 variant.

## Configure and flash

1. In Arduino IDE 2, add `https://espressif.github.io/arduino-esp32/package_esp32_index.json` under Preferences → Additional Boards Manager URLs. Install **esp32 by Espressif Systems** in Boards Manager.
2. In Library Manager install **Adafruit BMP3XX Library** and accept all dependencies, including Adafruit BusIO and Adafruit Unified Sensor.
3. From the repository root on Kubuntu, run the following command once.

   ```sh
   cp -n firmware/barometer/config.example.h firmware/barometer/config.h
   ```

4. Edit only `config.h`. Enter your 2.4 GHz Wi-Fi name and password. Replace the example IP with the server's LAN address and match its port. Keep the `/reading` path. The ESP32 cannot reach your server through `localhost`. Git ignores this file. Keep it and compiled binaries private.
5. Open `barometer/barometer.ino` in Arduino IDE. Connect the ESP32 using a USB data cable, select the matching board (for example **ESP32 Dev Module**) and serial port, then click **Verify** and **Upload**.

## Check the first reading

Open Serial Monitor at **115200 baud** and reset the board. It discards the first sample, connects to Wi-Fi and immediately posts station pressure in hPa and temperature in °C. Expect HTTP 200 and a JSON response with `"status":"saved"`. Check the dashboard or `/readings?hours=1` on your server. Further readings arrive every five minutes. Set altitude on the server for sea-level correction.

- **BMP390 not found** — Check power, ground, SDA, SCL and address. Reset after correcting the wiring.
- **Dots continue at startup** — Check credentials and 2.4 GHz availability. The sketch waits for its initial connection.
- **HTTP error** — Check the server address, listening interface, firewall and Wi-Fi client isolation. A 404 usually means the URL path is wrong. Failed samples are skipped.
