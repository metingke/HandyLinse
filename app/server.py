"""HTTPS-Server im Heimnetz: liefert die Handyseite aus und nimmt das Video per WebRTC an."""
import asyncio
import datetime as dt
import hmac
import ipaddress
import socket
import ssl
import sys
import threading
from pathlib import Path

from aiohttp import web
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

PAGE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "phone.html"
PORTS = range(8443, 8453)


def local_ips():
    """Eigene IPv4-Adressen, die mit der Standardroute zuerst."""
    ips = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # sendet nichts, fragt nur die Routingtabelle
            ips.append(s.getsockname()[0])
        except OSError:
            pass
    try:
        ips += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    ips = [ip for ip in dict.fromkeys(ips) if not ip.startswith(("127.", "169.254."))]
    return ips or ["127.0.0.1"]


def write_cert(folder, ips):
    """Selbstsigniertes Zertifikat; Safari gibt die Kamera nur über HTTPS frei."""
    cert_file, key_file = folder / "cert.pem", folder / "key.pem"
    wanted = {ipaddress.ip_address(ip) for ip in [*ips, "127.0.0.1"]}
    now = dt.datetime.now(dt.timezone.utc)
    if cert_file.exists() and key_file.exists():
        try:
            old = x509.load_pem_x509_certificate(cert_file.read_bytes())
            san = old.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            fresh = old.not_valid_after_utc > now + dt.timedelta(days=7)
            if fresh and wanted <= set(san.get_values_for_type(x509.IPAddress)):
                return cert_file, key_file
        except (ValueError, x509.ExtensionNotFound):
            pass
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "HandyLinse")])
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=390))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(i) for i in wanted]), False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .sign(key, hashes.SHA256())
    )
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_file, key_file


def tune_for_lan(sdp):
    """Mit hoher Bitrate starten, statt sich wie im Internet minutenlang hochzutasten.

    Ohne REMB regelt das Handy nur noch bei echtem Paketverlust herunter.
    """
    rates = "x-google-start-bitrate=6000;x-google-min-bitrate=1000;x-google-max-bitrate=10000"
    lines = [l for l in sdp.splitlines() if not (l.startswith("a=rtcp-fb:") and "goog-remb" in l)]
    codecs = {l[9:].split()[0] for l in lines
              if l.startswith("a=rtpmap:") and l.split()[1].startswith(("VP8/", "H264/"))}
    with_fmtp = {l[7:].split()[0] for l in lines if l.startswith("a=fmtp:")}
    out = []
    for line in lines:
        kind, _, rest = line.partition(":")
        payload = rest.split()[0] if rest.split() else ""
        if kind == "a=fmtp" and payload in codecs:
            line += ";" + rates
        out.append(line)
        if kind == "a=rtpmap" and payload in codecs - with_fmtp:
            out.append(f"a=fmtp:{payload} {rates}")
    return "\r\n".join(out) + "\r\n"


class PhoneServer(threading.Thread):
    def __init__(self, folder, token, on_image, on_state):
        """on_image(rgb) je Bild, on_state(text) bei "connected" / "disconnected"."""
        super().__init__(daemon=True)
        self.folder, self.token = folder, token
        self.on_image, self.on_state = on_image, on_state
        self.port = None
        self.error = None
        self.ready = threading.Event()
        self._pc = None
        self._task = None
        self._loop = asyncio.new_event_loop()
        self._ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)

    def refresh_cert(self):
        self._ssl.load_cert_chain(*write_cert(self.folder, local_ips()))

    def url(self, ip):
        return f"https://{ip}:{self.port}/?k={self.token}"

    def run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self.refresh_cert()
            self._loop.run_until_complete(self._listen())
        except Exception as e:
            self.error = str(e)
            self.ready.set()
            return
        self.ready.set()
        self._loop.run_forever()

    def stop(self):
        async def close():
            await self._drop()
            self._loop.stop()
        if self._loop.is_running():
            asyncio.run_coroutine_threadsafe(close(), self._loop)
            self.join(3)

    async def _listen(self):
        app = web.Application(client_max_size=256 * 1024)
        app.router.add_get("/", self._page)
        app.router.add_post("/offer", self._offer)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        for port in PORTS:
            try:
                await web.TCPSite(runner, "0.0.0.0", port, ssl_context=self._ssl).start()
                self.port = port
                return
            except OSError:
                continue
        raise OSError("Kein freier Port zwischen 8443 und 8452.")

    def _check(self, request):
        if not hmac.compare_digest(request.query.get("k", "").encode(), self.token.encode()):
            raise web.HTTPForbidden(text="Falscher Link. Bitte den QR-Code neu scannen.")

    async def _page(self, request):
        self._check(request)
        return web.Response(text=PAGE.read_text("utf-8"), content_type="text/html",
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    async def _drop(self):
        pc, self._pc = self._pc, None
        task, self._task = self._task, None
        if task:
            task.cancel()
        if pc:
            await pc.close()

    async def _offer(self, request):
        self._check(request)
        try:
            data = await request.json()
            offer = RTCSessionDescription(sdp=data["sdp"], type="offer")
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(text="Ungültige Anfrage")
        await self._drop()  # nur ein Handy gleichzeitig
        # Ohne STUN-Server: die Verbindung bleibt im eigenen Netz.
        pc = self._pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))

        @pc.on("track")
        def on_track(track):
            if track.kind == "video":
                self._task = asyncio.ensure_future(self._receive(track))

        @pc.on("connectionstatechange")
        async def on_change():
            if pc is not self._pc:
                return
            if pc.connectionState == "connected":
                self.on_state("connected")
            elif pc.connectionState in ("failed", "closed"):
                self.on_state("disconnected")
                await self._drop()

        await pc.setRemoteDescription(offer)
        await pc.setLocalDescription(await pc.createAnswer())
        return web.json_response({"type": "answer", "sdp": tune_for_lan(pc.localDescription.sdp)})

    async def _receive(self, track):
        """Dekodierte Bilder abholen; bei Rückstau zählt nur das neueste."""
        newest, arrived = None, asyncio.Event()

        async def pull():
            nonlocal newest
            try:
                while True:
                    newest = await track.recv()
                    arrived.set()
            except MediaStreamError:
                newest = None
                arrived.set()

        puller = asyncio.ensure_future(pull())
        try:
            while True:
                await arrived.wait()
                arrived.clear()
                frame = newest
                if frame is None:
                    break
                self.on_image(await asyncio.to_thread(frame.to_ndarray, format="rgb24"))
        finally:
            puller.cancel()
