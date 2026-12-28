#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <Adafruit_Sensor.h>
#include <Adafruit_BMP3XX.h>
#include "config.h"


Adafruit_BMP3XX bmp;

// Send every 5 minutes
const unsigned long SEND_INTERVAL =
    5UL * 60UL * 1000UL;

unsigned long lastSend = 0;


void setup()
{
    Serial.begin(115200);
    delay(1000);

    // --------------------
    // BMP390
    // --------------------
    Wire.begin(21, 22);

    Serial.println("Starting BMP390...");

    if (!bmp.begin_I2C(0x77))
    {
        Serial.println("ERROR: BMP390 not found!");

        while (1)
        {
            delay(10);
        }
    }

    Serial.println("BMP390 found!");

    bmp.setTemperatureOversampling(
        BMP3_OVERSAMPLING_8X
    );

    bmp.setPressureOversampling(
        BMP3_OVERSAMPLING_4X
    );

    bmp.setIIRFilterCoeff(
        BMP3_IIR_FILTER_COEFF_3
    );

    // Allow the BMP390 to settle after startup.
    delay(2000);

    // --------------------
    // Discard first reading
    // --------------------
    Serial.println(
        "Taking and discarding first reading..."
    );

    if (bmp.performReading())
    {
        float discardedPressure =
            bmp.pressure / 100.0;

        float discardedTemperature =
            bmp.temperature;

        Serial.print("Discarded pressure: ");
        Serial.print(discardedPressure, 2);
        Serial.println(" hPa");

        Serial.print("Discarded temperature: ");
        Serial.print(discardedTemperature, 2);
        Serial.println(" °C");
    }
    else
    {
        Serial.println(
            "First BMP390 reading failed."
        );
    }

    // Give the sensor a moment before the real reading.
    delay(1000);

    // --------------------
    // Wi-Fi
    // --------------------
    Serial.print("Connecting to Wi-Fi");

    WiFi.begin(WIFI_NAME, WIFI_PASSWORD);

    while (WiFi.status() != WL_CONNECTED)
    {
        delay(500);
        Serial.print(".");
    }

    Serial.println();
    Serial.println("Wi-Fi connected!");

    Serial.print("ESP32 IP: ");
    Serial.println(WiFi.localIP());

    // Make the first valid reading happen immediately.
    lastSend = millis() - SEND_INTERVAL;
}


void loop()
{
    if (millis() - lastSend >= SEND_INTERVAL)
    {
        lastSend = millis();

        sendReading();
    }

    delay(100);
}


void sendReading()
{
    // --------------------
    // Reconnect Wi-Fi
    // --------------------
    if (WiFi.status() != WL_CONNECTED)
    {
        Serial.println(
            "Wi-Fi disconnected. Reconnecting..."
        );

        WiFi.reconnect();

        unsigned long start = millis();

        while (
            WiFi.status() != WL_CONNECTED &&
            millis() - start < 10000
        )
        {
            delay(500);
            Serial.print(".");
        }

        Serial.println();

        if (WiFi.status() != WL_CONNECTED)
        {
            Serial.println(
                "Could not reconnect to Wi-Fi."
            );

            return;
        }
    }

    // --------------------
    // Read BMP390
    // --------------------
    if (!bmp.performReading())
    {
        Serial.println(
            "Failed to read BMP390."
        );

        return;
    }

    float pressure =
        bmp.pressure / 100.0;

    float temperature =
        bmp.temperature;

    Serial.println("-----------------------");

    Serial.print("Pressure: ");
    Serial.print(pressure, 2);
    Serial.println(" hPa");

    Serial.print("Temperature: ");
    Serial.print(temperature, 2);
    Serial.println(" °C");

    // --------------------
    // Create JSON
    // --------------------
    String json = "{";

    json += "\"pressure\":";
    json += String(pressure, 2);

    json += ",";

    json += "\"temperature\":";
    json += String(temperature, 2);

    json += "}";

    Serial.print("Sending: ");
    Serial.println(json);

    // --------------------
    // Send to barometer server
    // --------------------
    HTTPClient http;

    http.begin(SERVER_URL);

    http.addHeader(
        "Content-Type",
        "application/json"
    );

    int responseCode =
        http.POST(json);

    if (responseCode > 0)
    {
        Serial.print("Server response: ");
        Serial.println(responseCode);

        Serial.print("Response body: ");
        Serial.println(http.getString());
    }
    else
    {
        Serial.print("HTTP error: ");
        Serial.println(responseCode);
    }

    http.end();
}