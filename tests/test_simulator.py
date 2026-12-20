import json
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
from pymodbus.datastore import ModbusDeviceContext

from modbus_simulator.simulator import RegisterStore, create_web_app, load_config


class RegisterStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = RegisterStore(
            [{"name": "speed", "type": "holding", "address": 5, "value": 10}]
        )

    def test_add_update_and_remove_are_reflected_in_modbus_datastore(self):
        self.store.add(
            {"name": "running", "type": "coil", "address": 0, "value": 1}
        )
        device = ModbusDeviceContext(
            co=self.store.blocks["coil"],
            hr=self.store.blocks["holding"],
        )
        self.assertEqual(device.getValues(3, 5, 1), [10])
        self.assertEqual(device.getValues(1, 0, 1), [1])

        self.store.update("holding", 5, {"value": 42})
        self.assertEqual(device.getValues(3, 5, 1), [42])
        self.store.remove("holding", 5)
        self.assertEqual(device.getValues(3, 5, 1).name, "ILLEGAL_ADDRESS")

    def test_read_only_register_rejects_modbus_writes(self):
        store = RegisterStore(
            [
                {
                    "name": "speed",
                    "type": "holding",
                    "address": 5,
                    "value": 10,
                    "writable": False,
                }
            ]
        )
        device = ModbusDeviceContext(hr=store.blocks["holding"])
        result = device.setValues(6, 5, [20])
        self.assertEqual(result.name, "ILLEGAL_ADDRESS")

    def test_modbus_writes_are_reflected_by_the_hmi_api(self):
        device = ModbusDeviceContext(hr=self.store.blocks["holding"])
        device.setValues(6, 5, [20])
        self.assertEqual(self.store.list()[0]["value"], 20)

    def test_duplicate_address_and_invalid_value_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.store.add(
                {"name": "other", "type": "holding", "address": 5, "value": 0}
            )
        with self.assertRaisesRegex(ValueError, "must be 0 or 1"):
            self.store.add(
                {"name": "bad coil", "type": "coil", "address": 2, "value": 2}
            )


class ConfigTests(unittest.TestCase):
    def test_reads_json_config_and_validates_registers(self):
        config = {
            "modbus": {"port": 1502},
            "registers": [
                {"name": "status", "type": "holding", "address": 1, "value": 7}
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(config), encoding="utf-8")
            loaded = load_config(path)
        self.assertEqual(loaded["modbus"]["port"], 1502)
        self.assertEqual(loaded["registers"][0]["name"], "status")
        RegisterStore(loaded["registers"])


class RegisterApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = TestClient(TestServer(create_web_app(RegisterStore([]))))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_register_crud_endpoints(self):
        response = await self.client.post(
            "/api/registers",
            json={
                "name": "temperature",
                "type": "input",
                "address": 2,
                "value": 25,
            },
        )
        self.assertEqual(response.status, 201)
        response = await self.client.get("/api/registers")
        self.assertEqual((await response.json())["registers"][0]["value"], 25)

        response = await self.client.put(
            "/api/registers/input/2", json={"value": 27}
        )
        self.assertEqual((await response.json())["register"]["value"], 27)
        response = await self.client.delete("/api/registers/input/2")
        self.assertEqual(response.status, 200)
        response = await self.client.get("/api/registers")
        self.assertEqual((await response.json())["registers"], [])

    async def test_api_reports_invalid_registers(self):
        response = await self.client.post(
            "/api/registers",
            json={"name": "invalid", "type": "coil", "address": 0, "value": 3},
        )
        self.assertEqual(response.status, 400)
        self.assertIn("must be 0 or 1", (await response.json())["error"])

    async def test_hmi_is_served(self):
        response = await self.client.get("/")
        self.assertEqual(response.status, 200)
        self.assertIn("Modbus simulator", await response.text())


if __name__ == "__main__":
    unittest.main()
