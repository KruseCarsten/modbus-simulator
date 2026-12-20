#!/usr/bin/env python3
"""Configurable Modbus TCP simulator with an editable web interface."""

import argparse
import asyncio
import json
import logging
from pathlib import Path
from typing import Any

from aiohttp import web
from pymodbus.constants import ExcCodes
from pymodbus.datastore import (
    ModbusDeviceContext,
    ModbusServerContext,
    ModbusSparseDataBlock,
)
from pymodbus.server import ModbusTcpServer


LOGGER = logging.getLogger("modbus-simulator")
REGISTER_TYPES = ("coil", "discrete_input", "holding", "input")
MODBUS_WRITABLE_TYPES = {"coil", "holding"}
MAX_REGISTER_ADDRESS = 65535


class RegisterBlock(ModbusSparseDataBlock):
    """Sparse register block that limits Modbus writes to configured points."""

    def __init__(self) -> None:
        super().__init__(mutable=False)
        self.writable: set[int] = set()

    def add_register(self, address: int, value: int, writable: bool) -> None:
        self.values[address + 1] = value
        if writable:
            self.writable.add(address + 1)

    def remove_register(self, address: int) -> None:
        internal_address = address + 1
        self.values.pop(internal_address, None)
        self.writable.discard(internal_address)

    def update_register(self, address: int, value: int) -> None:
        self.values[address + 1] = value

    def setValues(self, address: int, values: Any, use_as_default: bool = False):
        values = values if isinstance(values, list) else [values]
        if any(address + offset not in self.writable for offset in range(len(values))):
            return ExcCodes.ILLEGAL_ADDRESS
        return super().setValues(address, values, use_as_default)


