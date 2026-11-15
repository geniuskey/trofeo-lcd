"""Thermalright Trofeo Vision 9.16 (USB 0416:5408, LY protocol) driver.

Protocol ported from haven80/trofeo-lcd-rs: frames are JPEG, packed into 512-byte
chunks (16-byte header + 496 data) and written over bulk OUT.
"""

import io
import struct

import libusb_package
import usb.core
import usb.util
from PIL import Image

VENDOR_ID = 0x0416
PRODUCT_IDS = {0x5408: 1, 0x5409: 2}
WIDTH, HEIGHT = 1920, 462
MAX_FRAME_BYTES = 450_000

CHUNK_SIZE = 512
CHUNK_HEADER = 16
CHUNK_DATA = CHUNK_SIZE - CHUNK_HEADER
USB_WRITE_SIZE = 4096


class LcdError(Exception):
    pass


class TrofeoLcd:
    def __init__(self) -> None:
        backend = libusb_package.get_libusb1_backend()
        dev = None
        for pid in PRODUCT_IDS:
            dev = usb.core.find(idVendor=VENDOR_ID, idProduct=pid, backend=backend)
            if dev is not None:
                self.cmd = PRODUCT_IDS[pid]
                self.pad = 4 if pid == 0x5408 else 1
                break
        if dev is None:
            raise LcdError("Trofeo LCD (0416:5408) not found")
        self.dev = dev
        try:
            self._initialize()
        except Exception:
            # __init__ failures never reach the dashboard's lcd.close().
            usb.util.dispose_resources(dev)
            raise

    def _initialize(self) -> None:
        dev = self.dev
        try:
            dev.set_configuration()
        except usb.core.USBError:
            pass
        cfg = dev.get_active_configuration()
        self.ep_out = self.ep_in = None
        for intf in cfg:
            outs = [e for e in intf if usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK
                    and usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT]
            ins = [e for e in intf if usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK
                   and usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN]
            if outs and ins:
                self.intf = intf.bInterfaceNumber
                self.ep_out, self.ep_in = outs[0].bEndpointAddress, ins[0].bEndpointAddress
        if self.ep_out is None:
            raise LcdError("no bulk OUT/IN endpoint pair")
        usb.util.claim_interface(dev, self.intf)
        self.handshake()

    def handshake(self) -> bytes:
        payload = bytearray(16 + 2032)
        payload[:16] = bytes([0x02, 0xFF, 0, 0, 0, 0, 0, 0, 0x01, 0, 0, 0, 0, 0, 0, 0])
        self.dev.write(self.ep_out, payload, timeout=1000)
        resp = bytes(self.dev.read(self.ep_in, 512, timeout=1000))
        if len(resp) < 37 or resp[0] != 3 or resp[1] != 0xFF or resp[8] != 1:
            raise LcdError(f"bad handshake: {resp[:40].hex()}")
        return resp

    def _chunks(self, payload: bytes) -> bytes:
        total = len(payload)
        n = total // CHUNK_DATA + 1
        buf = bytearray(n * CHUNK_SIZE)
        for i in range(n):
            off = i * CHUNK_SIZE
            size = total % CHUNK_DATA if i == n - 1 else CHUNK_DATA
            buf[off:off + 13] = struct.pack("<BBIHBHH", 0x01, 0xFF, total, size, self.cmd, n, i)
            src = i * CHUNK_DATA
            buf[off + CHUNK_HEADER:off + CHUNK_HEADER + size] = payload[src:src + size]
        padded = -(-n // self.pad) * self.pad
        buf.extend(bytes((padded - n) * CHUNK_SIZE))
        return bytes(buf)

    def send_jpeg(self, jpeg: bytes) -> None:
        if len(jpeg) > MAX_FRAME_BYTES:
            raise LcdError(f"frame too large: {len(jpeg)}")
        frame = self._chunks(jpeg)
        for pos in range(0, len(frame), USB_WRITE_SIZE):
            self.dev.write(self.ep_out, frame[pos:pos + USB_WRITE_SIZE], timeout=5000)
        self.dev.read(self.ep_in, 512, timeout=1000)

    def send_image(self, img: Image.Image, quality: int = 90, rotate_180: bool = False) -> None:
        if rotate_180:
            img = img.rotate(180)
        while True:
            bio = io.BytesIO()
            img.convert("RGB").save(bio, "JPEG", quality=quality, subsampling=0)
            data = bio.getvalue()
            if len(data) <= MAX_FRAME_BYTES or quality <= 20:
                break
            quality -= 12
        self.send_jpeg(data)

    def close(self) -> None:
        try:
            usb.util.release_interface(self.dev, self.intf)
        finally:
            # Releasing a disconnected interface can fail; still drop its handle.
            usb.util.dispose_resources(self.dev)
