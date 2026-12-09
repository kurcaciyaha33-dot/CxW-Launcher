"""Multi-login: Microsoft (OAuth2 + PKCE), Ely.by (Yggdrasil + authlib-injector), Offline."""
import hashlib
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import requests

import config

ELY_AUTH = "https://authserver.ely.by/auth"
HEADERS = {"User-Agent": config.USER_AGENT}
MS_TOKEN_LIFETIME = 20 * 3600       # token Minecraft berlaku ~24 jam; refresh lebih awal


class AuthError(Exception):
    pass


# ---------------------------------------------------------------- Offline
def offline_uuid(username: str) -> str:
    """UUID v3 dari 'OfflinePlayer:<username>' (sama dengan Java UUID.nameUUIDFromBytes)."""
    digest = hashlib.md5(f"OfflinePlayer:{username}".encode("utf-8")).digest()
    return str(uuid.UUID(bytes=digest, version=3))


def offline_login(username: str) -> dict:
    username = username.strip()
    if not (3 <= len(username) <= 16) or not all(c.isalnum() or c == "_" for c in username):
        raise AuthError("Username offline harus 3-16 karakter (huruf, angka, underscore).")
    return {"id": uuid.uuid4().hex, "type": "offline", "username": username,
            "uuid": offline_uuid(username), "access_token": "0"}


# ---------------------------------------------------------------- Microsoft
class _CallbackHandler(BaseHTTPRequestHandler):
    result = {}

    def do_GET(self):
        q = parse_qs(urlparse(self.path).query)
        if "code" in q or "error" in q:
            _CallbackHandler.result = {k: v[0] for k, v in q.items()}
            body = ("<html><body style='font-family:sans-serif;background:#121316;color:#fff;"
                    "text-align:center;padding-top:15vh'><h2>Login berhasil</h2>"
                    "<p>Kamu bisa menutup tab ini dan kembali ke launcher.</p></body></html>")
        else:
            body = "<html><body>Menunggu login...</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, *args):
        pass


def microsoft_login(client_id: str, timeout: int = 300, open_browser=webbrowser.open) -> dict:
    """Login Microsoft memakai callback HTTP lokal + PKCE. Blocking: jalankan di thread."""
    import minecraft_launcher_lib as mll
    ma = mll.microsoft_account
    if not client_id.strip():
        raise AuthError("Microsoft login belum tersedia: Client ID Azure belum ditanam ke build CxW Launcher.")
    _CallbackHandler.result = {}
    server = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    server.timeout = 1
    redirect_uri = f"http://localhost:{server.server_port}"
    url, state, verifier = ma.get_secure_login_data(client_id.strip(), redirect_uri)
    open_browser(url)
    deadline = time.time() + timeout
    while time.time() < deadline and not _CallbackHandler.result:
        server.handle_request()
    server.server_close()
    res = _CallbackHandler.result
    if not res:
        raise AuthError("Waktu login habis. Coba lagi.")
    if "error" in res:
        raise AuthError(f"Login ditolak: {res.get('error_description', res['error'])}")
    if res.get("state") != state:
        raise AuthError("State OAuth tidak cocok (kemungkinan permintaan palsu).")
    try:
        data = ma.complete_login(client_id.strip(), None, redirect_uri, res["code"], verifier)
    except ma.AccountNotOwnMinecraft:
        raise AuthError("Akun Microsoft ini tidak memiliki Minecraft Java Edition.")
    except ma.AzureAppNotPermitted:
        raise AuthError("Azure app belum diizinkan Mojang. Ajukan akses di formulir Minecraft API.")
    if "error" in data:
        raise AuthError(data.get("errorMessage") or data["error"])
    return {"id": uuid.uuid4().hex, "type": "microsoft", "username": data["name"],
            "uuid": data["id"], "access_token": data["access_token"],
            "refresh_token": data["refresh_token"],
            "expires_at": time.time() + MS_TOKEN_LIFETIME}


def microsoft_refresh(account: dict, client_id: str) -> dict:
    import minecraft_launcher_lib as mll
    ma = mll.microsoft_account
    try:
        data = ma.complete_refresh(client_id.strip(), None, None, account["refresh_token"])
    except ma.InvalidRefreshToken:
        raise AuthError("Sesi Microsoft kedaluwarsa. Silakan login ulang.")
    account.update(username=data["name"], uuid=data["id"], access_token=data["access_token"],
                   refresh_token=data["refresh_token"], expires_at=time.time() + MS_TOKEN_LIFETIME)
    return account


