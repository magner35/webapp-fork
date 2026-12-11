#!/usr/bin/env python3
"""
Патчер производственных переменных (_In*) в ReplicationUtilite.exe
(ПР200, контейнеры v1, проекты V2.02.061 — проверен на мастерах 24V DC и 220 V,
карта смещений у них идентична).

Меняет значения переменных внутри FramesStream (пользовательская программа,
Modbus-файл 65520) и пересчитывает все зависимые контрольные суммы:
  1. Fletcher-16 секции логики:      prog[F16_START .. F16_OFF)
  2. PrHandlerCrc (STM32-CRC32):     prog[CRC_START .. size), size = u32 @prog+4
  3. Fletcher-32-комлемент каждого кадра (86-байтные записи)

Формат кадра: [u32 len=82][14B header][64B data][4B BE Fletcher32 complement]
См. Owen.ProgrammableRelay: Frames.MakeFrames, Fletcher32, Generator.Checksum,
CheckSumCrc32.CheckSumStm32, GeneratorDefault.Build / GeneratorSeries200.Build.

Использование:
  python patch_serial.py <source.exe> <out.exe> <серийник> [name=value ...]
  python patch_serial.py <source.exe> <out.exe> --only _InK1=12.5 _InFk6=100 ...

Типы: i=int32, f=float, b=bool (0/1; _IN-Мкуб_or_Л — ед.изм. 0=л/мин, 1=м3/час,
есть только в V2.02.062). Переменные, отсутствующие в выбранной версии проекта,
отклоняются с ошибкой.
"""

import struct
import sys

POLY = 0x04C11DB7
M32 = 0xFFFFFFFF
# Seed кадровых сумм = (LoaderDeviceVersion<<16)|LoaderVersion из ресурсов прибора:
# 24V DC (PR200DCA) = 0x18B004, 220V (PR200ACA) = 0x19B004. В patch_exe seed
# выводится автоматически из самого exe (derive_seed), эти значения — для справки.

# смещения внутри prog (собранный буфер программы из payload-ов кадров)
CRC_FIELD = 8              # позиция PrHandlerCrc (структурная, одинакова у версий)
CRC_START = 12             # CRC считается с офсета _version до size

