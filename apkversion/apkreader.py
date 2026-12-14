"""读取 APK 的版本与应用信息（不依赖 Android SDK）。"""

import hashlib
import os
import struct
import zipfile

from . import axml
from .arsc import ResTable

# APK Signing Block 里的签名方案 ID
SIG_V2_ID = 0x7109871A
SIG_V3_ID = 0xF05368C0
SIG_V31_ID = 0x1B93AD61

_IMAGE_EXT = (".png", ".webp", ".jpg", ".jpeg")


class ApkInfo:
    """一个 APK 的关键信息。"""

    def __init__(self, path):
        self.path = os.path.abspath(path)
        self.file_name = os.path.basename(path)
        self.file_size = 0
        self.package = None
        self.label = None
        self.version_name = None
        self.version_code = None
        self.min_sdk = None
        self.target_sdk = None
        self.compile_sdk = None
        self.main_activity = None
        self.permissions = []
        self.debuggable = False
        self.icon = None          # bytes
        self.icon_ext = "png"
        self.file_md5 = None
        self.file_sha256 = None
        self.cert_sha256 = None
        self.sign_v1 = False
        self.sign_v2 = False
        self.sign_v3 = False
        self.error = None

    @property
    def size_text(self):
        size = float(self.file_size)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024 or unit == "GB":
                return ("%.0f %s" if unit == "B" else "%.2f %s") % (size, unit)
            size /= 1024

    @property
    def signature_text(self):
        parts = [name for name, ok in (("v1", self.sign_v1), ("v2", self.sign_v2), ("v3", self.sign_v3)) if ok]
        return " / ".join(parts) if parts else "未签名"

    def to_dict(self):
        return {
            "path": self.path,
            "file_name": self.file_name,
            "file_size": self.file_size,
            "package": self.package,
            "label": self.label,
            "version_name": self.version_name,
            "version_code": self.version_code,
            "min_sdk": self.min_sdk,
            "target_sdk": self.target_sdk,
            "compile_sdk": self.compile_sdk,
            "main_activity": self.main_activity,
            "permissions": self.permissions,
            "debuggable": self.debuggable,
            "md5": self.file_md5,
            "sha256": self.file_sha256,
            "cert_sha256": self.cert_sha256,
            "signature": self.signature_text,
            "error": self.error,
        }

    def detail_text(self):
        """给「复制信息」用的纯文本简报。"""
        lines = [
            "应用名称：%s" % (self.label or "-"),
            "包名：%s" % (self.package or "-"),
            "版本名：%s" % (self.version_name or "-"),
            "版本号：%s" % (self.version_code if self.version_code is not None else "-"),
            "minSdk / targetSdk：%s / %s" % (self.min_sdk or "-", self.target_sdk or "-"),
            "启动页：%s" % (self.main_activity or "-"),
            "签名：%s" % self.signature_text,
            "文件大小：%s" % self.size_text,
            "SHA-256：%s" % (self.file_sha256 or "-"),
            "路径：%s" % self.path,
        ]
        if self.permissions:
            lines.append("权限（%d）：" % len(self.permissions))
            lines.extend("  - %s" % p for p in self.permissions)
        if self.error:
            lines.insert(0, "⚠ %s" % self.error)
        return "\n".join(lines)


def _value_text(value, table):
    """把属性值转成可读文本，引用类型的值去资源表里查。"""
    if value is None:
        return None
    if value.type == axml.TYPE_STRING:
        return value.string
    if value.is_reference:
        return table.resolve(value.data) if table is not None else None
    if value.as_int is not None:
        return str(value.as_int)
    return value.string


def _as_int(value, table):
    if value is None:
        return None
    if value.as_int is not None:
        return value.as_int
    text = _value_text(value, table)
    try:
        return int(text) if text is not None else None
    except (TypeError, ValueError):
        return None


def _normalize_class(package, name):
    if not name:
        return None
    if name.startswith("."):
        return (package or "") + name
    if "." not in name and package:
        return package + "." + name
    return name


def _load_icon(zf, names, icon_path):
    """取应用图标：能直接拿到位图就用，自适应/矢量图标则找最大尺寸的启动图标。"""
    if icon_path and icon_path.lower().endswith(_IMAGE_EXT) and icon_path in names:
        return zf.read(icon_path), os.path.splitext(icon_path)[1].lstrip(".").lower()

    candidates = [
        n for n in names
        if n.startswith("res/") and n.lower().endswith(_IMAGE_EXT) and "launcher" in n.lower()
    ]
    if not candidates:
        candidates = [n for n in names if n.startswith("res/") and n.lower().endswith(_IMAGE_EXT)]
    if not candidates:
        return None, "png"

    best = max(candidates, key=lambda n: zf.getinfo(n).file_size)
    return zf.read(best), os.path.splitext(best)[1].lstrip(".").lower()


def _file_hashes(path):
    md5 = hashlib.md5()
    sha256 = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            md5.update(block)
            sha256.update(block)
    return md5.hexdigest(), sha256.hexdigest()