# ---------------------------------------------------------------- Ely.by
def elyby_login(username: str, password: str) -> dict:
    client_token = uuid.uuid4().hex
    r = requests.post(f"{ELY_AUTH}/authenticate", headers=HEADERS, timeout=20, json={
        "username": username, "password": password,
        "clientToken": client_token, "requestUser": True})
    data = r.json() if r.content else {}
    if r.status_code != 200:
        msg = data.get("errorMessage", f"HTTP {r.status_code}")
        if "two factor" in msg.lower():
            msg += " Masukkan password dengan format  password:token  (token 2FA dari aplikasi autentikator)."
        raise AuthError(f"Ely.by: {msg}")
    prof = data["selectedProfile"]
    return {"id": uuid.uuid4().hex, "type": "elyby", "username": prof["name"], "uuid": prof["id"],
            "access_token": data["accessToken"], "client_token": data["clientToken"]}


def elyby_ensure_valid(account: dict) -> dict:
    body = {"accessToken": account["access_token"], "clientToken": account["client_token"]}
    if requests.post(f"{ELY_AUTH}/validate", json=body, headers=HEADERS, timeout=15).status_code == 204:
        return account
    r = requests.post(f"{ELY_AUTH}/refresh", json=dict(body, requestUser=True), headers=HEADERS, timeout=15)
    if r.status_code != 200:
        raise AuthError("Sesi Ely.by kedaluwarsa. Silakan login ulang.")
    data = r.json()
    account["access_token"] = data["accessToken"]
    if data.get("selectedProfile"):
        account["username"] = data["selectedProfile"]["name"]
    return account


def ensure_authlib_injector(progress=None) -> str:
    """Unduh authlib-injector.jar sekali, lalu pakai ulang."""
    jar = config.AUTHLIB_JAR
    if jar.exists() and jar.stat().st_size > 10_000:
        return str(jar)
    jar.parent.mkdir(parents=True, exist_ok=True)
    urls = []
    try:
        meta = requests.get("https://authlib-injector.yushi.moe/artifact/latest.json",
                            headers=HEADERS, timeout=15).json()
        urls.append(meta["download_url"])
    except Exception:
        pass
    try:
        rel = requests.get("https://api.github.com/repos/yushijinhun/authlib-injector/releases/latest",
                           headers=HEADERS, timeout=15).json()
        urls += [a["browser_download_url"] for a in rel.get("assets", []) if a["name"].endswith(".jar")]
    except Exception:
        pass
    last = "tidak ada URL unduhan"
    for url in urls:
        try:
            with requests.get(url, stream=True, headers=HEADERS, timeout=30) as r:
                r.raise_for_status()
                tmp = jar.with_suffix(".part")
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(65536):
                        f.write(chunk)
            tmp.replace(jar)
            return str(jar)
        except Exception as e:
            last = str(e)
    raise AuthError(f"Gagal mengunduh authlib-injector: {last}")


def elyby_jvm_args() -> list:
    return [f"-javaagent:{ensure_authlib_injector()}=ely.by"]


# ---------------------------------------------------------------- Account store
class AccountManager:
    def __init__(self):
        raw = config.load_json(config.ACCOUNTS_FILE, {})
        self.accounts = raw.get("accounts", [])
        self.active_id = raw.get("active", "")
        lock = threading.Lock()
        self._lock = lock

    def save(self):
        with self._lock:
            config.save_json(config.ACCOUNTS_FILE,
                             {"active": self.active_id, "accounts": self.accounts}, private=True)

    def add(self, account: dict):
        self.accounts = [a for a in self.accounts
                         if not (a["type"] == account["type"] and a["uuid"] == account["uuid"])]
        self.accounts.append(account)
        self.active_id = account["id"]
        self.save()

    def remove(self, account_id: str):
        self.accounts = [a for a in self.accounts if a["id"] != account_id]
        if self.active_id == account_id:
            self.active_id = self.accounts[0]["id"] if self.accounts else ""
        self.save()

    def set_active(self, account_id: str):
        self.active_id = account_id
        self.save()

    @property
    def active(self):
        for a in self.accounts:
            if a["id"] == self.active_id:
                return a
        return None

    def ensure_valid(self, account: dict, client_id: str) -> dict:
        """Refresh token bila perlu. Blocking: panggil dari thread."""
        if account["type"] == "microsoft" and time.time() > account.get("expires_at", 0):
            microsoft_refresh(account, client_id)
            self.save()
        elif account["type"] == "elyby":
            elyby_ensure_valid(account)
            self.save()
        return account


TYPE_LABELS = {"microsoft": "Microsoft account", "elyby": "Ely.by account", "offline": "Offline account"}
