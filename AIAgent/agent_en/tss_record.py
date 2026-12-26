#!/usr/bin/env python3
"""
Twinkle Star Sprites  match records (written by tss_p2_agent.py --record)

For each frame, keeps the RAM received from MAME ($100000-$10FFFF, 64KB), the 68000 registers
and the input the AI returned. The RAM holds everything (both players, all objects, gauges, pad input
(1P $10FD96 / 2P $10FD9C) and so on), so anything can be extracted later.

File format (*.tssrec):
    line 1: b"TSSREC2\\n" (records before 2026-12-08 have b"TSSREC1\\n": the same without flag 4, read the same way)
    line 2: one JSON line (mode, p1_cpu, start time, etc.)
    then, for each frame:
        <I frame> <I bits> <B flags>          flags: 1 = has registers, 2 = has RAM, 4 = has the logic run count
        [<18I regs>]                          flags & 1
        [<I n> <n bytes>]                     if flags & 2: XOR with the previous frame's RAM, compressed with zlib
                                              (the first RAM in a file is XOR with 0, i.e. as is)
        [<I ticks>]                           flags & 4: the game logic run count counted by the Lua (total; keeps increasing
                                              beyond 999.98 s; TICK.n in tss_p2_agent.lua)
    Numbers are little-endian.

Reading:
    from tss_record import read_records
    for r in read_records("rec/20261123_150000.tssrec"):
        r.frame, r.bits, r.regs, r.ram     # ram is 64KB of bytes (None for frames where it did not arrive)
        r.ticks                            # the game logic run count (TICK.n of the Lua; None in old records or when not sent)

    python3 tss_record.py rec/*.tssrec     # print a summary of the contents
"""
import json
import struct
import sys
import time
import zlib
from dataclasses import dataclass
from typing import Iterator, Optional, Tuple

MAGIC = b"TSSREC2\n"
MAGICS = (b"TSSREC1\n", MAGIC)        # formats that can be read
RAM_SIZE = 0x10000


def _xor(a: bytes, b: bytes) -> bytes:
    return (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(RAM_SIZE, "little")


class RecordWriter:
    def __init__(self, path: str, meta: dict):
        self.f = open(path, "wb")
        self.f.write(MAGIC)
        self.f.write((json.dumps(meta, ensure_ascii=False) + "\n").encode("utf-8"))
        self.prev = bytes(RAM_SIZE)
        self.frames = 0

    def write(self, frame: int, bits: int, regs: Optional[Tuple[int, ...]], ram: Optional[bytes], ticks: Optional[int] = None):
        flags = (1 if regs is not None else 0) | (2 if ram is not None else 0) | (4 if ticks is not None else 0)
        out = [struct.pack("<IIB", frame & 0xFFFFFFFF, bits & 0xFFFFFFFF, flags)]
        if regs is not None:
            out.append(struct.pack("<18I", *[v & 0xFFFFFFFF for v in regs]))
        if ram is not None:
            z = zlib.compress(_xor(ram, self.prev), 1)
            out.append(struct.pack("<I", len(z)))
            out.append(z)
            self.prev = ram
        if ticks is not None:
            out.append(struct.pack("<I", ticks & 0xFFFFFFFF))
        self.f.write(b"".join(out))
        self.frames += 1
        if self.frames % 60 == 0:
            self.f.flush()            # so that the record so far remains even if stopped midway (Ctrl+C, closing the window, etc.)

    def close(self):
        self.f.close()


class TextLog:
    """A text file in the --record folder (agent_log_*.txt, start_survey_*.jsonl). Closed while waiting for MAME to connect (rest) and
    opened again at the next write, to go on where it ended. Some uploaded logs were empty (0 bytes; 2026-12-26). Probably the size of
    a file that is still being written can stay 0 in a Windows folder listing, and git then adds it as an empty file (not checked on
    Windows)"""

    def __init__(self, path: str):
        self.path = path
        self.f = None
        self._open()

    def _open(self):
        self.f = open(self.path, "a", encoding="utf-8", errors="replace")

    def write(self, s: str):
        if self.f is None:
            self._open()
        self.f.write(s)

    def flush(self):
        if self.f is not None:
            self.f.flush()

    def rest(self):
        """Close it. The next write opens it again and goes on where it ended"""
        f, self.f = self.f, None
        if f is not None:
            f.close()


@dataclass
class Record:
    frame: int
    bits: int
    regs: Optional[Tuple[int, ...]]
    ram: Optional[bytes]
    ticks: Optional[int] = None


def read_meta(path: str) -> dict:
    with open(path, "rb") as f:
        if f.readline() not in MAGICS:
            raise ValueError(f"{path}: not a tssrec file")
        return json.loads(f.readline().decode("utf-8"))


def read_records(path: str) -> Iterator[Record]:
    with open(path, "rb") as f:
        if f.readline() not in MAGICS:
            raise ValueError(f"{path}: not a tssrec file")
        f.readline()
        prev = bytes(RAM_SIZE)
        while True:
            h = f.read(9)
            if len(h) < 9:
                return
            frame, bits, flags = struct.unpack("<IIB", h)
            regs = ram = None
            if flags & 1:
                b = f.read(72)
                if len(b) < 72:
                    return
                regs = struct.unpack("<18I", b)
            if flags & 2:
                b = f.read(4)
                if len(b) < 4:
                    return
                n, = struct.unpack("<I", b)
                z = f.read(n)
                if len(z) < n:
                    return            # file ended in the middle of writing
                ram = _xor(zlib.decompress(z), prev)
                prev = ram
            ticks = None
            if flags & 4:
                b = f.read(4)
                if len(b) < 4:
                    return
                ticks, = struct.unpack("<I", b)
            yield Record(frame, bits, regs, ram, ticks)


def new_path(directory: str) -> str:
    import os
    os.makedirs(directory, exist_ok=True)
    base = time.strftime("%Y%m%d_%H%M%S")
    path = os.path.join(directory, base + ".tssrec")
    k = 1
    while os.path.exists(path):
        path = os.path.join(directory, f"{base}_{k}.tssrec")
        k += 1
    return path


def summarize(path: str):
    meta = read_meta(path)
    n = nram = 0
    first = last = None
    for r in read_records(path):
        n += 1
        nram += r.ram is not None
        first = r.frame if first is None else first
        last = r.frame
    print(f"{path}: {meta}  frames={n} (RAM {nram})  frame {first}..{last}")


if __name__ == "__main__":
    for p in sys.argv[1:]:
        summarize(p)
