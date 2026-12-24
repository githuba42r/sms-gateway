"""RSA-SHA256 PKCS1v15 manifest signing with a 3072-bit server key."""
import base64
import os
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa


class ServerKey:
    def __init__(self, private_key):
        self._key = private_key

    @classmethod
    def load_or_create(cls, path) -> "ServerKey":
        p = Path(path)
        if not p.exists():
            key = cls._create(p)
            if key is not None:
                return cls(key)
        key = serialization.load_pem_private_key(p.read_bytes(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 3072:
            raise ValueError("server key must be RSA >= 3072 bits")
        return cls(key)

    @staticmethod
    def _create(p: Path):
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        pem = key.private_bytes(serialization.Encoding.PEM,
                                serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(pem)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, p)       # atomic publish: readers never see a partial file
            except FileExistsError:
                return None
        finally:
            os.unlink(tmp)
        return key

    def sign(self, data: bytes) -> str:
        return base64.b64encode(
            self._key.sign(data, padding.PKCS1v15(), hashes.SHA256())).decode()

    def public_pem(self) -> str:
        return self._key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo).decode()