# Карты версий проекта: смещения проектные, автовариант выбирается самопроверкой
# (Fletcher-16 секции логики обязан сойтись на исходном exe).
#   имя -> (смещение в prog, тип f/i, значение по умолчанию из .owle)
V2_02_061 = {
    "f16_start": 0x164, "f16_off": 0x2843,
    "vars": {
        "_In4mA":              (0x23F4, "f", 2.0),
        "_In20mA":             (0x23F8, "f", 40.0),
        "_InFk1":              (0x2434, "i", 1),
        "_InK1":               (0x2438, "f", 10.0),
        "_InFk2":              (0x243C, "i", 2),
        "_InK2":               (0x2440, "f", 20.0),
        "_InFk3":              (0x2444, "i", 4),
        "_InK3":               (0x2448, "f", 30.0),
        "_InFk4":              (0x244C, "i", 8),
        "_InK4":               (0x2450, "f", 40.0),
        "_InFk5":              (0x2454, "i", 16),
        "_InK5":               (0x2458, "f", 50.0),
        "_InFk6":              (0x245C, "i", 32),
        "_InK6":               (0x2460, "f", 60.0),
        "_InМаксРасход-лмин":  (0x2464, "f", 667.0),
        "_InZn":               (0x2468, "i", 1),
        # bool «Ед.измерения 0 - л/мин, 1 - м3/час»; позиция подтверждена пробой
        # (PROBE2-дифф, см. SKILL.md). Остальные 5 булевых кластера 0x2499-0x249E
        # не включены: поимённая атрибуция не подтверждена.
        "_IN-Мкуб_or_Л":       (0x2498, "b", 0),
    },
}
V2_02_062 = {
    "f16_start": 0x164, "f16_off": 0x29C9,
    "vars": {
        "_InPopK":             (0x2540, "f", 0.999),
        "_In4mA":              (0x2544, "f", 1.0),
        "_In20mA":             (0x2548, "f", 20.0),
        "_InМинРасход":        (0x254C, "f", 0.0),
        "_InМаксРасход":       (0x2550, "f", 20.0),
        "_InFk1":              (0x2584, "i", 12),
        "_InK1":               (0x2588, "f", 47.3),
        "_InFk2":              (0x258C, "i", 24),
        "_InK2":               (0x2590, "f", 47.19),
        "_InFk3":              (0x2594, "i", 53),
        "_InK3":               (0x2598, "f", 47.53),
        "_InFk4":              (0x259C, "i", 99),
        "_InK4":               (0x25A0, "f", 47.8),
        "_InFk5":              (0x25A4, "i", 151),
        "_InK5":               (0x25A8, "f", 47.96),
        "_InFk6":              (0x25AC, "i", 197),
        "_InK6":               (0x25B0, "f", 48.09),
        "_InМаксРасход-лмин":  (0x25B4, "f", 667.0),
        "_InZn":               (0x25B8, "i", 57005),
        # bool «Ед.измерения 0 - л/мин, 1 - м3/час», 1 байт в retain-пуле;
        # в 061 позиция не определена (дефолт 0, невидим среди нулей)
        "_IN-Мкуб_or_Л":       (0x25F4, "b", 1),
    },
}
V2_02_065 = {
    "f16_start": 0x164, "f16_off": 0x3FB9,
    "vars": {
        "_In4mA":              (0x387C, "f", 0.0),
        "_In20mA":             (0x3880, "f", 20.0),
        "_InZn":               (0x3898, "i", 25326),
        "_InFk1":              (0x38A0, "i", 18),
        "_InK1":               (0x38A4, "f", 17.2),
        "_InFk2":              (0x38A8, "i", 34),
        "_InK2":               (0x38AC, "f", 16.89),
        "_InFk3":              (0x38B0, "i", 72),
        "_InK3":               (0x38B4, "f", 16.66),
        "_InFk4":              (0x38B8, "i", 152),
        "_InK4":               (0x38BC, "f", 16.69),
        "_InFk5":              (0x38C0, "i", 219),
        "_InK5":               (0x38C4, "f", 16.76),
        "_InFk6":              (0x38C8, "i", 323),
        "_InK6":               (0x38CC, "f", 16.77),
        # реверсные калибровки К10.РЕВ (порядок в образе НЕ по порядку создания)
        "_InK1Р":              (0x38D0, "f", 17.29),
        "_InFk2Р":             (0x38D4, "i", 33),
        "_InK2Р":              (0x38D8, "f", 17.28),
        "_InFk3Р":             (0x38DC, "i", 70),
        "_InK3Р":              (0x38E0, "f", 17.21),
        "_InFk1Р":             (0x38E4, "i", 17),
        "_InFk4Р":             (0x38E8, "i", 148),
        "_InK4Р":              (0x38EC, "f", 17.21),
        "_InFk5Р":             (0x38F0, "i", 210),
        "_InK5Р":              (0x38F4, "f", 17.21),
        "_InFk6Р":             (0x38F8, "i", 305),
        "_InK6Р":              (0x38FC, "f", 17.24),
        "_InМаксРасход-лмин":  (0x3900, "f", 333.0),
        # нулевые базовые точки 7..10: пары (Fk,N K,N), Fk8 МЕЖДУ K7 и K8 (PROBE 16:35)
        "_InFk7":              (0x3904, "i", 0),
        "_InK7":               (0x3908, "f", 0.0),
        "_InFk8":              (0x390C, "i", 0),
        "_InK8":               (0x3910, "f", 0.0),
        "_InFk9":              (0x3914, "i", 0),
        "_InK9":               (0x3918, "f", 0.0),
        "_InFk10":             (0x391C, "i", 0),
        "_InK10":              (0x3920, "f", 0.0),
        "_InFk7Р":             (0x3924, "i", 0),
        "_InK7Р":              (0x3928, "f", 0.0),
        "_InFk8Р":             (0x392C, "i", 0),
        "_InK8Р":              (0x3930, "f", 0.0),
        "_InFk9Р":             (0x3934, "i", 0),
        "_InK9Р":              (0x3938, "f", 0.0),
        "_InFk10Р":            (0x393C, "i", 0),
        "_InK10Р":             (0x3940, "f", 0.0),
        "_In-Мкуб_or_Л":       (0x3980, "b", 1),
        # production-переменные с префиксом In_ БЕЗ ведущего подчёркивания (тот же retain-пул).
        # Порядок создания внутри макроса = порядок в пуле (подтверждено трио Доза/Упреждение/Поправка
        # и якорем In_Длительность_НИ=50 перед Zn). Пары 1.0/1.0 (Объем/Масса) различаются порядком.
        "In_Упреждение":       (0x386C, "f", 0.99),
        "In_Поправка":         (0x3870, "f", -0.0001),
        "InPopK":              (0x3874, "f", 0.999),
        "In_НИ_Объем":         (0x388C, "f", 1.0),
        "In_НИ_Масса":         (0x3890, "f", 1.0),
        "In_Длительность_НИ":  (0x3894, "i", 50),
    },
}
# ранняя сборка 065 до фикса _InFk8 (retain=False -> вне образа), prog 38648
V2_02_065_preFk8 = {
    "f16_start": 0x164, "f16_off": 0x3FA1,
    "vars": {
        "_In4mA":              (0x386C, "f", 0.0),
        "_In20mA":             (0x3870, "f", 20.0),
        "_InZn":               (0x3888, "i", 25326),
        "_InFk1":              (0x3890, "i", 18),
        "_InK1":               (0x3894, "f", 17.2),
        "_InFk2":              (0x3898, "i", 34),
        "_InK2":               (0x389C, "f", 16.89),
        "_InFk3":              (0x38A0, "i", 72),
        "_InK3":               (0x38A4, "f", 16.66),
        "_InFk4":              (0x38A8, "i", 152),
        "_InK4":               (0x38AC, "f", 16.69),
        "_InFk5":              (0x38B0, "i", 219),
        "_InK5":               (0x38B4, "f", 16.76),
        "_InFk6":              (0x38B8, "i", 323),
        "_InK6":               (0x38BC, "f", 16.77),
        "_InK1Р":              (0x38C0, "f", 17.29),
        "_InFk2Р":             (0x38C4, "i", 33),
        "_InK2Р":              (0x38C8, "f", 17.28),
        "_InFk3Р":             (0x38CC, "i", 70),
        "_InK3Р":              (0x38D0, "f", 17.21),
        "_InFk1Р":             (0x38D4, "i", 17),
        "_InFk4Р":             (0x38D8, "i", 148),
        "_InK4Р":              (0x38DC, "f", 17.21),
        "_InFk5Р":             (0x38E0, "i", 210),
        "_InK5Р":              (0x38E4, "f", 17.21),
        "_InFk6Р":             (0x38E8, "i", 305),
        "_InK6Р":              (0x38EC, "f", 17.24),
        "_InМаксРасход-лмин":  (0x38F0, "f", 333.0),
        "_InFk7":              (0x38F4, "i", 0),
        "_InK7":               (0x38F8, "f", 0.0),
        "_InK8":               (0x38FC, "f", 0.0),
        "_InFk9":              (0x3900, "i", 0),
        "_InK9":               (0x3904, "f", 0.0),
        "_InFk10":             (0x3908, "i", 0),
        "_InK10":              (0x390C, "f", 0.0),
        "_InFk7Р":             (0x3910, "i", 0),
        "_InK7Р":              (0x3914, "f", 0.0),
        "_InFk8Р":             (0x3918, "i", 0),
        "_InK8Р":              (0x391C, "f", 0.0),
        "_InFk9Р":             (0x3920, "i", 0),
        "_InK9Р":              (0x3924, "f", 0.0),
        "_InFk10Р":            (0x3928, "i", 0),
        "_InK10Р":             (0x392C, "f", 0.0),
        "_In-Мкуб_or_Л":       (0x396C, "b", 1),
        # _InFk8 (retain=False) В ОБРАЗЕ ОТСУТСТВУЕТ
    },
}
# V2.02.064 «НИ.ОБ.К10» (10 точек, без реверса). Карта снята диффом двух мастеров
# (заводской серийник 260335 vs пробный 260286 с K=11.1..101.1/Fk=111..1010).
# Порядок: Fk1..Fk6/K1..K6 парами, МаксРасход-лмин, Fk7..Fk10, K7..K10, Zn.
# 4mA/20mA = 0x3120/0x3124 (по образцу 062; на приборе не проверено).
V2_02_064 = {
    "f16_start": 0x164, "f16_off": 0x3762,
    "vars": {
        "_In4mA":  (0x3120, "f", 1.0),
        "_In20mA": (0x3124, "f", 20.0),
        "_InFk1":  (0x3170, "i", 111), "_InK1": (0x3174, "f", 11.1),
        "_InFk2":  (0x3178, "i", 222), "_InK2": (0x317c, "f", 22.2),
        "_InFk3":  (0x3180, "i", 333), "_InK3": (0x3184, "f", 33.3),
        "_InFk4":  (0x3188, "i", 444), "_InK4": (0x318c, "f", 44.4),
        "_InFk5":  (0x3190, "i", 555), "_InK5": (0x3194, "f", 55.5),
        "_InFk6":  (0x3198, "i", 666), "_InK6": (0x319c, "f", 66.6),
        "_InМаксРасход-лмин": (0x31a0, "f", 333.0),
        "_InFk7":  (0x31a4, "i", 777), "_InK7": (0x31b4, "f", 77.7),
        "_InFk8":  (0x31a8, "i", 888), "_InK8": (0x31b8, "f", 88.8),
        "_InFk9":  (0x31ac, "i", 999), "_InK9": (0x31bc, "f", 99.9),
        "_InFk10": (0x31b0, "i", 1010), "_InK10": (0x31c0, "f", 101.1),
        "_InZn":   (0x31c4, "i", 260286),
        "_In-Мкуб_or_Л": (0x3200, "b", 1),  # 0=л/мин, 1=м3/час; снято зондом ReplicationUtilite_lmin
    },
}
VERSIONS = {"V2.02.064": V2_02_064, "V2.02.061": V2_02_061, "V2.02.062": V2_02_062, "V2.02.065": V2_02_065, "V2.02.065-preFk8": V2_02_065_preFk8}

