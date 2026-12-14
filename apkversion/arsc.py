"""resources.arsc 解析器。

把资源 ID（如 0x7f0f0001）解析成真正的字符串或文件路径，
这样应用名、图标这类「引用类型」的属性才读得出来。
"""

import struct

from .axml import (
    RES_STRING_POOL_TYPE,
    TYPE_DYNAMIC_REFERENCE,
    TYPE_REFERENCE,
    TYPE_STRING,
    StringPool,
    iter_chunks,
)

RES_TABLE_TYPE = 0x0002
RES_TABLE_PACKAGE_TYPE = 0x0200
RES_TABLE_TYPE_TYPE = 0x0201
RES_TABLE_TYPE_SPEC_TYPE = 0x0202
FLAG_COMPLEX = 0x0001


class _Package:
    def __init__(self, buf, pos, header_size, size):
        self.id = struct.unpack_from("<I", buf, pos + 8)[0]
        raw_name = buf[pos + 12:pos + 12 + 256]
        self.name = raw_name.decode("utf-16-le", "replace").rstrip("\x00")
        type_strings_off, _last_type, key_strings_off, _last_key = struct.unpack_from("<IIII", buf, pos + 268)
        self.type_id_offset = 0
        if header_size >= 288 and pos + 288 <= len(buf):
            self.type_id_offset = struct.unpack_from("<I", buf, pos + 284)[0]

        self.type_names = StringPool(buf, pos + type_strings_off) if type_strings_off else None
        self.key_names = StringPool(buf, pos + key_strings_off) if key_strings_off else None
        # (type_id, entry_idx) -> [(config_bytes, data_type, data, is_complex)]
        self.entries = {}

        for ctype, chdr, csize, cpos in iter_chunks(buf, pos + header_size, pos + size):
            if ctype == RES_TABLE_TYPE_TYPE:
                self._read_type(buf, cpos, chdr, csize)

    def _read_type(self, buf, pos, header_size, size):
        type_id = buf[pos + 8]
        entry_count = struct.unpack_from("<I", buf, pos + 12)[0]
        entries_start = struct.unpack_from("<I", buf, pos + 16)[0]
        config_size = struct.unpack_from("<I", buf, pos + 20)[0] if pos + 24 <= len(buf) else 0
        config = bytes(buf[pos + 20:pos + 20 + max(config_size, 28)])

        entries_base = pos + entries_start
        for i in range(entry_count):
            off_pos = pos + header_size + i * 4
            if off_pos + 4 > len(buf):
                break
            entry_off = struct.unpack_from("<I", buf, off_pos)[0]
            if entry_off == 0xFFFFFFFF:
                continue
            entry_pos = entries_base + entry_off
            if entry_pos + 8 > len(buf):
                continue
            entry_size, flags = struct.unpack_from("<HH", buf, entry_pos)
            if flags & FLAG_COMPLEX:
                self.entries.setdefault((type_id, i), []).append((config, 0, 0, True))
                continue
            value_pos = entry_pos + entry_size
            if value_pos + 8 > len(buf):
                continue
            _vsize, _res0, data_type, data = struct.unpack_from("<HBBI", buf, value_pos)
            self.entries.setdefault((type_id, i), []).append((config, data_type, data, False))


class ResTable:
    def __init__(self, buf):
        if len(buf) < 12:
            raise ValueError("resources.arsc 数据过短")
        chunk_type, header_size, size = struct.unpack_from("<HHI", buf, 0)
        if chunk_type != RES_TABLE_TYPE:
            raise ValueError("不是 resources.arsc（chunk=0x%04x）" % chunk_type)

        self._buf = buf
        self.strings = None
        self.packages = {}
        for ctype, chdr, csize, pos in iter_chunks(buf, header_size, size):
            if ctype == RES_STRING_POOL_TYPE:
                self.strings = StringPool(buf, pos)
            elif ctype == RES_TABLE_PACKAGE_TYPE:
                pkg = _Package(buf, pos, chdr, csize)
                self.packages[pkg.id] = pkg

    def _pick(self, candidates):
        """同一资源有多套配置时，优先默认语言、最低密度的那一份。"""

        def score(item):
            config, _dt, _d, _complex = item
            has_locale = 1 if len(config) >= 12 and config[8:12] != b"\x00\x00\x00\x00" else 0
            density = struct.unpack_from("<H", config, 14)[0] if len(config) >= 16 else 0
            return (has_locale, density)

        return min(candidates, key=score)

    def resolve(self, res_id, depth=0):
        """资源 ID -> 字符串 / 文件路径；解析不到返回 None。"""
        if not res_id or depth > 8:
            return None
        pkg_id = (res_id >> 24) & 0xFF
        type_id = (res_id >> 16) & 0xFF
        entry_id = res_id & 0xFFFF

        pkg = self.packages.get(pkg_id)
        if pkg is None:
            return None

        candidates = pkg.entries.get((type_id, entry_id))
        if not candidates and pkg.type_id_offset:
            candidates = pkg.entries.get((type_id - pkg.type_id_offset, entry_id))
        if not candidates:
            return None

        _config, data_type, data, is_complex = self._pick(candidates)
        if is_complex:
            return None
        if data_type == TYPE_STRING:
            return self.strings.get(data) if self.strings else None
        if data_type in (TYPE_REFERENCE, TYPE_DYNAMIC_REFERENCE):
            return self.resolve(data, depth + 1)
        return None

    def type_name(self, res_id):
        pkg = self.packages.get((res_id >> 24) & 0xFF)
        if not pkg or not pkg.type_names:
            return None
        return pkg.type_names.get((res_id >> 16) & 0xFF)