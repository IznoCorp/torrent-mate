"""Archives made by the real ``rar`` 7.01, kept as text: the tests read them with the real reader.

Each holds ``Show.S01E02.mkv`` (:data:`E02`) and ``Show.S01E03.mkv`` (:data:`E03`), stored, unless it says otherwise:
no extractor is needed. The commands are those that made them.
"""

from __future__ import annotations

import base64
import struct
import zlib
from typing import Final

#: What the episodes hold; both weigh the same.
E02: Final = b"second" * 100
E03: Final = b"third!" * 100


def _archive(text: str) -> bytes:
    """Read an archive kept as text.

    Args:
        text: It, packed and in base 64.

    Returns:
        Its bytes.
    """
    return zlib.decompress(base64.b64decode(text))


#: ``rar a -m0 -tsm-``.
CRC32: Final = _archive(
    "eNoLSixSlGJnZPj8sOk1NyMrOwMbI2NDQwND+Xvn64pMTDdYWG6wLGlmWu6ieqyBgZE/OCO/XC/YwNDVwEgvN7usODU5Py9llBwl"
    "qUum+fDnIaU+hVlGPqipzxiU+koyMotSFEfJUZK6pGx5WCAzKwsDAL3Y9r4="
)
#: ``rar a -m0 -tsm- -htb``: a BLAKE2 checksum in place of the CRC32.
BLAKE2: Final = _archive(
    "eNoLSixSlGJnZPj8sOk1NyMrOwMbI2NDQwMDn5XCK0cmZuUbLAw3WJY0MzUwMPIHZ+SX6wUbGLoaGOnlZpcpMTGoumeG2Kz71hhk"
    "fMEsqfSz9pxH6tpz8vwdck+VTliadelccWpyfl7KKDlKUpc8xfPyPO7UaQxNnWcWFMmmXTYJZWRhVziVXz2V5f6NNW68Kecci+8I"
    "3HpixlmSkVmUojhKjpLUJWXLwwKZWVkYANYtEdE="
)
#: ``rar a -m0 -tsm- -v700b``, its first volume: E02 whole, E03 begun.
PART_1: Final = _archive(
    "eNoLSixSlGJnZMh9qKHOzcjKzsjGyNjQ0MBQ/t75uiIT0w0WlhssS5qZlruoHmtgYOQPzsgv1ws2MHQ1MNLLzS4rTk3Oz0sZJUdJ"
    "6pLKgQvMFJmEbjJCUt+853dLUFOfMSj1lWRkFqUoDkOy2z1QjZmVhREAEetoZQ=="
)
#: Its second volume.
PART_2: Final = _archive(
    "eNoLSixSlGJnZFh56MgpHkZWdmZGNkbGhoYGhpAtSdqKTFz/mVhusCxpZlKYZeTTwMDIH5yRX64XbGDoamCsl5tdlpFZlKJYMkoO"
    "EClbHhbIzMrCAAAHaKEV"
)
#: ``rar a -m0 -tsm- -ver3``, twice: E02, then « newest » under its name.
VERSIONS: Final = _archive(
    "eNoLSixSlGJnZPj8sOk1NyMrOwMbI2NDQwPDsk3Lk9WYmFlusADRkmam5S6qxxoYGPmDM/LL9YINDF0NjPRys8uYWRgYi1OT8/NS"
    "RslRkrpkNK+9mSITEywFxj69MRtLCsxLLU8tLhklR0nqkrLlYYHMrCwMALErGxM="
)
#: ``rar a -m0 -tsm- -hpsecret``: E02, its list under a password.
LOCKED: Final = _archive(
    "eNoBPgPB/FJhciEaBwEAvUKXWSEEAAABD+hHTGfrDnfM5T+54URO1QTSSt38+H2xMcWoJepOMOWr0QAltWoZwftEuB2UnapSUfRI"
    "i4YUlIDPCWemtEOwYhKWiT3IdmwDZTNV+Mxya7can/70XiTemtpTFlZuGB9lZIuzwwPRH08hDOIwRIpEIao7TLmHT+kgeIPwFa2O"
    "w5hrCfU6XJEoqfL7btTEFkvBnJk7pTbaf3tKBL5GioU0npAXAnKXtJh15kDqqVEq9E9HYeF7bSzCdIoDVV7Gtte2Rfwca46K/eAC"
    "pYxy5O/BTPph3LBBs98uGbnh7NMg5L+oRyCWDd3dC0+88uIxHSSEdaTFDknbj4cx2gaBUKYlF1PCnaFzwVywkUpvIpRGXuWR37Ah"
    "SbWGOSHO2pHTLI1n1jhp0+RDh/PE2A9x7UsF4bySI5bfW+TYFSNbg5I6bt9CG+yroUfqELA32dM/gLr5J2AVlIAiFCogWdKI0r0w"
    "oMXCCB5OjgjECuvii6GcYRVFvs3idaF0ejOnELaiIkqBfFBIQgwCqgdPE6Cm8nwzHQhkSTMtq1jE/bBuYLJKYbJKIS413q665GgY"
    "0E8wB8A2BEO48EkrebCZhukwRdzZ5Y5Bq0uxK4kPJVSW0rDRrlTdilkp8EOnRPnJNM1gUvtWwVx0t+B3gswI1cpu/Cplx8Oo7wG+"
    "zsrNUaMif4MzI3n1w8TvfELf+d7a6/w6Vl0++BVH2JtzvZVjNzAEEKxHFI65ziIS5UHylhXQNsod4w6w6WwfyPsWnrs8lfNuE/nn"
    "j0SeKOqTSau8n2n+vsoGSR8otRPC/oaSQn/mXLCUW5PLv96EQ7Bs3APIvDKZe0IIlv3c4FuEomV1h9dpnaxp2O2uhGwv0eD5VfZG"
    "IKyCjaRSYZKZKiXVaX8fTn0jF4Sw7J39Z8ms6E5kvqPQzap3BRXTsFa7Cz9DpHn6L7oeS7pfJ7ScJFdFNn9/VAhiOOgxGweGzJBO"
    "e3DartyFWHk6nJM5TpyFpBUxLiQQrEiZkMimWfvWwD82ZNVcpOKrKQftu1PhzT22Nx02mwcMTN3HYacbHF3823tGI5HfBUI/XvrJ"
    "cU7qc/IVckolFqtnQ22Z4g=="
)


