ARG IMAGE=python:3.12-alpine
ARG BASEFOLDER=/opt
ARG APP=modbus-simulator
ARG APPFOLDER=${BASEFOLDER}/${APP}

FROM ${IMAGE}
ARG APPFOLDER

WORKDIR ${APPFOLDER}

COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache --root-user-action ignore .

COPY config.json ./

ENTRYPOINT ["python", "-m", "modbus_simulator"]
CMD ["--config", "config.json"]

EXPOSE 5020/tcp 8080/tcp
