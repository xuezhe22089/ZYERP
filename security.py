import hashlib
import hmac
import os
import secrets

CERT_THUMBPRINT = "4FC36E9A04BD33202B0F6757FF4B7D8C310251B7"

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _CERT_STORE_PROV_SYSTEM_W = 10
    _CERT_SYSTEM_STORE_CURRENT_USER = 0x00010000
    _CERT_SYSTEM_STORE_LOCAL_MACHINE = 0x00020000
    _CERT_STORE_READONLY_FLAG = 0x00008000
    _CERT_ENCODING_TYPE = 0x00010001
    _CERT_FIND_SHA1_HASH = 0x00010000

    class _CryptHashBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.c_void_p),
        ]

    class _CertContext(ctypes.Structure):
        _fields_ = [
            ("dwCertEncodingType", wintypes.DWORD),
            ("pbCertEncoded", ctypes.c_void_p),
            ("cbCertEncoded", wintypes.DWORD),
            ("pCertInfo", ctypes.c_void_p),
            ("hCertStore", ctypes.c_void_p),
        ]

    def _load_crypt32():
        try:
            crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
            crypt32.CertOpenStore.argtypes = [
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.c_wchar_p,
            ]
            crypt32.CertOpenStore.restype = ctypes.c_void_p
            crypt32.CertFindCertificateInStore.argtypes = [
                ctypes.c_void_p,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.c_void_p,
                ctypes.c_void_p,
            ]
            crypt32.CertFindCertificateInStore.restype = ctypes.c_void_p
            crypt32.CertFreeCertificateContext.argtypes = [ctypes.c_void_p]
            crypt32.CertFreeCertificateContext.restype = wintypes.BOOL
            crypt32.CertCloseStore.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            crypt32.CertCloseStore.restype = wintypes.BOOL
            crypt32.CertVerifyTimeValidity.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
            ]
            crypt32.CertVerifyTimeValidity.restype = ctypes.c_long
            return crypt32
        except Exception:
            return None

    def _thumbprint_digest(thumbprint):
        text = (thumbprint or "").replace(" ", "").replace(":", "").upper()
        if len(text) != 40:
            return None
        try:
            return bytes.fromhex(text)
        except ValueError:
            return None

    def _verify_cert_context(crypt32, cert_context, expected_digest, check_time=None):
        context = ctypes.cast(cert_context, ctypes.POINTER(_CertContext)).contents
        if not context.pbCertEncoded or not context.cbCertEncoded:
            return False
        encoded = ctypes.string_at(context.pbCertEncoded, context.cbCertEncoded)
        if hashlib.sha1(encoded).digest() != expected_digest:
            return False
        if not context.pCertInfo:
            return False
        return crypt32.CertVerifyTimeValidity(check_time, context.pCertInfo) == 0

    def _find_valid_certificate_in_store(crypt32, store_handle, expected_digest, check_time=None):
        hash_buffer = (ctypes.c_ubyte * len(expected_digest)).from_buffer_copy(expected_digest)
        hash_blob = _CryptHashBlob(
            len(expected_digest),
            ctypes.cast(hash_buffer, ctypes.c_void_p),
        )
        cert_context = crypt32.CertFindCertificateInStore(
            store_handle,
            _CERT_ENCODING_TYPE,
            0,
            _CERT_FIND_SHA1_HASH,
            ctypes.byref(hash_blob),
            None,
        )
        if not cert_context:
            return False
        try:
            return _verify_cert_context(crypt32, cert_context, expected_digest, check_time)
        finally:
            crypt32.CertFreeCertificateContext(cert_context)

    def _system_store_has_valid_certificate(crypt32, location_flag, expected_digest):
        store = crypt32.CertOpenStore(
            ctypes.c_void_p(_CERT_STORE_PROV_SYSTEM_W),
            0,
            None,
            location_flag | _CERT_STORE_READONLY_FLAG,
            "ROOT",
        )
        if not store:
            return False
        try:
            return _find_valid_certificate_in_store(crypt32, store, expected_digest)
        finally:
            crypt32.CertCloseStore(store, 0)


def certificate_installed(thumbprint=CERT_THUMBPRINT):
    """检查系统根证书存储中是否存在指定指纹且当前有效的 ZYERP 证书。"""
    if os.name != "nt":
        return True
    expected_digest = _thumbprint_digest(thumbprint)
    if expected_digest is None:
        return False
    crypt32 = _load_crypt32()
    if crypt32 is None:
        return False
    for location_flag in (_CERT_SYSTEM_STORE_CURRENT_USER, _CERT_SYSTEM_STORE_LOCAL_MACHINE):
        try:
            if _system_store_has_valid_certificate(crypt32, location_flag, expected_digest):
                return True
        except Exception:
            continue
    return False


def show_missing_certificate_message(title="志盈米业 ERP", text="没有安装证书"):
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)
            return
        except Exception:
            pass
    try:
        print(text)
    except Exception:
        pass


def require_certificate(message_box=True, title="志盈米业 ERP", text="没有安装证书"):
    if certificate_installed():
        return True
    if message_box:
        show_missing_certificate_message(title, text)
    else:
        try:
            print(text)
        except Exception:
            pass
    return False


def hash_password(password, salt=None):
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt),
        120000,
    )
    return salt, dk.hex()


def verify_password(password, salt, expected_hash):
    _, actual = hash_password(password, salt)
    return hmac.compare_digest(actual, expected_hash or "")