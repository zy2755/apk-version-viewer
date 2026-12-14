"""安卓二进制 XML（AXML）解析器。

APK 里的 AndroidManifest.xml 是编译后的二进制 XML，不能直接当文本读。
这里用纯标准库按 ResChunk 结构手工解析，产出简单的元素树。
"""

import struct

# ResChunk 类型
RES_STRING_POOL_TYPE = 0x0001
RES_XML_TYPE = 0x0003
RES_XML_START_NAMESPACE_TYPE = 0x0100
RES_XML_END_NAMESPACE_TYPE = 0x0101
RES_XML_START_ELEMENT_TYPE = 0x0102
RES_XML_END_ELEMENT_TYPE = 0x0103
RES_XML_CDATA_TYPE = 0x0104
RES_XML_RESOURCE_MAP_TYPE = 0x0180

# Res_value 数据类型
TYPE_NULL = 0x00
TYPE_REFERENCE = 0x01
TYPE_ATTRIBUTE = 0x02
TYPE_STRING = 0x03
TYPE_FLOAT = 0x04
TYPE_DIMENSION = 0x05
TYPE_FRACTION = 0x06
TYPE_DYNAMIC_REFERENCE = 0x07
TYPE_INT_DEC = 0x10
TYPE_INT_HEX = 0x11
TYPE_INT_BOOLEAN = 0x12

# 常见的 android: 属性资源 ID，用于属性名被混淆时兜底
ANDROID_ATTR_NAMES = {
    0x01010001: "label",
    0x01010002: "icon",
    0x01010003: "name",
    0x0101020C: "minSdkVersion",
    0x0101021B: "versionCode",
    0x0101021C: "versionName",
    0x01010270: "targetSdkVersion",
    0x01010274: "installLocation",
    0x010102B0: "usesCleartextTraffic",
    0x0101038E: "debuggable",
    0x01010572: "compileSdkVersion",
    0x01010573: "compileSdkVersionCodename",
    0x0101057B: "extractNativeLibs",
    0x01010584: "roundIcon",
    0x01010585: "isSplitRequired",
}


def iter_chunks(buf, start, end):
    """按 ResChunk 头部长度依次遍历同级 chunk。"""
    pos = start
    limit = min(end, len(buf))
    while pos + 8 <= limit:
        chunk_type, header_size, size = struct.unpack_from("<HHI", buf, pos)
        if size < 8 or pos + size > len(buf):
            return
        yield chunk_type, header_size, size, pos
        pos += size


class StringPool:
    """ResStringPool：AXML / resources.arsc 共用的字符串池。"""

    def __init__(self, buf, start):
        (_, header_size, _size, count, _style_count,
         flags, strings_start, _styles_start) = struct.unpack_from("<HHIIIIII", buf, start)
        self._buf = buf
        self._count = count
        self._offsets = struct.unpack_from("<%dI" % count, buf, start + header_size) if count else ()
        self._base = start + strings_start
        self._utf8 = bool(flags & 0x100)
        self._cache = {}

    def __len__(self):
        return self._count

    def get(self, index):
        if index is None or index < 0 or index >= self._count:
            return None
        if index in self._cache:
            return self._cache[index]
        text = self._decode(self._base + self._offsets[index])
        self._cache[index] = text
        return text

    def _decode(self, off):
        buf = self._buf
        try:
            if self._utf8:
                # 先是 UTF-16 字符数（1~2 字节），再是 UTF-8 字节数（1~2 字节），跳过两者
                off += 2 if buf[off] & 0x80 else 1
                off += 2 if buf[off] & 0x80 else 1
                end = buf.index(b"\x00", off)
                return buf[off:end].decode("utf-8", "replace")
            length = struct.unpack_from("<H", buf, off)[0]
            off += 2
            if length & 0x8000:
                length = ((length & 0x7FFF) << 16) | struct.unpack_from("<H", buf, off)[0]
                off += 2
            return buf[off:off + length * 2].decode("utf-16-le", "replace")
        except (IndexError, ValueError, struct.error):
            return None


class AttrValue:
    """一条属性的取值（对应 Res_value）。"""

    __slots__ = ("type", "data", "string")

    def __init__(self, type_, data, string=None):
        self.type = type_
        self.data = data
        self.string = string

    @property
    def is_reference(self):
        return self.type in (TYPE_REFERENCE, TYPE_DYNAMIC_REFERENCE)

    @property
    def as_int(self):
        if self.type in (TYPE_INT_DEC, TYPE_INT_HEX, TYPE_INT_BOOLEAN):
            return self.data
        return None

    def __repr__(self):
        return "AttrValue(type=0x%02x, data=0x%08x, string=%r)" % (self.type, self.data, self.string)


class Element:
    """AXML 元素节点。"""

    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag):
        self.tag = tag
        self.attrs = {}
        self.children = []

    def get(self, *names):
        for name in names:
            if name in self.attrs:
                return self.attrs[name]
        return None

    def find(self, tag):
        for child in self.children:
            if child.tag == tag:
                return child
        return None

    def find_all(self, tag):
        return [c for c in self.children if c.tag == tag]

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()

    def __repr__(self):
        return "<Element %s attrs=%d children=%d>" % (self.tag, len(self.attrs), len(self.children))


def _read_element(buf, pos, header_size, pool, res_map):
    (ns_idx, name_idx, attr_start, attr_size,
     attr_count, _id_idx, _class_idx, _style_idx) = struct.unpack_from("<IIHHHHHH", buf, pos + header_size)

    element = Element(pool.get(name_idx) or "")
    if not attr_size:
        attr_size = 20

    for i in range(attr_count):
        off = pos + header_size + attr_start + i * attr_size
        ns, name_i, raw_i, _vsize, _res0, vtype, vdata = struct.unpack_from("<IIIHBBI", buf, off)

        name = pool.get(name_i)
        if not name and name_i < len(res_map):
            name = ANDROID_ATTR_NAMES.get(res_map[name_i], "attr_0x%08x" % res_map[name_i])
        if not name:
            continue
        if ns == 0xFFFFFFFF or not pool.get(ns):
            ns = None

        string = None
        if vtype == TYPE_STRING:
            string = pool.get(vdata)
        elif raw_i != 0xFFFFFFFF:
            string = pool.get(raw_i)

        element.attrs[name] = AttrValue(vtype, vdata, string)

    return element


def parse(buf):
    """解析 AXML 字节串，返回根 Element。"""
    if len(buf) < 8:
        raise ValueError("XML 数据过短")
    chunk_type, header_size, size = struct.unpack_from("<HHI", buf, 0)
    if chunk_type != RES_XML_TYPE:
        raise ValueError("不是二进制 XML（chunk=0x%04x）" % chunk_type)

    pool = None
    res_map = ()
    root = None
    stack = []

    for ctype, chdr, csize, pos in iter_chunks(buf, header_size, size):
        if ctype == RES_STRING_POOL_TYPE:
            pool = StringPool(buf, pos)
        elif ctype == RES_XML_RESOURCE_MAP_TYPE:
            count = (csize - chdr) // 4
            res_map = struct.unpack_from("<%dI" % count, buf, pos + chdr) if count else ()
        elif ctype == RES_XML_START_ELEMENT_TYPE:
            if pool is None:
                raise ValueError("XML 缺少字符串池")
            element = _read_element(buf, pos, chdr, pool, res_map)
            if stack:
                stack[-1].children.append(element)
            elif root is None:
                root = element
            stack.append(element)
        elif ctype == RES_XML_END_ELEMENT_TYPE:
            if stack:
                stack.pop()

    if root is None:
        raise ValueError("XML 中没有元素")
    return root