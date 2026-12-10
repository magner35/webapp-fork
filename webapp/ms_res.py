# -*- coding: utf-8 -*-
"""PE/.NET: locate the managed-resources blob and splice a rebuilt blob."""
import struct

def cli_resources_info(exe: bytes):
    """(blob_off, blob_size, size_field_off) managed resources blob + CLI header size field offset."""
    if exe[:2] != b"MZ":
        raise ValueError("not MZ")
    e_lfanew = struct.unpack_from("<I", exe, 0x3C)[0]
    if exe[e_lfanew:e_lfanew+4] != b"PE\x00\x00":
        raise ValueError("not PE")
    coff = e_lfanew + 4
    num_sections = struct.unpack_from("<H", exe, coff + 2)[0]
    opt_size = struct.unpack_from("<H", exe, coff + 16)[0]
    opt = coff + 20
    magic = struct.unpack_from("<H", exe, opt)[0]
    dd_off = opt + (96 if magic == 0x10B else 112)  # data directories start
    cli_rva, cli_size = struct.unpack_from("<II", exe, dd_off + 14 * 8)  # dir 15: CLR header
    # sections
    sec_off = opt + opt_size
    sections = []
    for k in range(num_sections):
        s = sec_off + k * 40
        vsize, rva, rawsize, rawptr = struct.unpack_from("<IIII", exe, s + 8)
        sections.append((rva, vsize, rawptr, rawsize))
    def rva_to_off(rva):
        for rva0, vsize, rawptr, rawsize in sections:
            if rva0 <= rva < rva0 + max(vsize, rawsize):
                return rawptr + (rva - rva0)
        raise ValueError(f"rva {rva:#x} not mapped")
    cli_off = rva_to_off(cli_rva)
    # ECMA-335 II.25.4.5 CLI header: cb(4) ver(2+2) MetaData(8) Flags(4)
    # EntryPtToken(4) => Resources dir at +24
    res_rva, res_size = struct.unpack_from("<II", exe, cli_off + 24)
    blob_off = rva_to_off(res_rva)
    size_field_off = cli_off + 24 + 4
    return blob_off, res_size, size_field_off

def splice_blob(exe: bytearray, new_blob: bytes):
    blob_off, old_size, size_field_off = cli_resources_info(bytes(exe))
    end = blob_off + old_size
    if end > len(exe) and end != len(exe):
        raise ValueError(f"blob is not last in file (end {end} != len {len(exe)}) - unsafe splice")
    exe[blob_off:end] = new_blob
    struct.pack_into("<I", exe, size_field_off, len(new_blob))
