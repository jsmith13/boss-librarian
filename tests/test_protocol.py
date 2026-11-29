import unittest
from unittest.mock import Mock

from boss_librarian.protocol import (
    Cancelled, DEVICES, Reader, bank_address, checksum, decode_number,
    encode_number, parse_data, request_data,
)


def response(address, data, device=DEVICES["DD-500"]):
    body = encode_number(address) + data
    return bytes((0xF0, 0x41, 0, 0, 0, 0, device.model_id, 0x12)) + body + bytes((checksum(body), 0xF7))


class ProtocolTests(unittest.TestCase):
    def test_request_and_address_carry(self):
        device = DEVICES["DD-500"]
        self.assertEqual(encode_number(bank_address(0)), b"\x30\x04\x00\x00")
        self.assertEqual(encode_number(bank_address(98)), b"\x33\x0C\x00\x00")
        request = request_data(device, 0, bank_address(0), device.bank_size)
        self.assertEqual(request[8:16], b"\x30\x04\x00\x00\x00\x00\x00\x06")
        self.assertEqual(sum(request[8:-1]) % 128, 0)
        for value in (0, 127, 128, 476, 128 ** 4 - 1):
            self.assertEqual(decode_number(encode_number(value)), value)

    def test_bad_checksum_and_other_device(self):
        device = DEVICES["DD-500"]
        data = response(bank_address(0), b"\x01\x02")
        self.assertEqual(parse_data(data, device, 0), (bank_address(0), b"\x01\x02"))
        broken = bytearray(data)
        broken[-2] ^= 1
        with self.assertRaises(ValueError):
            parse_data(bytes(broken), device, 0)
        self.assertIsNone(parse_data(data, DEVICES["RV-500"], 0))

    def test_fragmented_response_out_of_order(self):
        reader = Reader(DEVICES["DD-500"])
        reader.device_id = 0
        reader.output = Mock()
        address = bank_address(0)
        def send(_):
            reader.messages.put(response(address + 2, b"\x03\x04"))
            reader.messages.put(response(address, b"\x01\x02"))
        reader.output.send.side_effect = send
        self.assertEqual(reader.read(address, 4), b"\x01\x02\x03\x04")

    def test_writes_rejected_and_cancellation(self):
        reader = Reader(DEVICES["DD-500"])
        reader.device_id = 0
        reader.output = Mock()
        with self.assertRaises(ValueError):
            reader._send(response(bank_address(0), b"\x01"))
        reader.output.send.assert_not_called()
        reader.cancel.set()
        with self.assertRaises(Cancelled):
            reader.read(bank_address(0), 4)

    def test_missing_fragment_times_out(self):
        reader = Reader(DEVICES["DD-500"])
        reader.device_id = 0
        reader.output = Mock()
        with self.assertRaises(TimeoutError):
            reader.read(bank_address(0), 4, timeout=0.02)


if __name__ == "__main__":
    unittest.main()
