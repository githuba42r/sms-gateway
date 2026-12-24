"""A tiny local SMTP sink for tests and the manual transcript: plain / STARTTLS / implicit-TLS, AUTH PLAIN.

Records every command line (``transcript``) and every accepted message. Not for production use."""
import base64
import datetime
import socket
import ssl
import tempfile
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


def self_signed(tmp: Path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
            .sign(key, hashes.SHA256()))
    cert_p, key_p = tmp / "sink.crt", tmp / "sink.key"
    cert_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_p.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
    return cert_p, key_p


class SmtpSink:
    def __init__(self, *, starttls=False, implicit_tls=False, auth=None, cert=None, key=None):
        self.starttls, self.implicit_tls, self.auth = starttls, implicit_tls, auth   # auth = (user, password)
        self.messages: list[dict] = []
        self.transcript: list[str] = []
        self.auth_seen: list[tuple[str, str]] = []
        self._ctx = None
        if cert:
            self._ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self._ctx.load_cert_chain(str(cert), str(key))
        self._srv = socket.socket()
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(8)
        self.port = self._srv.getsockname()[1]
        self._stop = False
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass

    def _accept(self):
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            if self.implicit_tls:
                conn = self._ctx.wrap_socket(conn, server_side=True)
            f = conn.makefile("rwb", buffering=0)
            w = lambda s: (self.transcript.append("S: " + s), f.write((s + "\r\n").encode()))  # noqa: E731
            w("220 sink ESMTP ready")
            tls, mail_from, rcpts = self.implicit_tls, None, []
            while True:
                line = f.readline()
                if not line:
                    return
                cmd = line.decode(errors="replace").rstrip("\r\n")
                up = cmd.upper()
                self.transcript.append("C: " + (cmd if not up.startswith("AUTH") else cmd.split(" ")[0] + " PLAIN ***"))
                if up.startswith("EHLO"):
                    caps = ["250-sink", "250-8BITMIME"]
                    if self.starttls and not tls:
                        caps.append("250-STARTTLS")
                    caps.append("250 AUTH PLAIN" if self.auth else "250 SIZE 1000000")
                    for c in caps:
                        w(c)
                elif up.startswith("STARTTLS"):
                    w("220 go ahead")
                    conn = self._ctx.wrap_socket(conn, server_side=True)
                    f = conn.makefile("rwb", buffering=0)
                    w = lambda s: (self.transcript.append("S: " + s), f.write((s + "\r\n").encode()))  # noqa: E731
                    tls = True
                elif up.startswith("AUTH PLAIN"):
                    _, user, pw = base64.b64decode(cmd.split(" ", 2)[2]).decode().split("\0")
                    self.auth_seen.append((user, pw))
                    ok = self.auth == (user, pw)
                    w("235 2.7.0 ok" if ok else "535 5.7.8 bad credentials")
                elif up.startswith("MAIL FROM"):
                    mail_from, rcpts = cmd[10:].strip(), []
                    w("250 ok")
                elif up.startswith("RCPT TO"):
                    rcpts.append(cmd[8:].strip())
                    w("250 ok")
                elif up == "DATA":
                    w("354 end with <CRLF>.<CRLF>")
                    data = []
                    while True:
                        ln = f.readline().decode(errors="replace")
                        if ln in (".\r\n", ".\n", ""):
                            break
                        data.append(ln[1:] if ln.startswith("..") else ln)
                    self.messages.append({"from": mail_from, "to": rcpts, "data": "".join(data), "tls": tls})
                    self.transcript.append(f"C: <{len(data)} lines of message data>")
                    w("250 queued")
                elif up == "QUIT":
                    w("221 bye")
                    return
                elif up == "RSET" or up == "NOOP":
                    w("250 ok")
                else:
                    w("502 not implemented")
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass


def client_context(cert: Path) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(str(cert))
    return ctx
