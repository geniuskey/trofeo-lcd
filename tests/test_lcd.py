import unittest
from unittest.mock import Mock, patch

import usb.core

from lcd import TrofeoLcd


class UsbCleanupTests(unittest.TestCase):
    def test_failed_initialization_disposes_device(self):
        dev = Mock()
        error = usb.core.USBError("disconnected during handshake")
        with (
            patch("lcd.libusb_package.get_libusb1_backend"),
            patch("lcd.usb.core.find", return_value=dev),
            patch.object(TrofeoLcd, "_initialize", side_effect=error),
            patch("lcd.usb.util.dispose_resources") as dispose,
        ):
            with self.assertRaises(usb.core.USBError):
                TrofeoLcd()
            dispose.assert_called_once_with(dev)

    def test_close_disposes_even_if_release_fails(self):
        lcd = TrofeoLcd.__new__(TrofeoLcd)
        lcd.dev, lcd.intf = Mock(), 0
        with (
            patch("lcd.usb.util.release_interface", side_effect=usb.core.USBError("unplugged")),
            patch("lcd.usb.util.dispose_resources") as dispose,
        ):
            with self.assertRaises(usb.core.USBError):
                lcd.close()
            dispose.assert_called_once_with(lcd.dev)

    def test_close_releases_then_disposes(self):
        lcd = TrofeoLcd.__new__(TrofeoLcd)
        lcd.dev, lcd.intf = Mock(), 0
        calls = Mock()
        with (
            patch("lcd.usb.util.release_interface", calls.release),
            patch("lcd.usb.util.dispose_resources", calls.dispose),
        ):
            lcd.close()
        self.assertEqual(calls.mock_calls, [
            unittest.mock.call.release(lcd.dev, 0),
            unittest.mock.call.dispose(lcd.dev),
        ])


if __name__ == "__main__":
    unittest.main()
