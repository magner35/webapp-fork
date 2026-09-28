#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Конвертер варианта питания репликатора ПР200: 220V <-> 24V.

Основано на реверсе: prog (пользовательская программа) у мастеров одного проекта
ИДЕНТИЧЕН для 220V и 24V; отличаются только кадровые суммы Fletcher32
(seed = (LoaderDeviceVersion<<16)|LoaderVersion: 220V/PR200ACA=0x19B004,
24V/PR200DCA=0x18B004) и служебные ресурсы утилиты (DeviceName, DevTagValue,
LoaderDeviceVersion, Parameters/AdditionalFiles со строками модели).

Этот конвертер пересчитывает кадровые суммы под другой seed. Ресурсы утилиты
НЕ трогаются: в обычном silent-пути (прошивка прибора с совпадающей версией
V2.80) они не сравниваются с прибором и не пишутся в него (FirmwareStream
льётся только при несовпадении версии). Ограничение: конвертированный exe
нельзя использовать для приборов с чужой версией прошивки.

    python convert_supply.py <src.exe> <out.exe> 24V|220V [проверка-фреймов]
"""
import struct
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import patch_serial as ps

SEEDS = {"24V": 0x0018B004, "220V": 0x0019B004}


def extract_fs(data):
    fs_off = data.find(ps.FRAME0_SIG)
    if fs_off < 0:
        raise SystemExit("FramesStream не найден")
    pos = end = fs_off
    while pos + 4 <= len(data):
        ln = struct.unpack_from("<I", data, pos)[0]
        if ln < 18 or pos + 4 + ln > len(data):
            break
        pos += 4 + ln
        end = pos
    return fs_off, end, bytes(data[fs_off:end])


def convert(src, dst, target):
    if target not in SEEDS:
        raise SystemExit("цель должна быть 24V или 220V")
    seed_new = SEEDS[target]
    exe = bytearray(open(src, "rb").read())
    fs_off, end, fs = extract_fs(exe)

    seed_cur = ps.derive_seed(fs)
    n, ok = ps.verify_frames(fs, seed_cur)
    if ok != n:
        raise SystemExit(f"исходный exe битый: кадры {ok}/{n}")
    if seed_cur == seed_new:
        print(f"исходник уже {target} (seed 0x{seed_cur:08X}) — просто копия")
    prog, meta = ps.parse_frames(fs)

    fs2 = ps.patch_frames(fs, bytes(prog), meta, seed_new)
    n2, ok2 = ps.verify_frames(fs2, seed_new)
    if ok2 != n2:
        raise SystemExit(f"ОШИБКА пересчёта: {ok2}/{n2}")
    if len(fs2) != len(fs):
        raise SystemExit("длина кадров изменилась — вставка на место невозможна")

    exe[fs_off:end] = fs2
    open(dst, "wb").write(exe)
    other = "220V" if target == "24V" else "24V"
    print(f"{other} (seed 0x{seed_cur:08X}) -> {target} (seed 0x{seed_new:08X})")
    print(f"FramesStream @0x{fs_off:X}, кадров: {len(meta)}, проверка: {ok2}/{n2}")
    print(f"Готово: {dst}")


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print(__doc__)
        raise SystemExit(1)
    convert(sys.argv[1], sys.argv[2], sys.argv[3])