class RegisterStore:
    """Validate and manage configured Modbus points and their datastore blocks."""

    def __init__(self, register_configs: list[dict[str, Any]]) -> None:
        self.blocks = {register_type: RegisterBlock() for register_type in REGISTER_TYPES}
        self.registers: dict[tuple[str, int], dict[str, Any]] = {}
        self.names: set[str] = set()
        for register_config in register_configs:
            self.add(register_config)

    def add(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("Register must be a JSON object")
        name = data.get("name")
        register_type = data.get("type")
        address = data.get("address")
        value = data.get("value")
        writable = data.get("writable")

        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("name must be a non-empty string of at most 100 characters")
        name = name.strip()
        if not isinstance(register_type, str) or register_type not in REGISTER_TYPES:
            raise ValueError(f"type must be one of: {', '.join(REGISTER_TYPES)}")
        if isinstance(address, bool) or not isinstance(address, int):
            raise ValueError("address must be an integer")
        if not 0 <= address <= MAX_REGISTER_ADDRESS:
            raise ValueError(f"address must be between 0 and {MAX_REGISTER_ADDRESS}")
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("value must be an integer")
        if register_type in ("coil", "discrete_input"):
            if value not in (0, 1):
                raise ValueError(f"{register_type} values must be 0 or 1")
        elif not 0 <= value <= 65535:
            raise ValueError("register values must be between 0 and 65535")
        if writable is None:
            writable = register_type in MODBUS_WRITABLE_TYPES
        if not isinstance(writable, bool):
            raise ValueError("writable must be a boolean")
        if writable and register_type not in MODBUS_WRITABLE_TYPES:
            raise ValueError(f"{register_type} registers cannot be written by Modbus clients")
        key = (register_type, address)
        if key in self.registers:
            raise ValueError(f"{register_type} address {address} already exists")
        if name in self.names:
            raise ValueError(f"register name {name!r} already exists")

        register = {
            "name": name,
            "type": register_type,
            "address": address,
            "value": value,
            "writable": writable,
        }
        self.registers[key] = register
        self.names.add(name)
        self.blocks[register_type].add_register(address, value, writable)
        return register.copy()

    def list(self) -> list[dict[str, Any]]:
        return sorted(
            (
                {
                    **register,
                    "value": self.blocks[register["type"]].values[
                        register["address"] + 1
                    ],
                }
                for register in self.registers.values()
            ),
            key=lambda register: (register["type"], register["address"]),
        )

    def update(self, register_type: str, address: int, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or set(data) != {"value"}:
            raise ValueError("request body must contain only a value field")
        value = data["value"]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("value must be an integer")
        key = (register_type, address)
        if key not in self.registers:
            raise KeyError(f"{register_type} address {address} does not exist")
        if register_type in ("coil", "discrete_input"):
            if value not in (0, 1):
                raise ValueError(f"{register_type} values must be 0 or 1")
        elif not 0 <= value <= 65535:
            raise ValueError("register values must be between 0 and 65535")
        self.registers[key]["value"] = value
        self.blocks[register_type].update_register(address, value)
        return self.registers[key].copy()

    def remove(self, register_type: str, address: int) -> None:
        key = (register_type, address)
        register = self.registers.pop(key, None)
        if register is None:
            raise KeyError(f"{register_type} address {address} does not exist")
        self.names.remove(register["name"])
        self.blocks[register_type].remove_register(address)


def load_config(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as config_file:
            config = json.load(config_file)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read configuration file {path}: {exc}") from exc
    if not isinstance(config, dict):
        raise ValueError("Configuration root must be a JSON object")

    modbus = config.get("modbus")
    if not isinstance(modbus, dict):
        raise ValueError("Configuration must contain a modbus object")
    host = modbus.get("host", "0.0.0.0")
    port = modbus.get("port", 5020)
    unit_id = modbus.get("unit_id", 1)
    if not isinstance(host, str) or not host:
        raise ValueError("modbus.host must be a non-empty string")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("modbus.port must be between 1 and 65535")
    if isinstance(unit_id, bool) or not isinstance(unit_id, int) or not 0 <= unit_id <= 247:
        raise ValueError("modbus.unit_id must be between 0 and 247")

    web_config = config.get("web", {})
    if not isinstance(web_config, dict):
        raise ValueError("web must be a JSON object")
    web_host = web_config.get("host", "0.0.0.0")
    web_port = web_config.get("port", 8080)
    if not isinstance(web_host, str) or not web_host:
        raise ValueError("web.host must be a non-empty string")
    if isinstance(web_port, bool) or not isinstance(web_port, int) or not 1 <= web_port <= 65535:
        raise ValueError("web.port must be between 1 and 65535")

    register_configs = config.get("registers")
    if not isinstance(register_configs, list):
        raise ValueError("Configuration must contain a registers array")
    return {
        "modbus": {"host": host, "port": port, "unit_id": unit_id},
        "web": {"host": web_host, "port": web_port},
        "registers": register_configs,
    }


def create_web_app(store: RegisterStore) -> web.Application:
    app = web.Application()

    async def index(_request: web.Request) -> web.FileResponse:
        return web.FileResponse(Path(__file__).parent / "web" / "index.html")

    async def list_registers(_request: web.Request) -> web.Response:
        return web.json_response({"registers": store.list()})

    async def add_register(request: web.Request) -> web.Response:
        try:
            register = store.add(await request.json())
        except (ValueError, web.HTTPBadRequest) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"register": register}, status=201)

    async def update_register(request: web.Request) -> web.Response:
        try:
            register = store.update(
                request.match_info["register_type"],
                int(request.match_info["address"]),
                await request.json(),
            )
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)
        except (ValueError, web.HTTPBadRequest) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"register": register})

    async def remove_register(request: web.Request) -> web.Response:
        try:
            store.remove(
                request.match_info["register_type"],
                int(request.match_info["address"]),
            )
        except KeyError as exc:
            return web.json_response({"error": str(exc)}, status=404)
        return web.json_response({"result": "removed"})

    app.add_routes(
        [
            web.get("/", index),
            web.get("/api/registers", list_registers),
            web.post("/api/registers", add_register),
            web.put(
                "/api/registers/{register_type}/{address:[0-9]+}",
                update_register,
            ),
            web.delete(
                "/api/registers/{register_type}/{address:[0-9]+}",
                remove_register,
            ),
        ]
    )
    return app


async def run(config_path: Path) -> None:
    config = load_config(config_path)
    store = RegisterStore(config["registers"])
    modbus_config = config["modbus"]
    device = ModbusDeviceContext(
        co=store.blocks["coil"],
        di=store.blocks["discrete_input"],
        hr=store.blocks["holding"],
        ir=store.blocks["input"],
    )
    context = ModbusServerContext(
        devices={modbus_config["unit_id"]: device},
        single=False,
    )
    modbus_server = ModbusTcpServer(
        context,
        address=(modbus_config["host"], modbus_config["port"]),
    )
    web_config = config["web"]
    runner = web.AppRunner(create_web_app(store))
    await runner.setup()
    site = web.TCPSite(runner, web_config["host"], web_config["port"])
    try:
        await site.start()
        LOGGER.info(
            "Modbus TCP listening on %s:%s; HMI on http://%s:%s",
            modbus_config["host"],
            modbus_config["port"],
            web_config["host"],
            web_config["port"],
        )
        await modbus_server.serve_forever()
    finally:
        await modbus_server.shutdown()
        await runner.cleanup()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.json"),
        help="path to the simulator JSON configuration (default: config.json)",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        asyncio.run(run(args.config))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
