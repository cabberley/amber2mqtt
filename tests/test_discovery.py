"""MQTT discovery and reconnect tests."""

import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import mock_open, patch

from paho.mqtt import client as mqtt_client

import mqttmessages  # noqa: F401  Reads the timezone, so load before open() is mocked
from const import (
    AEMO_DISCOVERY_TOPIC,
    AMBER_DISCOVERY_TOPIC,
    AMBER_FORECAST_DISCOVERY_TOPIC,
    SENSOR_FORECAST_30MIN_LIST,
    SENSOR_FORECAST_5MIN_EXTENDED_LIST,
    SENSOR_FORECAST_5MIN_LIST,
    SENSOR_FORECAST_USER_LIST,
)

# Home Assistant removes a component when its config holds only the platform.
REMOVED = {"p": "sensor"}


def load_send2mqtt(**forecast_options):
    config = {
        "amber": forecast_options,
        "mqtt": {"broker": "localhost", "port": 1883, "client_id": "test"},
    }
    spec = importlib.util.spec_from_file_location(
        "discovery_test_send2mqtt",
        Path(__file__).resolve().parents[1] / "send2mqtt.py",
    )
    module = importlib.util.module_from_spec(spec)
    with (
        patch("builtins.open", mock_open(read_data=json.dumps(config))),
        patch("os.path.isfile", return_value=False),
    ):
        spec.loader.exec_module(module)
    return module


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        for name, result in (("connect", 0), ("subscribe", (0, 1)), ("publish", (0, 1))):
            patcher = patch.object(mqtt_client.Client, name, return_value=result)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def broker_client(self, **forecast_options):
        return load_send2mqtt(**forecast_options).mqttConnectBroker()

    def connected(self, client):
        client.on_connect(client, None, {}, 0, None)

    def home_assistant_online(self, client):
        message = mqtt_client.MQTTMessage(topic=b"homeassistant/status")
        message.payload = b"online"
        client.on_message(client, None, message)

    def retained(self):
        """What the broker would hold: the last retained payload per topic."""
        return {
            call.args[0]: json.loads(call.args[1])
            for call in self.publish.call_args_list
            if call.kwargs.get("retain")
        }

    def retained_forecasts(self):
        """Forecast sensors that Home Assistant would create or keep."""
        cmps = self.retained()[AMBER_FORECAST_DISCOVERY_TOPIC]["cmps"]
        return {sensor for sensor, config in cmps.items() if config != REMOVED}

    def removed_forecasts(self):
        """Forecast sensors that Home Assistant would remove."""
        cmps = self.retained()[AMBER_FORECAST_DISCOVERY_TOPIC]["cmps"]
        return {sensor for sensor, config in cmps.items() if config == REMOVED}

    def test_every_connection_subscribes_to_home_assistant_status(self):
        client = self.broker_client()
        self.connected(client)
        self.connected(client)
        topics = [call.args[0] for call in self.subscribe.call_args_list]
        self.assertEqual(topics, ["homeassistant/status"] * 2)

    def test_reconnect_republishes_discovery(self):
        client = self.broker_client(forecast5min="True")
        self.connected(client)
        self.publish.reset_mock()
        self.connected(client)
        self.assertEqual(
            set(self.retained()),
            {AMBER_DISCOVERY_TOPIC, AEMO_DISCOVERY_TOPIC, AMBER_FORECAST_DISCOVERY_TOPIC},
        )

    def test_failed_connection_does_not_subscribe_or_publish(self):
        client = self.broker_client(forecast5min="True")
        client.on_connect(client, None, {}, 135, None)
        self.subscribe.assert_not_called()
        self.publish.assert_not_called()

    def test_retained_discovery_contains_every_enabled_forecast(self):
        client = self.broker_client(
            forecast5min="True", forecast30min="True",
            forecastUser="True", forecast288="True",
        )
        self.home_assistant_online(client)
        self.assertEqual(
            self.retained_forecasts(),
            set(
                SENSOR_FORECAST_5MIN_LIST + SENSOR_FORECAST_30MIN_LIST
                + SENSOR_FORECAST_USER_LIST + SENSOR_FORECAST_5MIN_EXTENDED_LIST
            ),
        )

    def test_retained_discovery_excludes_disabled_forecasts(self):
        client = self.broker_client(
            forecast5min="True", forecast30min="False",
            forecastUser="True", forecast288="False",
        )
        self.home_assistant_online(client)
        self.assertEqual(
            self.retained_forecasts(),
            set(SENSOR_FORECAST_5MIN_LIST + SENSOR_FORECAST_USER_LIST),
        )

    def test_forecast288_includes_its_source_forecasts(self):
        client = self.broker_client(forecast288="True")
        self.home_assistant_online(client)
        self.assertEqual(
            self.retained_forecasts(),
            set(
                SENSOR_FORECAST_5MIN_LIST + SENSOR_FORECAST_30MIN_LIST
                + SENSOR_FORECAST_5MIN_EXTENDED_LIST
            ),
        )

    def test_disabled_forecasts_are_removed(self):
        client = self.broker_client(
            forecast5min="True", forecast30min="False",
            forecastUser="True", forecast288="False",
        )
        self.connected(client)
        self.assertEqual(
            self.removed_forecasts(),
            set(SENSOR_FORECAST_30MIN_LIST + SENSOR_FORECAST_5MIN_EXTENDED_LIST),
        )

    def test_all_forecasts_are_removed_when_none_are_enabled(self):
        client = self.broker_client()
        self.connected(client)
        self.assertIn(AMBER_FORECAST_DISCOVERY_TOPIC, self.retained())
        self.assertEqual(self.retained_forecasts(), set())
        self.assertEqual(
            self.removed_forecasts(),
            set(
                SENSOR_FORECAST_5MIN_LIST + SENSOR_FORECAST_30MIN_LIST
                + SENSOR_FORECAST_USER_LIST + SENSOR_FORECAST_5MIN_EXTENDED_LIST
            ),
        )


if __name__ == "__main__":
    unittest.main()