def _tlv(buf, off):
    """读一个 DER/BER TLV，返回 (tag, 内容起点, 内容长度)。"""
    tag = buf[off]
    off += 1
    length = buf[off]
    off += 1
    if length & 0x80:
        count = length & 0x7F
        length = int.from_bytes(buf[off:off + count], "big")
        off += count
    return tag, off, length


def _first_certificate(der):
    """从 PKCS#7 的 DER 里取出第一张证书（用来算指纹）。"""
    try:
        tag, off, length = _tlv(der, 0)
        if tag != 0x30:
            return None
        end = off + length
        # ContentInfo: { OID, [0] { SignedData SEQUENCE { ..., [0] certificates } } }
        _, oid_off, oid_len = _tlv(der, off)
        pos = oid_off + oid_len
        tag, off2, len2 = _tlv(der, pos)
        if tag != 0xA0:
            return None
        _, sd_off, sd_len = _tlv(der, off2)
        pos = sd_off
        sd_end = min(sd_off + sd_len, end)
        while pos < sd_end:
            tag, c_off, c_len = _tlv(der, pos)
            if tag == 0xA0:  # certificates
                _, cert_off, cert_len = _tlv(der, c_off)
                return der[c_off:c_off + (cert_off - c_off) + cert_len]
            pos = c_off + c_len
    except (IndexError, ValueError):
        return None
    return None


def _cert_sha256(raw):
    digest = hashlib.sha256(raw).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def _signing_block_flags(path, info):
    """扫描 APK Signing Block，判断有没有 v2 / v3 签名。"""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            total = fh.tell()
            read_len = min(total, 1 << 20)
            fh.seek(total - read_len)
            tail = fh.read(read_len)
    except OSError:
        return

    magic = b"APK Sig Block 42"
    idx = tail.rfind(magic)
    if idx < 8:
        return
    size_pos = idx - 8
    block_size = struct.unpack_from("<Q", tail, size_pos)[0]
    start = idx - 16 - (block_size - 24)
    if start < 0:
        start = 0
    block = tail[start:idx + 16]
    for flag_id, attr in ((SIG_V2_ID, "sign_v2"), (SIG_V3_ID, "sign_v3"), (SIG_V31_ID, "sign_v3")):
        if struct.pack("<I", flag_id) in block:
            setattr(info, attr, True)


def read_apk(path, with_hash=True):
    """读取一个 APK，返回 ApkInfo。解析失败时 info.error 有原因，不抛异常。"""
    info = ApkInfo(path)
    try:
        info.file_size = os.path.getsize(path)
    except OSError:
        pass

    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            root = axml.parse(zf.read("AndroidManifest.xml"))

            table = None
            if "resources.arsc" in names:
                try:
                    table = ResTable(zf.read("resources.arsc"))
                except ValueError:
                    table = None

            info.package = root.get("package").string if root.get("package") else None
            info.version_code = _as_int(root.get("versionCode"), table)
            info.version_name = _value_text(root.get("versionName"), table)
            info.compile_sdk = _as_int(root.get("compileSdkVersion"), table)

            uses_sdk = root.find("uses-sdk")
            if uses_sdk is not None:
                info.min_sdk = _as_int(uses_sdk.get("minSdkVersion"), table)
                info.target_sdk = _as_int(uses_sdk.get("targetSdkVersion"), table)

            application = root.find("application")
            if application is not None:
                info.label = _value_text(application.get("label"), table) or info.package
                info.debuggable = _as_int(application.get("debuggable"), table) == 1
                icon_path = _value_text(application.get("icon", "roundIcon"), table)
                info.icon, info.icon_ext = _load_icon(zf, names, icon_path)

                for component in application.children:
                    if component.tag not in ("activity", "activity-alias"):
                        continue
                    for intent_filter in component.find_all("intent-filter"):
                        actions = {_value_text(a.get("name"), table) for a in intent_filter.find_all("action")}
                        categories = {_value_text(c.get("name"), table) for c in intent_filter.find_all("category")}
                        if ("android.intent.action.MAIN" in actions
                                and "android.intent.category.LAUNCHER" in categories):
                            info.main_activity = _normalize_class(
                                info.package, _value_text(component.get("name"), table))
                            break
                    if info.main_activity:
                        break
            if not info.label:
                info.label = info.package

            for tag in ("uses-permission", "uses-permission-sdk-23"):
                for perm in root.find_all(tag):
                    name = _value_text(perm.get("name"), table)
                    if name and name not in info.permissions:
                        info.permissions.append(name)

            sig_files = [n for n in names
                         if n.startswith("META-INF/") and n.upper().endswith((".RSA", ".DSA", ".EC"))]
            if sig_files:
                info.sign_v1 = True
                try:
                    cert = _first_certificate(zf.read(sorted(sig_files)[0]))
                    if cert:
                        info.cert_sha256 = _cert_sha256(cert)
                except (OSError, ValueError):
                    pass
    except (zipfile.BadZipFile, KeyError, ValueError, IndexError, struct.error) as exc:
        info.error = "解析失败：%s" % exc

    _signing_block_flags(path, info)
    if with_hash:
        try:
            info.file_md5, info.file_sha256 = _file_hashes(path)
        except OSError:
            pass

    return info