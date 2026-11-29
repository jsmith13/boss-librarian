"""Published Roland SysEx codecs and read-only MIDI transport."""

from dataclasses import dataclass
import queue
import threading
import time

import mido


@dataclass(frozen=True)
class Device:
    name: str
    model_id: int
    patch_size: int
    bank_size: int
    modes: tuple[str, ...]


DEVICES = {
    "DD-500": Device(
        "DD-500", 0x4D, 3 * 128 + 0x5C, 6,
        ("Standard", "Tera Echo", "Slow Attack", "Filter", "Shimmer", "SFX",
         "Reverse", "Pattern", "Dual", "Vintage Digital", "Tape", "Analog"),
    ),
    "RV-500": Device(
        "RV-500", 0x42, 2 * 128 + 0x67, 2,
        ("Room", "Hall", "Plate", "Spring", "Shimmer", "Fast Decay",
         "Early Reflections", "Non-linear", "SFX", "Dual", "SRV", "Space Echo"),
    ),
}


class Cancelled(Exception):
    """The user cancelled a hardware read."""


def encode_number(number: int, width: int = 4) -> bytes:
    if not 0 <= number < 128 ** width:
        raise ValueError("Number is outside the MIDI address range.")
    return bytes((number >> (7 * shift)) & 0x7F for shift in reversed(range(width)))


def decode_number(data: bytes) -> int:
    value = 0
    for byte in data:
        if byte > 0x7F:
            raise ValueError("Invalid 7-bit MIDI data.")
        value = value * 128 + byte
    return value


def checksum(data: bytes) -> int:
    return (-sum(data)) & 0x7F


def bank_address(index: int) -> int:
    if not 0 <= index < 99:
        raise ValueError("Bank index must be between 0 and 98.")
    return decode_number(bytes((0x30, 0, 0, 0))) + (index + 1) * 4 * 128 ** 2


