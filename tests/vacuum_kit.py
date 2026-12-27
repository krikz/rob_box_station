"""Пылесос понарошку: отвечает по настоящему UDP, шифром и подписью, как ``dreame.vacuum.mc1808`` дома.

Примерить его к настоящей колонке: ``python tests/vacuum_kit.py`` на компьютере в той же сети — и вписать на странице
«Пылесос» ключ :data:`TOKEN`. Что его просили сделать, он печатает."""

import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_miio import HEAD, HELLO, MAGIC, PORT, MiioError, Sealer  # noqa: E402

TOKEN = "00112233445566778899aabbccddeeff"
MODEL = "dreame.vacuum.mc1808"
#: Где у него что (https://home.miot-spec.com/spec/dreame.vacuum.mc1808): свойства — чего он касается словами.
CHARGE, STATE, DOCK, FAULT, POWER, BRUSH, SIDE, FILTER, WHOLE = (
    (2, 1), (3, 2), (2, 2), (3, 1), (18, 6), (26, 2), (28, 2), (27, 1), (18, 18))
DEEDS = {(3, 1): "start", (3, 2): "stop", (2, 1): "home", (17, 1): "locate"}


class Robot(threading.Thread):
    """``deaf`` — сколько пакетов подряд он пропустит, ``refuses`` — действия, на которые ответит отказом."""

    def __init__(self, token: str = TOKEN, device: int = 0x1A2B3C4D, model: str = MODEL, port: int = 0) -> None:
        super().__init__(daemon=True)
        self.device, self.model, self.sealer = device, model, Sealer(token)
        self.props = {CHARGE: 100, STATE: 6, DOCK: 1, FAULT: 0, POWER: 1, BRUSH: 90, SIDE: 80, FILTER: 40, WHOLE: 1}
        self.done, self.asked, self.refuses, self.deaf, self._stamp = [], [], set(), 0, 5000
        self._link = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._link.bind(("0.0.0.0", port))
        self.port = self._link.getsockname()[1]
        self.start()

    def run(self) -> None:
        while True:
            try:
                packet, who = self._link.recvfrom(4096)
            except OSError:  # закрыли
                return
            answer = self._answer(packet)
            if answer and self.deaf <= 0:
                self._link.sendto(answer, who)
            self.deaf -= 1

    def close(self) -> None:
        self._link.close()

    def _answer(self, packet: bytes) -> bytes:
        if packet == HELLO:
            return HEAD.pack(MAGIC, HEAD.size, 0, self.device, self._stamp, b"\xff" * 16)
        try:
            message = self.sealer.unpack(packet)
        except MiioError:  # чужой ключ настоящее устройство тоже встречает молчанием
            return b""
        if HEAD.unpack_from(packet)[4] < self._stamp:  # и прошлогоднюю просьбу
            return b""
        if self.deaf <= 0:
            self.asked.append(message["method"])
        self._stamp += 1
        return self.sealer.pack(self.device, self._stamp, {"id": message["id"], **self._did(message), "exe_time": 9})

    def _did(self, message: dict) -> dict:
        method, params = message["method"], message["params"]
        if method == "miIO.info":
            return {"result": {"model": self.model, "fw_ver": "3.5.8"}}
        if method == "get_properties":
            values = [self.props.get((row["siid"], row["piid"])) for row in params]
            return {"result": [{**row, "code": -4001} if value is None else {**row, "code": 0, "value": value}
                               for row, value in zip(params, values)]}
        if method == "set_properties":
            self.props[(params[0]["siid"], params[0]["piid"])] = params[0]["value"]
            return {"result": [{**params[0], "code": 0}]}
        if method != "action":
            return {"error": {"code": -32601, "message": "Method not found."}}
        deed = DEEDS[(params["siid"], params["aiid"])]
        if deed in self.refuses:
            return {"result": {"code": -4005}}
        self.done.append(deed)
        self.props[STATE] = {"start": 1, "stop": 3, "home": 5}.get(deed, self.props[STATE])
        return {"result": {"did": params["did"], "code": 0, "out": []}}


if __name__ == "__main__":
    robot, told = Robot(port=PORT), 0
    print(f"пылесос на порту {PORT}, ключ {TOKEN}", flush=True)
    while True:
        time.sleep(0.2)
        for deed in robot.done[told:]:
            print(deed, flush=True)
        told = len(robot.done)