FRAME0_SIG = bytes.fromhex("520000000801000002000000")  # len 0x52, L=8, T=1, addr 0x20000


def fletcher32(checksum, data):
    i, n = 0, len(data)
    while i < n:
        b0 = data[i]
        b1 = 0 if i == n - 1 else data[i + 1]
        s1 = checksum & 0xFFFF
        s2 = (checksum >> 16) & 0xFFFF
        s1 = (s1 + (b1 << 8 | b0)) & 0xFFFF
        s2 = (s2 + s1) & 0xFFFF
        checksum = s1 | (s2 << 16)
        i += 2
    return checksum


def fletcher32_complement(x):
    s1 = x & 0xFFFF
    s2 = (x >> 16) & 0xFFFF
    c = (-(s1 + s2)) & 0xFFFF
    return ((c & 0xFF) << 24) | ((c & 0xFF00) << 8) | ((s2 & 0xFF) << 8) | ((s2 >> 8) & 0xFF)


def _fletcher_words(data):
    n = len(data)
    for i in range(0, n, 2):
        yield data[i] | (data[i + 1] << 8 if i + 1 < n else 0)


def derive_seed(fs):
    """Вывести seed кадровых сумм из первого кадра: развернуть complement
    и Fletcher-32 назад через данные и заголовок. Кросс-проверяется всеми кадрами."""
    ln = struct.unpack_from("<I", fs, 0)[0]
    if ln < 18:
        raise SystemExit("ОШИБКА: первый кадр повреждён")
    stored = int.from_bytes(fs[4 + ln - 4:4 + ln], "big")
    c = ((stored >> 24) & 0xFF) | (((stored >> 16) & 0xFF) << 8)
    s2 = ((stored >> 8) & 0xFF) | ((stored & 0xFF) << 8)
    s1 = (0 - c - s2) & 0xFFFF
    for w in reversed(list(_fletcher_words(fs[4:18])) + list(_fletcher_words(fs[18:4 + ln - 4]))):
        s2 = (s2 - s1) & 0xFFFF
        s1 = (s1 - w) & 0xFFFF
    return s1 | (s2 << 16)


