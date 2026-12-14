"""APK 版本查看器的解析内核。"""

from .apkreader import ApkInfo, read_apk

__all__ = ["ApkInfo", "read_apk"]