def rar3(files: list[tuple[str, bytes]], *, end: bool = True, older: str = "") -> bytes:
    """Build an archive of RAR 3, its files stored; ``rar`` 7 makes none.

    Args:
        files: What it holds, in order.
        end: Whether it ends with an end block, which RAR 2 and some packers leave out.
        older: The file of it marked as an older version, which the reader does not list.

    Returns:
        Its bytes.
    """

    def block(kind: int, flags: int, body: bytes = b"", data: bytes = b"") -> bytes:
        """One block: its header, and the data after it."""
        header = struct.pack("<BHH", kind, flags, 7 + len(body)) + body
        return struct.pack("<H", zlib.crc32(header) & 0xFFFF) + header + data

    made = b"Rar!\x1a\x07\x00" + block(0x73, 0, bytes(6))
    for name, content in files:
        facts = struct.pack(
            "<LLBLLBBHL", len(content), len(content), 3, zlib.crc32(content), 0, 29, 0x30, len(name), 0o100644
        )
        made += block(0x74, 0x8800 if name == older else 0x8000, facts + name.encode(), content)
    return made + (block(0x7B, 0x4000) if end else b"")


def damaged_at(archive: bytes, name: str) -> bytes:
    """Damage the header of a file of an archive: one byte of its name.

    Args:
        archive: The archive.
        name: The file.

    Returns:
        The archive, damaged.
    """
    at = archive.index(name.encode())
    return archive[:at] + b"X" + archive[at + 1 :]


def rar5(
    files: list[tuple[str, bytes]],
    *,
    unknown: str = "",
    unproved: str = "",
    unsized: str = "",
    volume: int = 0,
    goes_on: bool = False,
) -> bytes:
    """Build an archive of RAR 5, its files stored, with what ``rar`` does not make on demand.

    Args:
        files: What it holds, in order.
        unknown: The file of it whose block is of a kind the reader does not know.
        unproved: The file of it packed with no checksum.
        unsized: The file of it whose size is said unknown.
        volume: Its number in a set, from 0.
        goes_on: Whether its end announces another volume.

    Returns:
        Its bytes.
    """

    def number(value: int) -> bytes:
        """A number as RAR 5 writes it, seven bits a byte."""
        made = bytearray()
        while value > 0x7F:
            made.append(value & 0x7F | 0x80)
            value >>= 7
        return bytes([*made, value])

    def block(kind: int, body: bytes, data: bytes | None = None) -> bytes:
        """One block: its header, and the data after it."""
        flags = number(0) if data is None else number(2) + number(len(data))
        header = number(kind) + flags + body
        sized = number(len(header)) + header
        return struct.pack("<L", zlib.crc32(sized)) + sized + (data or b"")

    made = b"Rar!\x1a\x07\x01\x00" + block(1, number(3) + number(volume) if volume else number(int(goes_on)))
    for name, content in files:
        flags = (0 if name == unproved else 4) | (8 if name == unsized else 0)
        checksum = b"" if name == unproved else struct.pack("<L", zlib.crc32(content))
        facts = number(flags) + number(len(content)) + number(0o100644) + checksum + number(0) + number(1)
        made += block(9 if name == unknown else 2, facts + number(len(name)) + name.encode(), content)
    return made + block(5, number(int(goes_on)))
