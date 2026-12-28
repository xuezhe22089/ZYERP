# -*- coding: utf-8 -*-
"""证书启动校验测试：真实读取证书字节、校验指纹和有效期。"""
import base64
import ctypes
import hashlib
import os
import sys
from ctypes import wintypes
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import security

CERT_PATH = os.path.join(ROOT, "tools", "installer", "ZYERP-CodeSign.cer")
CERT_STORE_PROV_MEMORY = 2
CERT_STORE_ADD_REPLACE_EXISTING = 3


def load_certificate_der():
    with open(CERT_PATH, "rb") as fh:
        data = fh.read()
    if data.startswith(b"-----BEGIN"):
        body = b"".join(
            line.strip()
            for line in data.splitlines()
            if line.strip() and not line.startswith(b"-----")
        )
        data = base64.b64decode(body)
    return data


def utc_filetime(year, month, day):
    dt = datetime(year, month, day, tzinfo=timezone.utc)
    epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)
    delta = dt - epoch
    ticks = (delta.days * 86400 + delta.seconds) * 10000000 + delta.microseconds * 10
    filetime = wintypes.FILETIME()
    filetime.dwLowDateTime = ticks & 0xFFFFFFFF
    filetime.dwHighDateTime = (ticks >> 32) & 0xFFFFFFFF
    return filetime


def open_memory_store(crypt32, der):
    store = crypt32.CertOpenStore(ctypes.c_void_p(CERT_STORE_PROV_MEMORY), 0, None, 0, None)
    assert store, "无法创建内存证书库"
    crypt32.CertAddEncodedCertificateToStore.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
    ]
    crypt32.CertAddEncodedCertificateToStore.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(der)
    ok = crypt32.CertAddEncodedCertificateToStore(
        store,
        security._CERT_ENCODING_TYPE,
        ctypes.cast(buffer, ctypes.c_void_p),
        len(der),
        CERT_STORE_ADD_REPLACE_EXISTING,
        None,
    )
    assert ok, "无法把测试证书加入内存证书库"
    return store


def find_context(crypt32, store, digest):
    hash_buffer = (ctypes.c_ubyte * len(digest)).from_buffer_copy(digest)
    hash_blob = security._CryptHashBlob(len(digest), ctypes.cast(hash_buffer, ctypes.c_void_p))
    return crypt32.CertFindCertificateInStore(
        store,
        security._CERT_ENCODING_TYPE,
        0,
        security._CERT_FIND_SHA1_HASH,
        ctypes.byref(hash_blob),
        None,
    )


def main():
    der = load_certificate_der()
    digest = bytes.fromhex(security.CERT_THUMBPRINT)
    assert hashlib.sha1(der).hexdigest().upper() == security.CERT_THUMBPRINT, "测试证书指纹不一致"
    assert security._thumbprint_digest(security.CERT_THUMBPRINT) == digest
    assert security._thumbprint_digest("bad") is None

    if os.name != "nt":
        print("CERTIFICATE_CHECK_SKIPPED_NON_WINDOWS")
        return

    assert security.certificate_installed("00" * 20) is False
    assert security.certificate_installed("not-a-thumbprint") is False

    crypt32 = security._load_crypt32()
    assert crypt32 is not None, "无法加载 crypt32"

    valid_ft = utc_filetime(2027, 1, 1)
    early_ft = utc_filetime(2026, 1, 1)
    expired_ft = utc_filetime(2032, 1, 1)
    valid_time = ctypes.byref(valid_ft)
    early_time = ctypes.byref(early_ft)
    expired_time = ctypes.byref(expired_ft)

    empty_store = crypt32.CertOpenStore(ctypes.c_void_p(CERT_STORE_PROV_MEMORY), 0, None, 0, None)
    assert empty_store, "无法创建空内存证书库"
    try:
        assert security._find_valid_certificate_in_store(crypt32, empty_store, digest, valid_time) is False
    finally:
        crypt32.CertCloseStore(empty_store, 0)

    store = open_memory_store(crypt32, der)
    try:
        assert security._find_valid_certificate_in_store(crypt32, store, digest, valid_time) is True
        assert security._find_valid_certificate_in_store(crypt32, store, digest, early_time) is False
        assert security._find_valid_certificate_in_store(crypt32, store, digest, expired_time) is False
        assert security._find_valid_certificate_in_store(crypt32, store, digest, None) is True
        assert security._find_valid_certificate_in_store(crypt32, store, b"\x01" * 20, valid_time) is False

        cert_context = find_context(crypt32, store, digest)
        assert cert_context, "内存证书库中未找到测试证书"
        try:
            assert security._verify_cert_context(crypt32, cert_context, digest, valid_time) is True
            assert security._verify_cert_context(crypt32, cert_context, b"\x00" * 20, valid_time) is False
        finally:
            crypt32.CertFreeCertificateContext(cert_context)
    finally:
        crypt32.CertCloseStore(store, 0)

    print("CERTIFICATE_CHECK_OK")


if __name__ == "__main__":
    main()