def fletcher16(data):
    b = b2 = 0
    for x in data:
        b = (b + x) & 0xFF
        b2 = (b2 + b) & 0xFF
    return b | (b2 << 8)


def crc_stm(data, init):
    r = init & M32
    for i in range(0, len(data) - len(data) % 4, 4):
        r ^= struct.unpack_from("<I", data, i)[0]
        for _ in range(32):
            r = ((r << 1) ^ POLY) & M32 if r & 0x80000000 else (r << 1) & M32
    return r


def parse_frames(fs):
    prog = bytearray()
    meta = []
    pos = 0
    while pos + 4 <= len(fs):
        ln = struct.unpack_from("<I", fs, pos)[0]
        if ln < 18 or pos + 4 + ln > len(fs):
            break
        meta.append((pos, len(prog), ln))
        prog += fs[pos + 18:pos + 4 + ln - 4]
        pos += 4 + ln
    return bytes(prog), meta


def patch_frames(fs, prog, meta, seed):
    """Вписать prog обратно в кадры и пересчитать Fletcher-32 каждого кадра."""
    fs = bytearray(fs)
    for fs_off, pay_off, ln in meta:
        data_len = ln - 18
        fs[fs_off + 18:fs_off + 4 + ln - 4] = prog[pay_off:pay_off + data_len]
        header = bytes(fs[fs_off + 4:fs_off + 18])
        data = prog[pay_off:pay_off + data_len]
        c = fletcher32(seed, header)
        c = fletcher32(c, data)
        fs[fs_off + 4 + ln - 4:fs_off + 4 + ln] = struct.pack(">I", fletcher32_complement(c))
    return bytes(fs)


