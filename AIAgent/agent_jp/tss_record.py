#!/usr/bin/env python3
"""
Twinkle Star Sprites  対戦記録（tss_p2_agent.py --record で書く）

1 フレームごとに、MAME から届いた RAM（$100000-$10FFFF の 64KB）・68000 のレジスタ・
AI が返した入力を残す。RAM には両方の自機・全物体・ゲージ・パッドの入力（1P $10FD96 / 2P $10FD9C）
などすべてが入っているので、あとから何でも取り出せる。

ファイルの形式（*.tssrec）:
    1 行目: b"TSSREC2\\n"（2026-12-08 より前の記録は b"TSSREC1\\n"。flags の 4 がないだけで、同じように読める）
    2 行目: JSON 1 行（mode, p1_cpu, 開始時刻など）
    以後、フレームごとに:
        <I frame> <I bits> <B flags>          flags: 1 = レジスタあり, 2 = RAM あり, 4 = ゲームの処理の回数あり
        [<18I regs>]                          flags & 1
        [<I n> <n バイト>]                    flags & 2。前のフレームの RAM との XOR を zlib で縮めたもの
                                              （そのファイルで最初の RAM は 0 との XOR = そのまま）
        [<I ticks>]                           flags & 4。Lua が数えたゲームの処理の回数（通算。999.98 秒を超えても増える。
                                              tss_p2_agent.lua の TICK.n）
    数値はリトルエンディアン。

読み方:
    from tss_record import read_records
    for r in read_records("rec/20261123_150000.tssrec"):
        r.frame, r.bits, r.regs, r.ram     # ram は 64KB の bytes（届いていないフレームは None）
        r.ticks                            # ゲームの処理の回数（Lua の TICK.n。古い記録や、届いていないフレームは None）

    python3 tss_record.py rec/*.tssrec     # 中身の要約を表示
"""
import json
import struct
import sys
import time
import zlib
from dataclasses import dataclass
from typing import Iterator, Optional, Tuple

MAGIC = b"TSSREC2\n"
MAGICS = (b"TSSREC1\n", MAGIC)        # 読める形式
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
            self.f.flush()            # 途中で止められても（Ctrl+C、窓を閉じるなど）、ここまでの記録が残るように

    def close(self):
        self.f.close()


class TextLog:
    """--record のフォルダに書く、文字のファイル（agent_log_*.txt・start_survey_*.jsonl）。MAME の接続を待つ間は閉じておき
    （rest）、次に書くときに続きから開き直す。アップロードされたログが空（0 バイト）のことがあったため（2026-12-26）。
    書いている途中のファイルは、Windows のフォルダの一覧では大きさが 0 のままのことがあり、git が空のファイルとして追加したと
    考えられる（Windows では確かめていない）"""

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
        """閉じる。次の write で、続きから開き直す"""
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
                    return            # 書きかけで終わったファイル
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