def patch_address(index: int) -> int:
    if not 0 <= index < 297:
        raise ValueError("Patch index must be between 0 and 296.")
    return bank_address(index // 3) + (0x10 + (index % 3) * 0x10) * 128


def request_data(device: Device, device_id: int, address: int, size: int) -> bytes:
    if not 0 <= device_id <= 0x1F or size <= 0:
        raise ValueError("Invalid device ID or read size.")
    body = encode_number(address) + encode_number(size)
    return bytes((0xF0, 0x41, device_id, 0, 0, 0, device.model_id, 0x11)) + (
        body + bytes((checksum(body), 0xF7))
    )


def data_set(device: Device, device_id: int, address: int, data: bytes) -> bytes:
    if not 0 <= device_id <= 0x1F or not 1 <= len(data) <= 128 or any(byte > 127 for byte in data):
        raise ValueError("Invalid device ID or write payload.")
    body = encode_number(address) + data
    return bytes((0xF0, 0x41, device_id, 0, 0, 0, device.model_id, 0x12)) + (
        body + bytes((checksum(body), 0xF7))
    )


def parse_data(message: bytes, device: Device, device_id: int):
    prefix = bytes((0xF0, 0x41, device_id, 0, 0, 0, device.model_id, 0x12))
    if not message.startswith(prefix):
        return None
    if len(message) < 15 or message[-1] != 0xF7:
        raise ValueError("Malformed MIDI data response.")
    body = message[8:-2]
    if any(byte > 0x7F for byte in body) or checksum(body) != message[-2]:
        raise ValueError("MIDI response checksum failed.")
    return decode_number(body[:4]), body[4:]


def find_ports(device_name: str) -> tuple[str, str]:
    inputs = [name for name in mido.get_input_names() if device_name in name]
    outputs = [name for name in mido.get_output_names() if device_name in name]
    if len(inputs) != 1 or len(outputs) != 1:
        raise RuntimeError(
            f"Expected one {device_name} input/output pair; found "
            f"{len(inputs)} inputs and {len(outputs)} outputs. "
            "Connect and power on the pedal, and close its BOSS editor."
        )
    return inputs[0], outputs[0]


class Reader:
    def __init__(self, device: Device, cancel: threading.Event | None = None):
        self.device = device
        self.cancel = cancel if cancel is not None else threading.Event()
        self.messages: queue.Queue[bytes] = queue.Queue()
        self.input = None
        self.output = None
        self.device_id = None

    def _receive(self, message):
        if message.type == "sysex":
            self.messages.put(bytes(message.bytes()))

    def __enter__(self):
        input_name, output_name = find_ports(self.device.name)
        self.input = mido.open_input(input_name, callback=self._receive)
        try:
            self.output = mido.open_output(output_name)
            self._send(bytes((0xF0, 0x7E, 0x7F, 0x06, 0x01, 0xF7)))
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                message = self._next(deadline)
                if (
                    len(message) == 15 and message[:2] == b"\xF0\x7E"
                    and message[3:6] == b"\x06\x02\x41"
                ):
                    if message[6:10] != bytes((self.device.model_id, 3, 0, 0)):
                        raise RuntimeError(
                            f"The pedal does not identify as {self.device.name} "
                            "with the supported firmware. DD-500 requires v2."
                        )
                    if message[2] > 0x1F:
                        raise RuntimeError("Pedal returned an unsupported device ID.")
                    self.device_id = message[2]
                    return self
            raise TimeoutError("The pedal did not answer the identity request.")
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, *args):
        try:
            if self.output is not None:
                self.output.close()
        finally:
            if self.input is not None:
                self.input.close()

    def _send(self, message: bytes):
        # Enforce read-only operation at the sole hardware-send boundary.
        identity = message == b"\xF0\x7E\x7F\x06\x01\xF7"
        read = (
            self.device_id is not None and len(message) == 18
            and message == request_data(
                self.device, self.device_id,
                decode_number(message[8:12]), decode_number(message[12:16]),
            )
        )
        if not identity and not read:
            raise ValueError("Hardware writes are disabled on read-only connections.")
        if self.output is None:
            raise RuntimeError("MIDI output is not open.")
        self.output.send(mido.Message.from_bytes(message))

    def _next(self, deadline: float) -> bytes:
        while time.monotonic() < deadline:
            if self.cancel.is_set():
                raise Cancelled("Read cancelled; the pedal was not modified.")
            try:
                return self.messages.get(timeout=min(0.05, max(0, deadline - time.monotonic())))
            except queue.Empty:
                continue
        raise TimeoutError("Timed out waiting for the pedal's MIDI response.")

    def read(self, address: int, size: int, timeout: float = 3) -> bytes:
        if self.device_id is None:
            raise RuntimeError("Identify the pedal before reading it.")
        while True:
            try:
                self.messages.get_nowait()
            except queue.Empty:
                break
        if self.cancel.is_set():
            raise Cancelled("Read cancelled; the pedal was not modified.")
        self._send(request_data(self.device, self.device_id, address, size))
        result = bytearray(size)
        received = bytearray(size)
        deadline = time.monotonic() + timeout
        while not all(received):
            response = parse_data(self._next(deadline), self.device, self.device_id)
            if response is None:
                continue
            start, data = response
            if start < address or start + len(data) > address + size:
                continue
            offset = start - address
            for index, value in enumerate(data, offset):
                if received[index] and result[index] != value:
                    raise ValueError("Conflicting MIDI response fragments.")
                result[index] = value
                received[index] = 1
        return bytes(result)


def download(device_name: str, progress, cancel: threading.Event):
    from .library import Library

    device = DEVICES[device_name]
    banks, patches = [], []
    with Reader(device, cancel) as reader:
        for bank in range(99):
            address = bank_address(bank)
            banks.append(reader.read(address, device.bank_size))
            for slot in range(3):
                patches.append(reader.read(patch_address(bank * 3 + slot), device.patch_size))
            progress(bank + 1, 99)
    return Library(device_name, tuple(banks), tuple(patches), tuple(patches))
