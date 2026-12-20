# Modbus Simulator

A configurable Modbus TCP simulator with a browser-based HMI and JSON API.

## Getting Started

```sh
python -m pip install -e .
modbus-simulator --config config.json
```

The example configuration exposes Modbus TCP on port `5020` and the HMI at
`http://localhost:8080`. Use the HMI to add and remove registers or change their
values. Changes apply until the simulator restarts; initial values are defined
in `config.json`.

The HMI/API does not provide authentication and should only be exposed on a
trusted network.

Each register has a name, a type (`coil`, `discrete_input`, `holding`, or
`input`), a zero-based address, and an integer value from `0` to `65535` (coils
and discrete inputs accept `0` or `1`). Holding registers and coils are
writable by Modbus clients by default; set `"writable": false` to disable this.
Inputs are read-only.

## Docker

```sh
docker build -t modbus-simulator .
docker run --rm -p 5020:5020 -p 8080:8080 modbus-simulator
```

To use a custom configuration, mount it as a read-only file:

```sh
docker run --rm -p 5020:5020 -p 8080:8080 \
  -v "$PWD/config.json:/config/config.json:ro" \
  modbus-simulator --config /config/config.json
```

## API

- `GET /api/registers` — List registers
- `POST /api/registers` — Add a register (JSON register object)
- `PUT /api/registers/{type}/{address}` — Set a register value, e.g. `{"value": 42}`
- `DELETE /api/registers/{type}/{address}` — Remove a register

## GitHub Actions

The workflows test on Python 3.11 and 3.12 and build the Docker image. Publishing
runs only for published, non-prerelease GitHub Releases. The release tag (for
example, `v0.1.0`) must match the version in `pyproject.toml`; the image is tagged
with that version (for example, `0.1.0`) and `latest`. Set `DOCKERHUB_USERNAME`
to `bksolutions` and `DOCKERHUB_TOKEN` to the Docker Hub token as repository
secrets to publish to `bksolutions/modbus-simulator` and update its description.
