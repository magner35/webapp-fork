#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Идентификация ПР200 по ОВЕН-протоколу (работает в ЛЮБОМ состоянии прибора, программа может быть запущена).

    python identify_pr200.py COM41                # опрос адреса 16 на 9600
    python identify_pr200.py COM41 16 9600        # явно адрес и скорость
    python identify_pr200.py COM41 --expect 220V  # проверка варианта питания, код возврата 0/1
    python identify_pr200.py COM41 --json         # машинный вывод

Ответ dev приходит побайтово РАЗВЁРНУТЫМ: "ACA002RP" -> PR200ACA.
PR200ACA = питание 220 V AC, PR200DCA = питание 24 V DC (совпадает с LoaderDeviceVersion 25/24 репликатора).

Протокол: '#' + OWEN-кодировка (ниббл -> символ 'G'..'V', т.е. +71) + '\r'.
Тело запроса: [адрес][(режим<<4)|длина][hash_hi][hash_lo][данные][индекс?][CRC16 BE].
ВАЖНО: READ = режим 1 (байт 0x10 при пустых данных), WRITE = 0. Отправка 0x00 вместо 0x10
превращает чтение в запись — прибор отвечает n.Err 50/53. CRC: poly 0x8F57, MSB-first.
Хэш имени: буква -> 2*(c-'A'+10), цифра -> 2*n, '_'->74, '-'->72, ' '->78, '.' -> +1 к предыдущему;
свертка Hash(arr[0]) -> Hash(arr[1]) -> Hash(arr[2]) -> Hash(arr[3]), Hash = 7 шагов CRC.
"""
import argparse
import json
import sys
import time

import serial

# ---------- протокол ОВЕН (порт TransportLevel.OwenProtocol) ----------

def _crc_step(value: int, crc: int, nbit: int = 8) -> int:
    crc &= 0xFFFF
    for _ in range(nbit):
        if ((value ^ (crc >> 8)) & 0x80) == 0x80:
            crc = ((crc << 1) ^ 0x8F57) & 0xFFFF
        else:
            crc = (crc << 1) & 0xFFFF
        value = (value << 1) & 0xFF
    return crc

def get_crc(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = _crc_step(b, crc)
    return crc

def owen_encode(data: bytes) -> bytes:
    out = bytearray()
    for b in data:
        out.append(((b >> 4) & 0xF) + 71)
        out.append((b & 0xF) + 71)
    return bytes(out)

_TBL = {71 + n: n for n in range(16)}

def owen_decode(data: bytes, offset: int = 0):
    out = bytearray()
    i = offset
    while i < len(data) - 1:
        if data[i] not in _TBL or data[i + 1] not in _TBL:
            return None
        out.append((_TBL[data[i]] << 4) | _TBL[data[i + 1]])
        i += 2
    return bytes(out)

def owen_hash(name: str) -> int:
    arr = [78, 78, 78, 78, 0]
    up = name.upper()
    j = 0
    for b, c in enumerate(up):
        if j > 4:
            break
        if c == '.' and b > 0:
            arr[j - 1] += 1
        elif c == ' ':
            arr[j] = 78; j += 1
        elif c == '_':
            arr[j] = 74; j += 1
        elif c == '-':
            arr[j] = 72; j += 1
        elif c.isalpha() and c.isascii():
            arr[j] = 2 * (ord(c) - 65 + 10); j += 1
        elif c.isdigit():
            arr[j] = 2 * (ord(c) - 48); j += 1
    crc = 0
    for i in (0, 1, 2, 3):
        crc = _crc_step((arr[i] << 1) & 0xFF, crc, nbit=7)
    return crc

N_ERR_HASH = owen_hash('n.Err')

def build_read(addr: int, name: str, index=None):
    h = owen_hash(name)
    has_index = index is not None
    body = bytearray([addr, (1 << 4) & 0xFF, (h >> 8) & 0xFF, h & 0xFF])
    if has_index:
        body.append((index >> 8) & 0xFF)
        body.append(index & 0xFF)
        body[1] |= 2
    crc = get_crc(bytes(body))
    body.append((crc >> 8) & 0xFF)
    body.append(crc & 0xFF)
    return b'#' + owen_encode(bytes(body)) + b'\r', h

def parse_response(raw: bytes, hash_param: int, has_index=False):
    if not raw or raw[0] != 0x23:
        return None, 'нет ответа'
    dec = owen_decode(raw, 1)
    if dec is None:
        return None, 'неверная OWEN-кодировка ответа'
    if get_crc(dec[:-2]) != ((dec[-2] << 8) | dec[-1]):
        return None, 'CRC ответа не сошёлся'
    h = (dec[2] << 8) | dec[3]
    ln = dec[1] & 0xF
    if h != hash_param:
        if h == N_ERR_HASH:
            return None, 'ошибка прибора: код %d' % dec[4]
        return None, 'чужой хэш в ответе'
    payload = dec[4:4 + ln]
    if has_index:
        payload = payload[:-2]
    return payload, None

def transmite(s, data, end=13, timeout=0.8):
    s.reset_input_buffer()
    s.write(data)
    t0 = time.time()
    buf = bytearray()
    while time.time() - t0 < timeout:
        n = s.in_waiting
        if n:
            buf += s.read(n)
            if buf and buf[-1] == end:
                break
        time.sleep(0.005)
    return bytes(buf)

def read_param(s, addr, name, index=None, attempts=3):
    req, h = build_read(addr, name, index)
    for _ in range(attempts):
        raw = transmite(s, req)
        payload, err = parse_response(raw, h, index is not None)
        if payload is not None:
            return payload, None
        if err and 'нет ответа' not in err:
            return None, err
    return None, 'нет ответа'

# ---------- идентификация ----------

def s16(payload: bytes) -> str:
    return payload.decode('cp1251', errors='replace')

def identify(port: str, addr: int = 16, baud: int = 9600):
    res = {'port': port, 'address': addr, 'baud': baud}
    with serial.Serial(port, baud, bytesize=8, parity='N', stopbits=1,
                       timeout=0.2, write_timeout=1) as s:
        dev, err = read_param(s, addr, 'dev')
        if dev is None:
            res['error'] = err
            return res
        model = s16(dev)[::-1]  # строка приходит развёрнутой
        res['dev_raw'] = s16(dev)
        res['model'] = model
        res['supply'] = {'PR200ACA': '220V AC', 'PR200DCA': '24V DC'}.get(model, '?')
        ver, verr = read_param(s, addr, 'ver')
        if ver is not None:
            res['ver_raw'] = s16(ver)
            res['firmware'] = s16(ver)[::-1]
        cycl, _ = read_param(s, addr, 'cycl')
        if cycl is not None:
            v = int.from_bytes(cycl, 'big')
            res['cycle_ms'] = v / 100.0
        plc, _ = read_param(s, addr, 'plc.l')
        if plc is not None:
            res['program_running'] = plc[0] == 1
    return res

def main():
    ap = argparse.ArgumentParser(description='Идентификация ПР200 по ОВЕН-протоколу')
    ap.add_argument('port', help='COM-порт, например COM41')
    ap.add_argument('address', nargs='?', type=int, default=16)
    ap.add_argument('baud', nargs='?', type=int, default=9600)
    ap.add_argument('--expect', help='ожидаемый вариант: 24V / 220V / PR200DCA / PR200ACA')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args()

    try:
        res = identify(a.port, a.address, a.baud)
    except serial.SerialException as e:
        print('Ошибка порта: %s' % e, file=sys.stderr)
        sys.exit(3)

    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        if 'error' in res:
            print('Прибор не ответил: %s' % res['error'])
            sys.exit(2)
        print('Модель:      %s' % res['model'])
        print('Питание:     %s' % res['supply'])
        print('Прошивка:    %s' % res.get('firmware', '?'))
        print('Цикл:        %.2f мс' % res.get('cycle_ms', 0))
        print('Программа:   %s' % ('запущена' if res.get('program_running') else 'остановлена'))

    if a.expect:
        want = a.expect.upper()
        want = {'24V': 'PR200DCA', '24': 'PR200DCA', '220V': 'PR200ACA', '220': 'PR200ACA'}.get(want, want)
        ok = res.get('model') == want
        if not a.json:
            print('Проверка %s: %s' % (want, 'СОВПАЛО' if ok else 'НЕ СОВПАЛО'))
        sys.exit(0 if ok else 1)

if __name__ == '__main__':
    main()
