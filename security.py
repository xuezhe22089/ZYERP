import hashlib
import hmac
import os
import secrets

CERT_THUMBPRINT = "4FC36E9A04BD33202B0F6757FF4B7D8C310251B7"
CERT_REGISTRY_SUBKEY = (
    r"Software\Microsoft\SystemCertificates\Root\Certificates" + "\\" + CERT_THUMBPRINT
)


def certificate_installed():
    """检查当前电脑是否已导入 ZYERP 代码签名公钥证书。"""
    if os.environ.get("ZYERP_SKIP_CERT_CHECK") == "1":
        return True
    if os.name != "nt":
        return True
    try:
        import winreg
    except Exception:
        return False
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, CERT_REGISTRY_SUBKEY):
                return True
        except OSError:
            pass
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