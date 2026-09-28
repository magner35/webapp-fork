import sys, json, serial.tools.list_ports

def list_ports():
    ports = []
    for p in serial.tools.list_ports.comports():
        ports.append(p.device)
    return ports

def read_reg(port, baud, addr, reg=512, count=1):
    import minimalmodbus, serial
    instr = minimalmodbus.Instrument(port, addr)
    instr.serial.baudrate = baud
    instr.serial.bytesize = 8
    instr.serial.parity = serial.PARITY_NONE
    instr.serial.stopbits = 1
    instr.serial.timeout = 1.5
    try:
        vals = instr.read_registers(reg, count)
        return {"ok": True, "values": vals}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        try: instr.serial.close()
        except: pass

def write_reg(port, baud, addr, reg, value):
    import minimalmodbus, serial
    instr = minimalmodbus.Instrument(port, addr)
    instr.serial.baudrate = baud
    instr.serial.bytesize = 8
    instr.serial.parity = serial.PARITY_NONE
    instr.serial.stopbits = 1
    instr.serial.timeout = 1.5
    try:
        instr.write_register(reg, value)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        try: instr.serial.close()
        except: pass

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "ports":
        print(json.dumps({"ports": list_ports()}))
    elif cmd == "read":
        port, baud, addr = sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
        reg = int(sys.argv[5]) if len(sys.argv) > 5 else 512
        count = int(sys.argv[6]) if len(sys.argv) > 6 else 1
        print(json.dumps(read_reg(port, baud, addr, reg, count)))
    elif cmd == "write":
        port, baud, addr, reg, val = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6])
        print(json.dumps(write_reg(port, baud, addr, reg, val)))
    else:
        print(json.dumps({"error": "unknown command"}))