def verify_frames(fs, seed):
    pos = 0
    n = ok = 0
    while pos + 4 <= len(fs):
        ln = struct.unpack_from("<I", fs, pos)[0]
        if ln < 18 or pos + 4 + ln > len(fs):
            break
        header = fs[pos + 4:pos + 18]
        data = fs[pos + 18:pos + 4 + ln - 4]
        stored = struct.unpack_from(">I", fs, pos + 4 + ln - 4)[0]
        c = fletcher32(seed, header)
        c = fletcher32(c, data)
        ok += fletcher32_complement(c) == stored
        n += 1
        pos += 4 + ln
    return n, ok


def read_var(prog, name, var_map):
    off, t, _d = var_map[name]
    if t == "b":
        return prog[off]
    return struct.unpack_from("<f" if t == "f" else "<i", prog, off)[0]


def write_var(prog, name, value, var_map):
    off, t, _d = var_map[name]
    if t == "b":
        v = int(value)
        if v not in (0, 1):
            raise SystemExit(f"{name}: bool принимает только 0 или 1")
        prog[off] = v
    elif t == "f":
        struct.pack_into("<f", prog, off, float(value))
    else:
        struct.pack_into("<i", prog, off, int(value))


def patch_exe(src_path, dst_path, sets):
    exe = bytearray(open(src_path, "rb").read())

    fs_off = exe.find(FRAME0_SIG)
    if fs_off < 0:
        raise SystemExit("FramesStream не найден (сигнатура кадра 0)")
    pos = fs_off
    end = fs_off
    while pos + 4 <= len(exe):
        ln = struct.unpack_from("<I", exe, pos)[0]
        if ln < 18 or pos + 4 + ln > len(exe):
            break
        pos += 4 + ln
        end = pos
    fs = bytes(exe[fs_off:end])

    prog, meta = parse_frames(fs)
    size = struct.unpack_from("<I", prog, 4)[0]

    # seed кадровых сумм выводим из самого exe (зависит от варианта прибора!)
    seed = derive_seed(fs)
    n0, ok0 = verify_frames(fs, seed)
    if ok0 != n0:
        raise SystemExit(f"ОШИБКА: выведенный seed 0x{seed:08X} не подтверждается кадрами ({ok0}/{n0})")

    # выбор версии проекта по самопроверке Fletcher-16 (смещения проектные)
    ver = None
    for vname, v in VERSIONS.items():
        if fletcher16(prog[v["f16_start"]:v["f16_off"]]) == struct.unpack_from("<H", prog, v["f16_off"])[0]:
            ver = v
            break
    if ver is None:
        raise SystemExit("ОШИБКА: ни одна известная версия проекта не подходит (Fletcher-16 не сходится) — снять новые смещения, см. SKILL.md")
    if crc_stm(prog[CRC_START:size], 0xFFFFFFFF) != struct.unpack_from("<I", prog, CRC_FIELD)[0]:
        raise SystemExit("ОШИБКА: PrHandlerCrc не сходится — структура не та")

    var_map = ver["vars"]
    # имена переменных регистронезависимы: у 061/062 булев _IN-Мкуб_or_Л, у 065 — _In-Мкуб_or_Л
    lower_map = {k.lower(): k for k in var_map}
    resolved = {}
    for name, value in sets.items():
        if name in var_map:
            resolved[name] = value
        elif name.lower() in lower_map:
            canon = lower_map[name.lower()]
            resolved[canon] = value
            print(f"  имя {name} -> {canon} (без учёта регистра)")
        else:
            raise SystemExit(f"ОШИБКА: переменная {name} отсутствует в выбранной версии проекта")
    sets = resolved
    print(f"FramesStream @0x{fs_off:X}, кадров: {len(meta)}, prog: {len(prog)} байт, seed: 0x{seed:08X}")
    prog = bytearray(prog)

    for name in sorted(var_map):
        cur = read_var(prog, name, var_map)
        note = ""
        if name in sets:
            note = f"  -> {sets[name]}"
        print(f"  {name:20} = {cur:g}{note}")

    for name, value in sets.items():
        write_var(prog, name, value, var_map)

    # Fletcher-16 секции логики
    f16 = fletcher16(prog[ver["f16_start"]:ver["f16_off"]])
    struct.pack_into("<H", prog, ver["f16_off"], f16)
    # PrHandlerCrc
    crc = crc_stm(prog[CRC_START:size], 0xFFFFFFFF)
    struct.pack_into("<I", prog, CRC_FIELD, crc)
    print(f"fletcher16 = 0x{f16:04X}, PrHandlerCrc = 0x{crc:08X}")

    fs2 = patch_frames(fs, bytes(prog), meta, seed)
    n, ok = verify_frames(fs2, seed)
    print(f"Проверка кадров: {ok}/{n}")
    if ok != n:
        raise SystemExit("ОШИБКА: не все кадры сошлись")

    exe[fs_off:end] = fs2
    open(dst_path, "wb").write(exe)
    print(f"Готово: {dst_path}")


def parse_sets(args):
    """Аргументы: [серийник] и/или name=value. Возвращает dict."""
    known_names = set()
    known_lower = {}
    for v in VERSIONS.values():
        for k in v["vars"]:
            known_names.add(k)
            known_lower.setdefault(k.lower(), k)
    sets = {}
    for a in args:
        if a == "--only":
            continue
        if "=" in a:
            k, v = a.split("=", 1)
            if k not in known_names:
                k2 = known_lower.get(k.lower())
                if k2:
                    k = k2
                else:
                    listing = "\n  ".join(sorted(known_names))
                    raise SystemExit(f"Неизвестная переменная: {k}\nИзвестные:\n  {listing}")
            sets[k] = v
        else:
            sets["_InZn"] = a
    if not sets:
        raise SystemExit("Не задано ни одного значения (серийник или name=value)")
    return sets


if __name__ == "__main__":
    if len(sys.argv) < 4:
        print(__doc__)
        raise SystemExit(1)
    patch_exe(sys.argv[1], sys.argv[2], parse_sets(sys.argv[3:]))
