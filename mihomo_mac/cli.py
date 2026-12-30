"""Zero-dependency CLI (`mihomoctl`) for managing local Mihomo on macOS."""

from __future__ import annotations

import argparse
import concurrent.futures
import gzip
import hashlib
import io
import json
import os
import platform
import re
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from . import (
    APP_NAME,
    BYPASS_DOMAINS,
    DEFAULT_MENUBAR_APP_REL,
    GROUP_FINAL,
    GROUP_PROXY,
    LAUNCHD_CORE_LABEL,
    LAUNCHD_MENUBAR_LABEL,
    LEGACY_MENUBAR_APP_REL,
    __version__,
)
from .builder import (
    ConfigError,
    DEFAULT_TEST_URL,
    SAFE_ID_RE,
    build_config,
    default_config_dir,
    default_mihomo_bin,
    ensure_private_dir,
    format_controller_url,
    load_or_create_secret,
    load_sources,
    parse_host_port,
    parse_subscription_content,
    redact_url,
    save_sources,
    write_private_file,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCH_AGENTS_DIR = Path.home() / "Library/LaunchAgents"
SYSTEM_CA_FALLBACK = Path("/etc/ssl/cert.pem")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
VIRTUAL_SERVICE_KEYWORDS = (
    "tailscale",
    "thunderbolt bridge",
    "bluetooth",
    "iphone usb",
    "vpn",
    "wireguard",
    "zerotier",
    "utun",
)
GITHUB_MIHOMO_API = "https://api.github.com/repos/MetaCubeX/mihomo/releases"
METACUBEXD_ZIP_URL = "https://github.com/MetaCubeX/metacubexd/archive/refs/heads/gh-pages.zip"
GITHUB_SELF_REPO = os.environ.get("BYWAY_GITHUB_REPO") or os.environ.get("MIHOMO_MAC_GITHUB_REPO") or "xulinbin2010/byway"
GITHUB_SELF_RELEASES_API = f"https://api.github.com/repos/{GITHUB_SELF_REPO}/releases"
MENUBAR_RELEASE_ASSET = "Byway-universal.zip"


def _eprint(msg: str) -> None:
    print(msg, file=sys.stderr)


def _run(cmd: List[str], timeout: int = 15, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=check)


def _make_ssl_context(ca_file: Optional[str] = None, insecure: bool = False) -> ssl.SSLContext:
    if insecure:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    if ca_file:
        return ssl.create_default_context(cafile=ca_file)
    return ssl.create_default_context()


def _urlopen_with_tls_response(
    req: urllib.request.Request,
    timeout: int,
    ca_file: Optional[str] = None,
    insecure: bool = False,
    proxy: Optional[str] = None,
) -> Tuple[bytes, Dict[str, str]]:
    handlers: List[Any] = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    elif proxy == "":
        handlers.append(urllib.request.ProxyHandler({}))

    def _attempt(ctx: ssl.SSLContext) -> Tuple[bytes, Dict[str, str]]:
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx), *handlers)
        with opener.open(req, timeout=timeout) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.read(), headers

    ctx = _make_ssl_context(ca_file=ca_file, insecure=insecure)
    try:
        return _attempt(ctx)
    except urllib.error.URLError as exc:
        if (
            not insecure
            and not ca_file
            and isinstance(exc.reason, ssl.SSLCertVerificationError)
            and SYSTEM_CA_FALLBACK.exists()
        ):
            fallback_ctx = _make_ssl_context(ca_file=str(SYSTEM_CA_FALLBACK), insecure=False)
            return _attempt(fallback_ctx)
        raise


def _urlopen_with_tls(
    req: urllib.request.Request,
    timeout: int,
    ca_file: Optional[str] = None,
    insecure: bool = False,
    proxy: Optional[str] = None,
) -> bytes:
    body, _ = _urlopen_with_tls_response(
        req, timeout=timeout, ca_file=ca_file, insecure=insecure, proxy=proxy
    )
    return body


def _api_request(
    controller: str,
    secret: str,
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 8,
) -> Tuple[int, bytes]:
    url = format_controller_url(controller) + path
    headers = {"Authorization": f"Bearer {secret}"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _runtime_endpoints(
    cfg_dir: Path,
    port_override: Optional[int] = None,
    controller_override: Optional[str] = None,
) -> Tuple[int, str, str]:
    mixed_port = 7890
    controller = "127.0.0.1:9090"
    if (cfg_dir / "sources.json").exists():
        sources = load_sources(cfg_dir)
        mixed_port = sources["mixed_port"]
        controller = sources["controller"]
    if port_override is not None:
        mixed_port = port_override
    if controller_override is not None:
        parse_host_port(controller_override)
        controller = controller_override
    secret_path = cfg_dir / "secret"
    secret = secret_path.read_text(encoding="utf-8").strip() if secret_path.exists() else ""
    return mixed_port, controller, secret


def is_tcp_reachable(host: str, port: int, timeout: float = 0.8) -> bool:
    target = "127.0.0.1" if host in ("0.0.0.0", "::", "*") else host
    family = socket.AF_INET6 if ":" in target else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout)
            return sock.connect_ex((target, port)) == 0
    except OSError:
        return False


def is_port_in_use(host: str, port: int) -> bool:
    """Return True if an active listener occupies host:port (or wildcard *:port)."""
    check_hosts = [host]
    if host in ("127.0.0.1", "0.0.0.0", "*"):
        check_hosts = ["127.0.0.1"]
    elif host in ("::1", "::"):
        check_hosts = ["::1"]
    for h in check_hosts:
        if is_tcp_reachable(h, port, timeout=0.3):
            return True
    bind_host = "127.0.0.1" if host in ("0.0.0.0", "::", "*") else host
    family = socket.AF_INET6 if ":" in bind_host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((bind_host, port))
            return False
    except OSError:
        return True


def parse_scutil_proxy(text: str) -> Dict[str, Any]:
    """Parse `scutil --proxy` dictionary output into a Python dict."""
    result: Dict[str, Any] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if ":" not in stripped or stripped.startswith(("<", "}")):
            continue
        key, val = stripped.split(":", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if val.isdigit():
            result[key] = int(val)
        else:
            result[key] = val
    return result


def summarize_system_proxy(scutil_data: Dict[str, Any]) -> Dict[str, Any]:
    """Summarize active proxy settings from parsed `scutil --proxy` output."""
    protocols: Dict[str, Tuple[str, int]] = {}
    for label, prefix in (("http", "HTTP"), ("https", "HTTPS"), ("socks", "SOCKS")):
        if scutil_data.get(f"{prefix}Enable") == 1:
            host = str(scutil_data.get(f"{prefix}Proxy", "")).strip()
            port = int(scutil_data.get(f"{prefix}Port", 0) or 0)
            if host and port:
                protocols[label] = (host, port)
    pac_enabled = scutil_data.get("ProxyAutoConfigEnable") == 1
    pac_url = str(scutil_data.get("ProxyAutoConfigURLString", "")).strip() if pac_enabled else ""
    enabled = bool(protocols) or pac_enabled
    return {
        "enabled": enabled,
        "protocols": protocols,
        "pac_enabled": pac_enabled,
        "pac_url": pac_url,
    }


def _is_same_local_endpoint(host: str, port: int, expected_port: int) -> bool:
    return host.lower() in LOOPBACK_HOSTS and port == expected_port


def proxy_matches_port(summary: Dict[str, Any], expected_port: int) -> bool:
    if not summary["enabled"] or summary["pac_enabled"]:
        return False
    protocols: Dict[str, Tuple[str, int]] = summary["protocols"]
    if not protocols:
        return False
    return all(_is_same_local_endpoint(h, p, expected_port) for h, p in protocols.values())


def proxy_conflicts_with_port(summary: Dict[str, Any], expected_port: int) -> bool:
    if not summary["enabled"]:
        return False
    if summary["pac_enabled"]:
        return True
    for h, p in summary["protocols"].values():
        if not _is_same_local_endpoint(h, p, expected_port):
            return True
    return False


def read_system_proxy() -> Dict[str, Any]:
    proc = _run(["/usr/sbin/scutil", "--proxy"], timeout=5)
    if proc.returncode != 0:
        raise RuntimeError(f"scutil --proxy failed: {proc.stderr.strip()}")
    return summarize_system_proxy(parse_scutil_proxy(proc.stdout))


def parse_all_network_services(text: str) -> List[str]:
    services: List[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("An asterisk") or s.startswith("*"):
            continue
        services.append(s)
    return services


def parse_service_devices(service_order_text: str) -> Dict[str, str]:
    """Parse `networksetup -listnetworkserviceorder` into {service_name: device}."""
    mapping: Dict[str, str] = {}
    current_service: Optional[str] = None
    for line in service_order_text.splitlines():
        m_svc = re.match(r"^\(\d+\)\s+(.+)$", line.strip())
        if m_svc:
            current_service = m_svc.group(1).strip()
            continue
        if current_service and "Device:" in line:
            m_dev = re.search(r"Device:\s*([A-Za-z0-9]+)", line)
            if m_dev:
                mapping[current_service] = m_dev.group(1)
            current_service = None
    return mapping


def is_virtual_service_name(name: str) -> bool:
    lowered = name.lower()
    return any(kw in lowered for kw in VIRTUAL_SERVICE_KEYWORDS)


def discover_active_network_services(
    all_services_text: str,
    service_order_text: str,
    ifconfig_check: Callable[[str], str],
) -> List[str]:
    """Return enabled, active, physical network services (e.g., Wi-Fi, USB LAN)."""
    enabled = parse_all_network_services(all_services_text)
    devices = parse_service_devices(service_order_text)
    active: List[str] = []
    for svc in enabled:
        if is_virtual_service_name(svc):
            continue
        dev = devices.get(svc)
        if not dev:
            continue
        info = ifconfig_check(dev)
        if "status: active" in info:
            active.append(svc)
        elif "status:" not in info and "inet " in info:
            active.append(svc)
    return active


def _get_all_enabled_services() -> List[str]:
    proc = _run(["/usr/sbin/networksetup", "-listallnetworkservices"], timeout=5, check=True)
    return parse_all_network_services(proc.stdout)


def _get_active_physical_services() -> List[str]:
    all_proc = _run(["/usr/sbin/networksetup", "-listallnetworkservices"], timeout=5, check=True)
    ord_proc = _run(["/usr/sbin/networksetup", "-listnetworkserviceorder"], timeout=5, check=True)

    def _ifconfig(dev: str) -> str:
        p = _run(["/sbin/ifconfig", dev], timeout=5)
        return p.stdout if p.returncode == 0 else ""

    return discover_active_network_services(all_proc.stdout, ord_proc.stdout, _ifconfig)


def _snapshot_system_proxy(cfg_dir: Path, summary: Dict[str, Any], services: List[str]) -> Path:
    ensure_private_dir(cfg_dir)
    snap_path = cfg_dir / "last-system-proxy.json"
    payload = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "services": services,
        "enabled": summary["enabled"],
        "pac_enabled": summary["pac_enabled"],
        "pac_url": summary["pac_url"],
        "protocols": {k: {"host": v[0], "port": v[1]} for k, v in summary["protocols"].items()},
    }
    write_private_file(snap_path, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))
    return snap_path


def _disable_proxy_on_services(services: List[str], clear_pac: bool = False) -> None:
    for svc in services:
        for flag in ("-setwebproxystate", "-setsecurewebproxystate", "-setsocksfirewallproxystate"):
            _run(["/usr/sbin/networksetup", flag, svc, "off"], timeout=5)
        if clear_pac:
            _run(["/usr/sbin/networksetup", "-setautoproxystate", svc, "off"], timeout=5)


def _effective_bypass_domains(cfg_dir: Path) -> List[str]:
    merged: List[str] = []
    seen: Set[str] = set()
    extra: List[str] = []
    if (cfg_dir / "sources.json").exists():
        try:
            extra = load_sources(cfg_dir).get("bypass_domains") or []
        except ConfigError:
            extra = []
    for item in [*BYPASS_DOMAINS, *extra]:
        norm = item.strip()
        if not norm:
            continue
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            merged.append(norm)
    return merged


def _enable_proxy_on_services(
    services: List[str],
    port: int,
    bypass_domains: Optional[List[str]] = None,
) -> None:
    port_str = str(port)
    bypass = bypass_domains if bypass_domains is not None else BYPASS_DOMAINS
    for svc in services:
        _run(["/usr/sbin/networksetup", "-setwebproxy", svc, "127.0.0.1", port_str], timeout=5, check=True)
        _run(["/usr/sbin/networksetup", "-setsecurewebproxy", svc, "127.0.0.1", port_str], timeout=5, check=True)
        _run(["/usr/sbin/networksetup", "-setsocksfirewallproxy", svc, "127.0.0.1", port_str], timeout=5, check=True)
        _run(["/usr/sbin/networksetup", "-setwebproxystate", svc, "on"], timeout=5, check=True)
        _run(["/usr/sbin/networksetup", "-setsecurewebproxystate", svc, "on"], timeout=5, check=True)
        _run(["/usr/sbin/networksetup", "-setsocksfirewallproxystate", svc, "on"], timeout=5, check=True)
        _run(["/usr/sbin/networksetup", "-setproxybypassdomains", svc, *bypass], timeout=5, check=True)


def _launchd_domain() -> str:
    return f"gui/{os.getuid()}"


def _is_launchd_loaded(label: str) -> bool:
    proc = _run(["/bin/launchctl", "print", f"{_launchd_domain()}/{label}"], timeout=5)
    return proc.returncode == 0


def _clear_quarantine(path: Path) -> None:
    _run(["/usr/bin/xattr", "-d", "com.apple.quarantine", str(path)], timeout=5)


def _detect_mihomo_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        return "darwin-arm64"
    if machine in ("x86_64", "amd64"):
        return "darwin-amd64"
    raise RuntimeError(f"Unsupported CPU architecture: {machine}")


def _install_mihomo_bytes(gz_bytes: bytes, dest: Path, expected_sha256: Optional[str] = None) -> str:
    if expected_sha256:
        actual = hashlib.sha256(gz_bytes).hexdigest().lower()
        if actual != expected_sha256.lower():
            raise RuntimeError(f"SHA256 mismatch: expected {expected_sha256}, got {actual}")
    raw = gzip.decompress(gz_bytes)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".mihomo.", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, 0o755)
        _clear_quarantine(tmp_path)
        proc = _run([str(tmp_path), "-v"], timeout=10)
        if proc.returncode != 0:
            raise RuntimeError(f"Installed binary failed `-v` check: {proc.stderr.strip() or proc.stdout.strip()}")
        version_line = (proc.stdout or proc.stderr).strip().splitlines()[0]
        os.replace(tmp_path, dest)
        return version_line
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def _parse_checksums_txt(text: str) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            mapping[parts[1].lstrip("*")] = parts[0].lower()
    return mapping


def cmd_install_core(args: argparse.Namespace) -> int:
    dest = default_mihomo_bin()
    if args.from_file:
        gz_path = Path(args.from_file).expanduser()
        if not gz_path.exists():
            _eprint(f"File not found: {gz_path}")
            return 1
        gz_bytes = gz_path.read_bytes()
        ver = _install_mihomo_bytes(gz_bytes, dest, expected_sha256=args.sha256)
        print(f"Installed {dest} ({ver})")
        return 0

    arch = _detect_mihomo_arch()
    proxy = args.proxy if args.proxy is not None else None
    endpoint = f"{GITHUB_MIHOMO_API}/latest" if args.version == "latest" else f"{GITHUB_MIHOMO_API}/tags/{args.version}"
    req = urllib.request.Request(endpoint, headers={"Accept": "application/vnd.github+json", "User-Agent": "mihomoctl"})
    release = json.loads(_urlopen_with_tls(req, timeout=30, proxy=proxy).decode("utf-8"))
    tag = release["tag_name"]
    assets = release.get("assets", [])

    preferred_name = f"mihomo-{arch}-{tag}.gz"
    asset = next((a for a in assets if a.get("name") == preferred_name), None)
    if asset is None:
        asset = next(
            (
                a
                for a in assets
                if a.get("name", "").startswith(f"mihomo-{arch}-")
                and a.get("name", "").endswith(".gz")
                and "compatible" not in a.get("name", "")
                and "go120" not in a.get("name", "")
            ),
            None,
        )
    if asset is None:
        _eprint(f"No matching asset found for {arch} in release {tag}")
        return 1

    expected_sha = args.sha256
    if not expected_sha:
        digest = asset.get("digest") or ""
        if isinstance(digest, str) and digest.startswith("sha256:"):
            expected_sha = digest.split(":", 1)[1].strip()
    if not expected_sha:
        checksum_asset = next((a for a in assets if "checksum" in a.get("name", "").lower()), None)
        if checksum_asset:
            c_req = urllib.request.Request(checksum_asset["browser_download_url"], headers={"User-Agent": "mihomoctl"})
            c_map = _parse_checksums_txt(_urlopen_with_tls(c_req, timeout=30, proxy=proxy).decode("utf-8"))
            expected_sha = c_map.get(asset["name"])

    print(f"Downloading {asset['name']} ...")
    dl_req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "mihomoctl"})
    gz_bytes = _urlopen_with_tls(dl_req, timeout=120, proxy=proxy)
    ver = _install_mihomo_bytes(gz_bytes, dest, expected_sha256=expected_sha)
    sha_note = "SHA256 verified" if expected_sha else "SHA256 unavailable"
    print(f"Installed {dest} ({ver}, {sha_note})")
    return 0


def _safe_extract_archive(raw_bytes: bytes, filename_hint: str, dest_dir: Path) -> None:
    """Safely extract zip or tar.gz archive into dest_dir, stripping single root folder."""
    with tempfile.TemporaryDirectory(prefix="mihomo-ui-") as td:
        stage = Path(td)
        if filename_hint.endswith(".zip") or raw_bytes[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                for info in zf.infolist():
                    target = (stage / info.filename).resolve()
                    if not str(target).startswith(str(stage.resolve())):
                        raise RuntimeError(f"Unsafe zip path rejected: {info.filename}")
                zf.extractall(stage)
        else:
            with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:*") as tf:
                for member in tf.getmembers():
                    target = (stage / member.name).resolve()
                    if not str(target).startswith(str(stage.resolve())):
                        raise RuntimeError(f"Unsafe tar path rejected: {member.name}")
                    if member.issym() or member.islnk():
                        raise RuntimeError(f"Archive symlink rejected: {member.name}")
                tf.extractall(stage)

        entries = [p for p in stage.iterdir() if p.name != "__MACOSX"]
        src_root = entries[0] if len(entries) == 1 and entries[0].is_dir() else stage
        if not (src_root / "index.html").exists():
            raise RuntimeError("UI archive does not contain index.html at root")

        new_dir = dest_dir.parent / f".{dest_dir.name}.new"
        old_dir = dest_dir.parent / f".{dest_dir.name}.old"
        if new_dir.exists():
            shutil.rmtree(new_dir)
        if old_dir.exists():
            shutil.rmtree(old_dir)
        shutil.copytree(src_root, new_dir)
        if dest_dir.exists():
            os.replace(dest_dir, old_dir)
        os.replace(new_dir, dest_dir)
        if old_dir.exists():
            shutil.rmtree(old_dir)


def _has_working_swiftc() -> bool:
    """Return True if Xcode / Command Line Tools swiftc is installed without triggering GUI prompts."""
    if not Path("/usr/bin/swiftc").exists():
        return False
    proc = _run(["/usr/bin/xcode-select", "-p"], timeout=5)
    if proc.returncode != 0:
        return False
    dev_dir = proc.stdout.strip()
    return bool(dev_dir) and Path(dev_dir).exists()


def _find_menubar_executable(app_dir: Path) -> Optional[Path]:
    for name in ("Byway", "MihomoMenuBar"):
        cand = app_dir / "Contents/MacOS" / name
        if cand.exists():
            return cand
    return None


def _default_menubar_exec() -> Path:
    primary_app = Path.home() / DEFAULT_MENUBAR_APP_REL
    if (primary_app / "Contents/MacOS/Byway").exists():
        return primary_app / "Contents/MacOS/Byway"
    legacy_app = Path.home() / LEGACY_MENUBAR_APP_REL
    if (legacy_app / "Contents/MacOS/MihomoMenuBar").exists():
        return legacy_app / "Contents/MacOS/MihomoMenuBar"
    return primary_app / "Contents/MacOS/Byway"


def _safe_extract_menubar_zip(
    raw_bytes: bytes,
    dest_app: Path,
    expected_sha256: Optional[str] = None,
) -> Path:
    """Verify and atomically install Byway.app (or legacy MihomoMenuBar.app) from a zip archive."""
    if expected_sha256:
        actual = hashlib.sha256(raw_bytes).hexdigest().lower()
        if actual != expected_sha256.lower():
            raise RuntimeError(f"SHA256 mismatch: expected {expected_sha256}, got {actual}")

    with tempfile.TemporaryDirectory(prefix="byway-menubar-") as td:
        stage = Path(td)
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            for info in zf.infolist():
                target = (stage / info.filename).resolve()
                if not str(target).startswith(str(stage.resolve())):
                    raise RuntimeError(f"Unsafe zip path rejected: {info.filename}")
            zf.extractall(stage)

        src_app: Optional[Path] = None
        for app_name in ("Byway.app", "MihomoMenuBar.app"):
            cand_app = stage / app_name
            if _find_menubar_executable(cand_app) is not None:
                src_app = cand_app
                break
        if src_app is None and _find_menubar_executable(stage) is not None:
            src_app = stage
        if src_app is None:
            for child in stage.iterdir():
                if child.is_dir() and child.name.endswith(".app") and _find_menubar_executable(child) is not None:
                    src_app = child
                    break
        if src_app is None:
            raise RuntimeError("Menu bar archive does not contain Byway.app/Contents/MacOS/Byway")

        dest_app.parent.mkdir(parents=True, exist_ok=True)
        new_app = dest_app.parent / f".{dest_app.name}.new.{os.getpid()}"
        old_app = dest_app.parent / f".{dest_app.name}.old.{os.getpid()}"
        if new_app.exists():
            shutil.rmtree(new_app)
        if old_app.exists():
            shutil.rmtree(old_app)
        shutil.copytree(src_app, new_app)
        exec_bin = _find_menubar_executable(new_app)
        if exec_bin is not None:
            os.chmod(exec_bin, 0o755)
        _run(["/usr/bin/xattr", "-dr", "com.apple.quarantine", str(new_app)], timeout=5)
        if dest_app.exists():
            os.replace(dest_app, old_app)
        os.replace(new_app, dest_app)
        if old_app.exists():
            shutil.rmtree(old_app)
        return dest_app


def _download_prebuilt_menubar(
    dest_app: Path,
    version: str = "latest",
    expected_sha256: Optional[str] = None,
    proxy: Optional[str] = None,
) -> str:
    endpoint = (
        f"{GITHUB_SELF_RELEASES_API}/latest"
        if version == "latest"
        else f"{GITHUB_SELF_RELEASES_API}/tags/{version}"
    )
    req = urllib.request.Request(
        endpoint,
        headers={"Accept": "application/vnd.github+json", "User-Agent": f"mihomoctl/{__version__}"},
    )
    release = json.loads(_urlopen_with_tls(req, timeout=30, proxy=proxy).decode("utf-8"))
    tag = str(release.get("tag_name") or version)
    assets = release.get("assets") or []
    asset = next((a for a in assets if a.get("name") == MENUBAR_RELEASE_ASSET), None)
    if asset is None:
        asset = next(
            (
                a
                for a in assets
                if str(a.get("name") or "").startswith(("Byway", "MihomoMenuBar"))
                and str(a.get("name") or "").endswith(".zip")
            ),
            None,
        )
    if asset is None:
        raise RuntimeError(f"No prebuilt {MENUBAR_RELEASE_ASSET} asset found in release {tag}")

    sha = expected_sha256
    if not sha:
        digest = asset.get("digest") or ""
        if isinstance(digest, str) and digest.startswith("sha256:"):
            sha = digest.split(":", 1)[1].strip()
    if not sha:
        checksum_asset = next((a for a in assets if "checksum" in str(a.get("name") or "").lower() or "sha256" in str(a.get("name") or "").lower()), None)
        if checksum_asset:
            c_req = urllib.request.Request(checksum_asset["browser_download_url"], headers={"User-Agent": f"mihomoctl/{__version__}"})
            c_map = _parse_checksums_txt(_urlopen_with_tls(c_req, timeout=30, proxy=proxy).decode("utf-8"))
            sha = c_map.get(asset["name"])

    print(f"Downloading prebuilt {asset['name']} ({tag}) ...")
    dl_req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": f"mihomoctl/{__version__}"})
    raw = _urlopen_with_tls(dl_req, timeout=120, proxy=proxy)
    _safe_extract_menubar_zip(raw, dest_app, expected_sha256=sha)
    sha_note = "SHA256 verified" if sha else "SHA256 unavailable"
    return f"{tag} ({sha_note})"


def cmd_install_menubar(args: argparse.Namespace) -> int:
    """Build MihomoMenuBar.app locally or install prebuilt Universal Release zip."""
    dest_app = Path(args.dest).expanduser() if getattr(args, "dest", None) else (Path.home() / DEFAULT_MENUBAR_APP_REL)

    if getattr(args, "from_zip", None):
        zip_path = Path(args.from_zip).expanduser()
        if not zip_path.exists():
            _eprint(f"Archive not found: {zip_path}")
            return 1
        _safe_extract_menubar_zip(zip_path.read_bytes(), dest_app, expected_sha256=getattr(args, "sha256", None))
        print(f"Installed menu bar app from archive -> {dest_app}")
    else:
        build_script = REPO_ROOT / "menubar" / "build_menubar.sh"
        prefer_build = bool(getattr(args, "build", False))
        prefer_prebuilt = bool(getattr(args, "prebuilt", False))
        can_build = build_script.exists() and _has_working_swiftc()

        if prefer_build and not can_build:
            _eprint("Cannot compile from source: Xcode Command Line Tools (`swiftc`) not found. Run `xcode-select --install` or omit --build to use prebuilt release.")
            return 1

        if not prefer_prebuilt and can_build:
            env = dict(os.environ)
            env["MENUBAR_APP_DIR"] = str(dest_app)
            proc = subprocess.run(["/bin/bash", str(build_script)], env=env, check=False)
            if proc.returncode != 0:
                _eprint("Local Swift compilation failed.")
                return proc.returncode
        else:
            if not prefer_prebuilt:
                print(f"Xcode Command Line Tools not detected; fetching prebuilt Universal {APP_NAME}.app from GitHub Releases ...")
            info = _download_prebuilt_menubar(
                dest_app=dest_app,
                version=getattr(args, "version", "latest") or "latest",
                expected_sha256=getattr(args, "sha256", None),
                proxy=getattr(args, "proxy", None),
            )
            print(f"Installed prebuilt {dest_app} ({info})")

    if getattr(args, "restart", False) and _is_launchd_loaded(LAUNCHD_MENUBAR_LABEL):
        return cmd_service(argparse.Namespace(action="restart", target="menubar", controller=None, lines=60, clear=False))
    return 0


def _hash_files(paths: List[Path]) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(str(p.name).encode("utf-8"))
        if p.exists():
            h.update(p.read_bytes())
    return h.hexdigest()


def _shell_reload_hint(env: Optional[Dict[str, str]] = None) -> str:
    env_map = os.environ if env is None else env
    shell_name = Path(env_map.get("SHELL", "/bin/zsh")).name
    home = Path(env_map.get("HOME", str(Path.home())))

    def _disp(p: Path) -> str:
        try:
            return f"~/{p.relative_to(home)}"
        except ValueError:
            return str(p)

    if shell_name == "zsh":
        zdotdir = env_map.get("ZDOTDIR")
        rc = Path(zdotdir) / ".zshrc" if zdotdir else home / ".zshrc"
        return f"source {_disp(rc)}"
    if shell_name == "bash":
        for name in (".bash_profile", ".bash_login", ".profile", ".bashrc"):
            cand = home / name
            if cand.exists():
                return f"source {_disp(cand)}"
        return "source ~/.bash_profile"
    if shell_name == "fish":
        xdg = env_map.get("XDG_CONFIG_HOME")
        base = Path(xdg) / "fish" if xdg else home / ".config" / "fish"
        return f"source {_disp(base / 'conf.d' / 'byway.fish')}"
    return "open a new terminal (ensure ~/.local/bin is in your PATH)"


def cmd_upgrade(args: argparse.Namespace) -> int:
    """Safely upgrade Byway (and optionally core/UI) with zero downtime to core."""
    if not (REPO_ROOT / ".git").exists():
        _eprint(
            f"{REPO_ROOT} is not a git repository; re-run the installer (`curl -fsSL https://raw.githubusercontent.com/{GITHUB_SELF_REPO}/main/install.sh | bash`) to upgrade."
        )
        return 1

    git_bin = shutil.which("git") or "/usr/bin/git"
    if not Path(git_bin).exists():
        _eprint("git not found in PATH.")
        return 1

    def _git(*gargs: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
        return _run([git_bin, "-C", str(REPO_ROOT), *gargs], timeout=timeout)

    if args.check:
        fetch = _git("fetch", "--quiet", timeout=30)
        if fetch.returncode != 0:
            _eprint(f"git fetch failed: {(fetch.stderr or fetch.stdout).strip()}")
            return 1
        head = _git("rev-parse", "--short", "HEAD").stdout.strip()
        counts = _git("rev-list", "--left-right", "--count", "HEAD...@{u}")
        if counts.returncode != 0:
            _eprint(f"Current version: {__version__} ({head}); no upstream tracking branch configured.")
            return 1
        parts = counts.stdout.strip().split()
        ahead = int(parts[0]) if len(parts) >= 1 and parts[0].isdigit() else 0
        behind = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
        print(f"Installed: {APP_NAME} {__version__} ({head}) at {REPO_ROOT}")
        if behind == 0:
            note = f" (local is {ahead} commit(s) ahead)" if ahead else ""
            print(f"Up to date{note}.")
        else:
            print(f"Update available: {behind} new commit(s) upstream:")
            log_proc = _git("log", "--oneline", "-n", "10", "HEAD..@{u}")
            if log_proc.stdout.strip():
                for line in log_proc.stdout.strip().splitlines():
                    print(f"  {line}")
            print("Run `byway upgrade` to update safely (zero downtime to core).")
        return 0

    status_proc = _git("status", "--porcelain")
    if status_proc.returncode != 0:
        _eprint(f"git status failed: {(status_proc.stderr or status_proc.stdout).strip()}")
        return 1
    if status_proc.stdout.strip():
        _eprint(
            f"Refusing to pull: {REPO_ROOT} has uncommitted local changes.\n"
            "Commit or stash your changes first, then retry `byway upgrade`."
        )
        return 1

    menubar_files = [
        REPO_ROOT / "menubar" / "BywayMenuBar.swift",
        REPO_ROOT / "menubar" / "MihomoMenuBar.swift",
        REPO_ROOT / "menubar" / "build_menubar.sh",
    ]
    shell_files = [
        REPO_ROOT / "shell" / "proxy.zsh",
        REPO_ROOT / "shell" / "proxy.fish",
    ]
    old_head = _git("rev-parse", "--short", "HEAD").stdout.strip()
    old_mb_hash = _hash_files(menubar_files)
    old_shell_hash = _hash_files(shell_files)

    print(f"Updating {APP_NAME} at {REPO_ROOT} ...")
    pull = _git("pull", "--ff-only", timeout=60)
    if pull.returncode != 0:
        _eprint(f"git pull --ff-only failed:\n{(pull.stderr or pull.stdout).strip()}")
        return 1

    new_head = _git("rev-parse", "--short", "HEAD").stdout.strip()
    new_mb_hash = _hash_files(menubar_files)
    new_shell_hash = _hash_files(shell_files)

    if old_head == new_head:
        print(f"{APP_NAME} toolkit already up to date ({new_head}).")
    else:
        print(f"Updated {APP_NAME}: {old_head} -> {new_head}")
        for rel in ("bin/byway", "bin/mihomoctl", "menubar/build_menubar.sh", "install.sh", "uninstall.sh"):
            p = REPO_ROOT / rel
            if p.exists():
                os.chmod(p, 0o755)

    menubar_app = Path.home() / DEFAULT_MENUBAR_APP_REL
    legacy_menubar_app = Path.home() / LEGACY_MENUBAR_APP_REL
    has_any_menubar = menubar_app.exists() or legacy_menubar_app.exists()
    should_refresh_menubar = not args.no_menubar and (
        bool(args.rebuild_menubar) or (has_any_menubar and old_mb_hash != new_mb_hash)
    )
    if should_refresh_menubar:
        print(f"\nUpdating {APP_NAME}.app ...")
        mb_rc = cmd_install_menubar(
            argparse.Namespace(
                from_zip=None,
                sha256=None,
                build=False,
                prebuilt=False,
                version="latest",
                proxy=args.proxy,
                dest=str(menubar_app),
                restart=True,
            )
        )
        if mb_rc != 0:
            _eprint("Warning: menu bar update failed; core proxy was untouched.")

    if args.core or args.all:
        print("\nUpdating official Mihomo core binary ...")
        c_rc = cmd_install_core(
            argparse.Namespace(version="latest", from_file=None, sha256=None, proxy=args.proxy)
        )
        if c_rc != 0:
            return c_rc
        if _is_launchd_loaded(LAUNCHD_CORE_LABEL):
            print("Note: live core was kept running (zero downtime). Run `byway restart --target core` when convenient to use the new binary.")

    if args.ui or args.all:
        print("\nUpdating offline MetaCubeXD dashboard ...")
        u_rc = cmd_install_ui(argparse.Namespace(from_zip=None, url=None, proxy=args.proxy))
        if u_rc != 0:
            return u_rc

    if old_shell_hash != new_shell_hash:
        print(f"\nShell wrapper updated — reload your current terminal with: {_shell_reload_hint()}")

    return 0


def cmd_install_ui(args: argparse.Namespace) -> int:
    cfg_dir = default_config_dir()
    ensure_private_dir(cfg_dir)
    ui_dir = cfg_dir / "ui"

    if args.from_zip:
        archive_path = Path(args.from_zip).expanduser()
        if not archive_path.exists():
            _eprint(f"Archive not found: {archive_path}")
            return 1
        _safe_extract_archive(archive_path.read_bytes(), archive_path.name, ui_dir)
        print(f"Installed MetaCubeXD UI to {ui_dir}")
        return 0

    proxy = args.proxy if args.proxy is not None else None
    url = args.url or METACUBEXD_ZIP_URL
    print("Downloading MetaCubeXD UI archive ...")
    req = urllib.request.Request(url, headers={"User-Agent": "mihomoctl"})
    raw = _urlopen_with_tls(req, timeout=120, proxy=proxy)
    _safe_extract_archive(raw, url, ui_dir)
    print(f"Installed MetaCubeXD UI to {ui_dir}")
    return 0


SUBSCRIPTION_USER_AGENT = f"mihomoctl/{__version__} (ClashMeta; mihomo)"


def parse_subscription_userinfo(header_value: str) -> Optional[Dict[str, Optional[int]]]:
    """Parse a Clash/Mihomo `Subscription-Userinfo` header into byte/timestamp integers."""
    if not header_value or not isinstance(header_value, str):
        return None
    parsed: Dict[str, int] = {}
    for part in header_value.split(";"):
        item = part.strip()
        if "=" not in item:
            continue
        k, v = item.split("=", 1)
        key = k.strip().lower()
        val_str = v.strip()
        if key not in ("upload", "download", "total", "expire"):
            continue
        try:
            num = int(float(val_str))
        except ValueError:
            continue
        if num >= 0:
            parsed[key] = num
    if not parsed:
        return None
    return {
        "upload": parsed.get("upload", 0),
        "download": parsed.get("download", 0),
        "total": parsed.get("total", 0),
        "expire": parsed.get("expire") if parsed.get("expire") else None,
    }


def format_bytes(num_bytes: int) -> str:
    """Format a byte count using binary IEC units (B, KiB, MiB, GiB, TiB)."""
    value = float(max(0, num_bytes))
    units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    idx = 0
    while value >= 1024.0 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(value)} B"
    if idx <= 2:
        return f"{value:.1f} {units[idx]}"
    return f"{value:.2f} {units[idx]}"


def format_usage_summary(entry: Dict[str, Any]) -> str:
    upload = int(entry.get("upload") or 0)
    download = int(entry.get("download") or 0)
    used = upload + download
    total = int(entry.get("total") or 0)
    if total > 0:
        pct = min(999.9, (used / total) * 100.0)
        summary = f"{format_bytes(used)} / {format_bytes(total)} ({pct:.1f}%)"
    else:
        summary = f"{format_bytes(used)} used"
    expire = entry.get("expire")
    if isinstance(expire, int) and expire > 0:
        exp_str = time.strftime("%Y-%m-%d", time.localtime(expire))
        summary += f" · exp {exp_str}"
    return summary


def load_usage_cache(cfg_dir: Path) -> Dict[str, Any]:
    usage_path = cfg_dir / "usage.json"
    if not usage_path.exists():
        return {"updated_at": 0, "subscriptions": {}}
    try:
        data = json.loads(usage_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("subscriptions"), dict):
            return data
    except Exception:
        pass
    return {"updated_at": 0, "subscriptions": {}}


def save_usage_cache(cfg_dir: Path, entries: Dict[str, Dict[str, Any]]) -> Path:
    ensure_private_dir(cfg_dir)
    existing = load_usage_cache(cfg_dir)
    merged_subs = dict(existing.get("subscriptions") or {})
    merged_subs.update(entries)
    now_ts = int(time.time())
    payload = {
        "updated_at": now_ts,
        "subscriptions": merged_subs,
    }
    usage_path = cfg_dir / "usage.json"
    write_private_file(usage_path, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return usage_path


def _build_usage_entry(sub: Dict[str, Any], info: Dict[str, Optional[int]], now_ts: int) -> Dict[str, Any]:
    return {
        "id": sub["id"],
        "label": sub.get("name_override") or sub["id"],
        "primary": bool(sub.get("primary", False)),
        "upload": int(info.get("upload") or 0),
        "download": int(info.get("download") or 0),
        "total": int(info.get("total") or 0),
        "expire": info.get("expire"),
        "updated_at": now_ts,
    }


def _fetch_one_subscription(
    sub: Dict[str, Any],
    cache_dir: Path,
    timeout: int,
    save_body: bool = True,
) -> Tuple[str, bool, str, Optional[Dict[str, Any]]]:
    sub_id = sub["id"]
    url = sub["url"]
    safe_url = redact_url(url)
    ca_file = sub.get("ca_file")
    insecure = bool(sub.get("insecure_tls", False))
    req = urllib.request.Request(url, headers={"User-Agent": SUBSCRIPTION_USER_AGENT})
    try:
        raw, headers = _urlopen_with_tls_response(
            req, timeout=timeout, ca_file=ca_file, insecure=insecure, proxy=""
        )
        info = parse_subscription_userinfo(headers.get("subscription-userinfo", ""))
        usage_entry = _build_usage_entry(sub, info, int(time.time())) if info else None

        if not save_body:
            if usage_entry:
                return sub_id, True, f"OK {sub_id} ({safe_url}): {format_usage_summary(usage_entry)}", usage_entry
            return sub_id, True, f"OK {sub_id} ({safe_url}): server did not return Subscription-Userinfo", None

        text = raw.decode("utf-8")
        doc = parse_subscription_content(text, sub_id)
        cache_path = cache_dir / f"{sub_id}.yaml"
        write_private_file(cache_path, raw)
        msg = f"OK {sub_id} ({safe_url}): {len(doc['proxies'])} proxy, {len(doc.get('rules') or [])} rules"
        if usage_entry:
            msg += f" | usage: {format_usage_summary(usage_entry)}"
        return sub_id, True, msg, usage_entry
    except Exception as exc:
        err_msg = str(exc)
        # Ensure full token URL never leaks in exception strings.
        if url in err_msg:
            err_msg = err_msg.replace(url, safe_url)
        return sub_id, False, f"FAIL {sub_id} ({safe_url}): {type(exc).__name__}: {err_msg}", None


def cmd_sync(args: argparse.Namespace) -> int:
    cfg_dir = default_config_dir()
    ensure_private_dir(cfg_dir)
    cache_dir = cfg_dir / "sources"
    ensure_private_dir(cache_dir)

    sources = load_sources(cfg_dir)
    subs = sources["subscriptions"]
    failed = 0
    usage_updates: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(subs))) as pool:
        futures = [pool.submit(_fetch_one_subscription, sub, cache_dir, args.timeout, True) for sub in subs]
        for fut in futures:
            sub_id, ok, message, usage_entry = fut.result()
            if ok:
                print(message)
                if usage_entry is not None:
                    usage_updates[sub_id] = usage_entry
            else:
                _eprint(message)
                failed += 1

    if usage_updates:
        save_usage_cache(cfg_dir, usage_updates)

    if failed:
        _eprint(f"{failed} subscription(s) failed; previous cached files were preserved.")
        return 1
    return 0


def _ordered_usage_items(usage_cache: Dict[str, Any]) -> List[Dict[str, Any]]:
    subs = usage_cache.get("subscriptions") or {}
    items = [v for v in subs.values() if isinstance(v, dict)]
    items.sort(key=lambda it: (not bool(it.get("primary")), str(it.get("label") or it.get("id") or "")))
    return items


def cmd_usage(args: argparse.Namespace) -> int:
    """Show subscription monthly data usage from cache or live Subscription-Userinfo headers."""
    cfg_dir = default_config_dir()
    usage_path = cfg_dir / "usage.json"
    should_refresh = bool(args.refresh) or not usage_path.exists()

    if should_refresh:
        if not (cfg_dir / "sources.json").exists():
            _eprint(f"Missing {cfg_dir / 'sources.json'}; run `byway init` first.")
            return 1
        sources = load_sources(cfg_dir)
        subs = sources["subscriptions"]
        cache_dir = cfg_dir / "sources"
        usage_updates: Dict[str, Dict[str, Any]] = {}
        failed = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(subs))) as pool:
            futures = [pool.submit(_fetch_one_subscription, sub, cache_dir, args.timeout, False) for sub in subs]
            for fut in futures:
                sub_id, ok, message, usage_entry = fut.result()
                if ok:
                    if usage_entry is not None:
                        usage_updates[sub_id] = usage_entry
                else:
                    _eprint(message)
                    failed += 1
        if usage_updates:
            save_usage_cache(cfg_dir, usage_updates)
        if failed and not usage_updates and not usage_path.exists():
            return 1

    cache = load_usage_cache(cfg_dir)
    items = _ordered_usage_items(cache)
    if args.json:
        print(json.dumps(cache, ensure_ascii=False, indent=2))
        return 0

    if not items:
        print("No subscription usage data available (provider did not return Subscription-Userinfo header).")
        return 0

    print("=== Subscription Usage ===")
    for item in items:
        label = item.get("label") or item.get("id") or "unknown"
        tag = " [primary]" if item.get("primary") else ""
        upload = int(item.get("upload") or 0)
        download = int(item.get("download") or 0)
        used = upload + download
        total = int(item.get("total") or 0)
        print(f"{label}{tag}: {format_usage_summary(item)}")
        details = [f"up {format_bytes(upload)}", f"down {format_bytes(download)}"]
        if total > 0:
            remaining = max(0, total - used)
            details.append(f"left {format_bytes(remaining)}")
        print(f"  ({', '.join(details)})")

    updated_at = int(cache.get("updated_at") or 0)
    if updated_at > 0:
        print(f"Updated: {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(updated_at))}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    cfg_dir = default_config_dir()
    output_path = Path(args.output).expanduser() if args.output else None
    result = build_config(
        config_dir=cfg_dir,
        port_override=args.port,
        controller_override=args.controller,
        output_path=output_path,
        check_only=args.check_only,
        validate=not args.no_validate,
    )
    action = "Validated (check-only)" if not result["written"] else f"Wrote {result['config_path']}"
    print(f"{action}")
    print(f"  mixed-port: {result['mixed_port']}  controller: {result['controller']}")
    proxies_list = result["proxies"]
    if len(proxies_list) <= 12:
        print(f"  proxies ({len(proxies_list)}): {', '.join(proxies_list)}")
    else:
        preview = ", ".join(proxies_list[:10])
        print(f"  proxies ({len(proxies_list)}): {preview}, ... (+{len(proxies_list) - 10} more)")
    print(f"  groups: {', '.join(result['groups'])}")
    print(f"  rule-providers ({len(result['rule_providers'])}): {', '.join(result['rule_providers'])}")
    print(f"  rules: {result['rules_count']}  dns: {'yes' if result['has_dns'] else 'no'}")
    if result.get("custom_rules_prepend") or result.get("custom_rules_append"):
        print(
            f"  custom rules: +{result.get('custom_rules_prepend', 0)} prepend, "
            f"+{result.get('custom_rules_append', 0)} append"
        )
    if result.get("used_default_rules") or result.get("used_default_dns"):
        parts = []
        if result.get("used_default_rules"):
            parts.append("rules")
        if result.get("used_default_dns"):
            parts.append("dns")
        print(f"  note: primary subscription lacked {' & '.join(parts)}; applied safe built-in defaults")
    return 0


def _render_template(tmpl_path: Path, replacements: Dict[str, str]) -> str:
    content = tmpl_path.read_text(encoding="utf-8")
    for key, val in replacements.items():
        content = content.replace(f"{{{{{key}}}}}", val)
    return content


def _install_launchd_plist(label: str, tmpl_name: str, replacements: Dict[str, str]) -> Path:
    LAUNCH_AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    tmpl_path = REPO_ROOT / "launchd" / tmpl_name
    rendered = _render_template(tmpl_path, replacements)
    dest = LAUNCH_AGENTS_DIR / f"{label}.plist"
    dest.write_text(rendered, encoding="utf-8")
    os.chmod(dest, 0o644)
    return dest


def _bootout_if_loaded(label: str) -> None:
    if _is_launchd_loaded(label):
        _run(["/bin/launchctl", "bootout", f"{_launchd_domain()}/{label}"], timeout=10)


def _bootstrap_plist(plist_path: Path, label: str) -> None:
    if _is_launchd_loaded(label):
        _run(["/bin/launchctl", "kickstart", "-k", f"{_launchd_domain()}/{label}"], timeout=10, check=True)
    else:
        proc = _run(["/bin/launchctl", "bootstrap", _launchd_domain(), str(plist_path)], timeout=10)
        if proc.returncode != 0:
            raise RuntimeError(f"launchctl bootstrap failed: {proc.stderr.strip() or proc.stdout.strip()}")


def cmd_service(args: argparse.Namespace) -> int:
    cfg_dir = default_config_dir()
    mihomo_bin = default_mihomo_bin()
    config_path = cfg_dir / "config.yaml"
    core_log = cfg_dir / "mihomo.log"
    menubar_log = cfg_dir / "menubar.log"
    menubar_exec = _default_menubar_exec()
    core_plist = LAUNCH_AGENTS_DIR / f"{LAUNCHD_CORE_LABEL}.plist"
    menubar_plist = LAUNCH_AGENTS_DIR / f"{LAUNCHD_MENUBAR_LABEL}.plist"

    action = args.action
    if action == "install":
        target = args.target
        if target in ("core", "all"):
            if not config_path.exists():
                _eprint(f"Missing {config_path}; run `byway build` first.")
                return 1
            dest = _install_launchd_plist(
                LAUNCHD_CORE_LABEL,
                "com.user.mihomo.plist.tmpl",
                {
                    "MIHOMO_BIN": str(mihomo_bin),
                    "CONFIG_DIR": str(cfg_dir),
                    "CONFIG_PATH": str(config_path),
                    "LOG_PATH": str(core_log),
                },
            )
            print(f"Installed {dest}")
        if target in ("menubar", "all"):
            if not menubar_exec.exists():
                _eprint(f"Missing {menubar_exec}; run `menubar/build_menubar.sh` first.")
                return 1
            dest = _install_launchd_plist(
                LAUNCHD_MENUBAR_LABEL,
                "com.user.mihomo-menubar.plist.tmpl",
                {
                    "MENUBAR_EXEC": str(menubar_exec),
                    "LOG_PATH": str(menubar_log),
                },
            )
            print(f"Installed {dest}")
        return 0

    if action == "start":
        if args.target in ("core", "all"):
            mixed_port, controller, _ = _runtime_endpoints(cfg_dir)
            ctrl_host, ctrl_port = parse_host_port(controller)
            if not core_plist.exists():
                _eprint(f"Missing {core_plist}; run `byway service install` first.")
                return 1
            if not _is_launchd_loaded(LAUNCHD_CORE_LABEL):
                if is_port_in_use("127.0.0.1", mixed_port):
                    _eprint(f"Port conflict: mixed-port {mixed_port} is already in use. Refusing to start.")
                    return 2
                if is_port_in_use(ctrl_host, ctrl_port):
                    _eprint(f"Port conflict: controller {controller} is already in use. Refusing to start.")
                    return 2
            _bootstrap_plist(core_plist, LAUNCHD_CORE_LABEL)
            print(f"Started {LAUNCHD_CORE_LABEL}")
        if args.target in ("menubar", "all"):
            if menubar_plist.exists():
                _bootstrap_plist(menubar_plist, LAUNCHD_MENUBAR_LABEL)
                print(f"Started {LAUNCHD_MENUBAR_LABEL}")
            elif args.target == "menubar":
                _eprint(f"Missing {menubar_plist}; run `byway service install --target menubar` first.")
                return 1
        return 0

    if action == "stop":
        if args.target in ("core", "all"):
            mixed_port, _, _ = _runtime_endpoints(cfg_dir)
            try:
                sys_proxy = read_system_proxy()
                if proxy_matches_port(sys_proxy, mixed_port):
                    services = _get_all_enabled_services()
                    _disable_proxy_on_services(services, clear_pac=False)
                    print(f"Disabled system proxy pointing to 127.0.0.1:{mixed_port} before stopping core.")
            except Exception as exc:
                _eprint(f"Warning: could not verify/clear system proxy before stop: {exc}")
        if args.target in ("menubar", "all"):
            _bootout_if_loaded(LAUNCHD_MENUBAR_LABEL)
            print(f"Stopped {LAUNCHD_MENUBAR_LABEL}")
        if args.target in ("core", "all"):
            _bootout_if_loaded(LAUNCHD_CORE_LABEL)
            print(f"Stopped {LAUNCHD_CORE_LABEL}")
        return 0

    if action == "restart":
        if args.target in ("core", "all"):
            if not core_plist.exists():
                _eprint(f"Missing {core_plist}; run `byway service install` first.")
                return 1
            if config_path.exists() and mihomo_bin.exists():
                proc = _run([str(mihomo_bin), "-d", str(cfg_dir), "-f", str(config_path), "-t"], timeout=20)
                if proc.returncode != 0:
                    _eprint(f"Config validation failed; refusing restart:\n{proc.stderr or proc.stdout}")
                    return 1
            _bootstrap_plist(core_plist, LAUNCHD_CORE_LABEL)
            print(f"Restarted {LAUNCHD_CORE_LABEL}")
        if args.target in ("menubar", "all"):
            if menubar_plist.exists():
                _bootstrap_plist(menubar_plist, LAUNCHD_MENUBAR_LABEL)
                print(f"Restarted {LAUNCHD_MENUBAR_LABEL}")
            elif args.target == "menubar":
                _eprint(f"Missing {menubar_plist}; run `byway service install --target menubar` first.")
                return 1
        return 0

    if action == "reload":
        _, controller, secret = _runtime_endpoints(cfg_dir, controller_override=args.controller)
        if not config_path.exists():
            _eprint(f"Missing {config_path}")
            return 1
        proc = _run([str(mihomo_bin), "-d", str(cfg_dir), "-f", str(config_path), "-t"], timeout=20)
        if proc.returncode != 0:
            _eprint(f"Config validation failed; refusing hot reload:\n{proc.stderr or proc.stdout}")
            return 1
        status, body = _api_request(
            controller, secret, "PUT", "/configs?force=true", payload={"path": str(config_path)}, timeout=15
        )
        if status in (200, 204):
            print(f"Hot-reloaded {config_path} via {controller}")
            return 0
        _eprint(f"Hot reload failed (HTTP {status}): {body.decode('utf-8', errors='replace')}")
        return 1

    if action == "logs":
        log_path = menubar_log if args.target == "menubar" else core_log
        if args.clear:
            if log_path.exists():
                log_path.write_text("", encoding="utf-8")
            print(f"Truncated {log_path}")
            return 0
        if not log_path.exists():
            print(f"No log file at {log_path}")
            return 0
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        for line in lines[-args.lines :]:
            print(line)
        return 0

    if action == "status":
        print(f"{LAUNCHD_CORE_LABEL}: {'loaded' if _is_launchd_loaded(LAUNCHD_CORE_LABEL) else 'stopped'}")
        print(f"{LAUNCHD_MENUBAR_LABEL}: {'loaded' if _is_launchd_loaded(LAUNCHD_MENUBAR_LABEL) else 'stopped'}")
        return 0

    _eprint(f"Unknown service action: {action}")
    return 2


def cmd_proxy(args: argparse.Namespace) -> int:
    cfg_dir = default_config_dir()
    mixed_port, controller, secret = _runtime_endpoints(
        cfg_dir, port_override=args.port, controller_override=args.controller
    )
    sys_proxy = read_system_proxy()

    if args.action == "status":
        if sys_proxy["enabled"]:
            parts = [f"{k}={h}:{p}" for k, (h, p) in sys_proxy["protocols"].items()]
            if sys_proxy["pac_enabled"]:
                parts.append(f"pac={sys_proxy['pac_url']}")
            state = "ours" if proxy_matches_port(sys_proxy, mixed_port) else "other/conflict"
            print(f"System proxy: ON ({state}) [{', '.join(parts)}]")
        else:
            print("System proxy: OFF (direct)")
        return 0

    if args.action == "on":
        # Double preflight: (1) TCP mixed-port reachable, (2) Controller API returns 200.
        if not is_tcp_reachable("127.0.0.1", mixed_port, timeout=1.0):
            _eprint(f"Preflight failed: proxy port 127.0.0.1:{mixed_port} is not reachable.")
            return 2
        try:
            code, _ = _api_request(controller, secret, "GET", "/version", timeout=3)
        except Exception as exc:
            _eprint(f"Preflight failed: controller {controller} unreachable ({exc}).")
            return 2
        if code != 200:
            _eprint(f"Preflight failed: controller {controller}/version returned HTTP {code}.")
            return 2

        # Conflict circuit breaker: refuse overwriting another client's system proxy.
        if proxy_conflicts_with_port(sys_proxy, mixed_port) and not args.force:
            current_desc = ", ".join(f"{k}={h}:{p}" for k, (h, p) in sys_proxy["protocols"].items())
            if sys_proxy["pac_enabled"]:
                current_desc = (current_desc + ", " if current_desc else "") + f"pac={sys_proxy['pac_url']}"
            _eprint(
                f"Conflict circuit breaker: system proxy is already managed by another endpoint ({current_desc}).\n"
                "Please turn off the System Proxy switch in your existing client (e.g. Clash Verge) first, "
                "keeping it running as a standby fallback, then retry `byway on`."
            )
            return 2

        services = _get_active_physical_services()
        if not services:
            _eprint("No active physical network services detected.")
            return 1
        snap = _snapshot_system_proxy(cfg_dir, sys_proxy, services)
        _enable_proxy_on_services(services, mixed_port, bypass_domains=_effective_bypass_domains(cfg_dir))
        time.sleep(0.1)
        verified = read_system_proxy()
        if not proxy_matches_port(verified, mixed_port):
            _eprint(f"Warning: post-write scutil --proxy verification mismatch: {verified}")
            return 1
        print(f"System proxy ON -> 127.0.0.1:{mixed_port} on {', '.join(services)} (snapshot: {snap})")
        return 0

    if args.action == "off":
        if proxy_conflicts_with_port(sys_proxy, mixed_port) and not args.force:
            _eprint(
                "System proxy points to another client/port; refusing to turn it off. "
                "Use `--force` or `byway rescue` to clear all system proxies."
            )
            return 2
        services = _get_all_enabled_services() if args.force else _get_active_physical_services()
        if not services:
            services = _get_all_enabled_services()
        _disable_proxy_on_services(services, clear_pac=args.force)
        time.sleep(0.1)
        verified = read_system_proxy()
        if verified["enabled"]:
            # Fallback pass across all enabled services (e.g., if a dock interface changed).
            _disable_proxy_on_services(_get_all_enabled_services(), clear_pac=args.force)
            verified = read_system_proxy()
        print(f"System proxy: {'OFF (direct)' if not verified['enabled'] else 'STILL ON - check manually'}")
        return 0 if not verified["enabled"] else 1

    _eprint(f"Unknown proxy action: {args.action}")
    return 2


VALID_RUNTIME_MODES = ("rule", "global", "direct")


def cmd_mode(args: argparse.Namespace) -> int:
    """Get or switch Mihomo runtime routing mode (rule / global / direct) via Controller API."""
    cfg_dir = default_config_dir()
    _, controller, secret = _runtime_endpoints(cfg_dir, controller_override=args.controller)
    target = getattr(args, "mode", None)
    if not target:
        code, body = _api_request(controller, secret, "GET", "/configs", timeout=5)
        if code != 200:
            _eprint(f"API error HTTP {code}: {body.decode('utf-8', errors='replace')}")
            return 1
        current = str(json.loads(body.decode("utf-8")).get("mode") or "unknown").lower()
        print(f"Mode: {current}")
        return 0

    normalized = target.strip().lower()
    if normalized not in VALID_RUNTIME_MODES:
        _eprint(f"Invalid mode {target!r}; expected one of: {', '.join(VALID_RUNTIME_MODES)}")
        return 2
    code, body = _api_request(controller, secret, "PATCH", "/configs", payload={"mode": normalized}, timeout=5)
    if code in (200, 204):
        print(f"Mode -> {normalized}")
        return 0
    _eprint(f"Failed to switch mode (HTTP {code}): {body.decode('utf-8', errors='replace')}")
    return 1


def _validate_rule_syntax(rule: str) -> str:
    cleaned = rule.strip()
    parts = [p.strip() for p in cleaned.split(",")]
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise ConfigError(
            f"Invalid Mihomo rule {rule!r}; expected format like 'DOMAIN-SUFFIX,example.com,DIRECT' or 'MATCH,PROXY'"
        )
    return cleaned


def _apply_and_reload_after_sources_edit(
    cfg_dir: Path,
    original_bytes: bytes,
    no_apply: bool = False,
) -> Tuple[bool, str]:
    """Validate/build config.yaml after editing sources.json; roll back on error and hot-reload if core is up."""
    if no_apply:
        return True, "Saved sources.json (--no-apply; run `byway build && byway reload` when ready)."

    sources_path = cfg_dir / "sources.json"
    mihomo_bin = default_mihomo_bin()
    try:
        build_config(config_dir=cfg_dir, validate=mihomo_bin.exists(), mihomo_bin=mihomo_bin)
    except Exception as exc:
        write_private_file(sources_path, original_bytes)
        return False, f"Build/validation failed (rolled back sources.json): {exc}"

    _, controller, secret = _runtime_endpoints(cfg_dir)
    config_path = cfg_dir / "config.yaml"
    try:
        code, body = _api_request(
            controller, secret, "PUT", "/configs?force=true", payload={"path": str(config_path)}, timeout=10
        )
        if code in (200, 204):
            return True, f"Built {config_path} and hot-reloaded via {controller}."
        return True, f"Built {config_path}, but hot-reload returned HTTP {code}: {body.decode('utf-8', errors='replace')}"
    except Exception:
        return True, f"Built {config_path} (core offline; changes will apply on next start)."


def cmd_rule(args: argparse.Namespace) -> int:
    """Manage custom rules (rules_prepend / rules_append) and bypass_domains in sources.json."""
    cfg_dir = default_config_dir()
    sources = load_sources(cfg_dir)
    sources_path = cfg_dir / "sources.json"
    action = args.rule_action

    if action == "list":
        prepend = sources["rules_prepend"]
        append = sources["rules_append"]
        bypass = sources["bypass_domains"]
        print("=== Custom Rules (sources.json) ===")
        print(f"Prepend ({len(prepend)}):")
        if prepend:
            for idx, r in enumerate(prepend, start=1):
                print(f"  {idx}. {r}")
        else:
            print("  (none)")
        print(f"Append before MATCH ({len(append)}):")
        if append:
            for idx, r in enumerate(append, start=1):
                print(f"  {idx}. {r}")
        else:
            print("  (none)")
        print(f"Custom Bypass Domains ({len(bypass)}):")
        if bypass:
            for idx, d in enumerate(bypass, start=1):
                print(f"  {idx}. {d}")
        else:
            print("  (none; using built-in defaults only)")
        return 0

    if action == "add":
        rule = _validate_rule_syntax(args.rule)
        key = "rules_append" if args.append else "rules_prepend"
        target_list = list(sources[key])
        if rule in target_list:
            print(f"Rule already exists in {key}: {rule}")
            return 0
        original_bytes = sources_path.read_bytes()
        target_list.append(rule)
        sources[key] = target_list
        save_sources(cfg_dir, sources)
        ok, msg = _apply_and_reload_after_sources_edit(cfg_dir, original_bytes, no_apply=args.no_apply)
        if not ok:
            _eprint(msg)
            return 1
        print(f"Added to {key}: {rule}")
        print(msg)
        return 0

    if action == "rm":
        key = "rules_append" if args.append else "rules_prepend"
        target_list = list(sources[key])
        if not target_list:
            _eprint(f"No rules in {key}.")
            return 1
        spec = args.target.strip()
        removed: Optional[str] = None
        if spec.isdigit():
            idx = int(spec) - 1
            if 0 <= idx < len(target_list):
                removed = target_list.pop(idx)
        elif spec in target_list:
            target_list.remove(spec)
            removed = spec
        if removed is None:
            _eprint(f"Rule not found in {key}: {spec!r}")
            return 1
        original_bytes = sources_path.read_bytes()
        sources[key] = target_list
        save_sources(cfg_dir, sources)
        ok, msg = _apply_and_reload_after_sources_edit(cfg_dir, original_bytes, no_apply=args.no_apply)
        if not ok:
            _eprint(msg)
            return 1
        print(f"Removed from {key}: {removed}")
        print(msg)
        return 0

    if action == "bypass":
        sub_action = args.bypass_action or "list"
        custom_bypass = list(sources["bypass_domains"])
        if sub_action == "list":
            print("Built-in bypass domains:")
            print("  " + ", ".join(BYPASS_DOMAINS))
            print("Custom bypass domains:")
            print("  " + (", ".join(custom_bypass) if custom_bypass else "(none)"))
            return 0
        domain = (args.domain or "").strip()
        if not domain:
            _eprint("Usage: byway rule bypass [list|add <domain>|rm <domain>]")
            return 2
        if sub_action == "add":
            if domain in custom_bypass:
                print(f"Bypass domain already exists: {domain}")
                return 0
            custom_bypass.append(domain)
            sources["bypass_domains"] = custom_bypass
            save_sources(cfg_dir, sources)
            print(f"Added custom bypass domain: {domain}")
            print("Note: run `byway on` to re-apply updated bypass domains to active network interfaces.")
            return 0
        if sub_action == "rm":
            if domain not in custom_bypass:
                _eprint(f"Custom bypass domain not found: {domain}")
                return 1
            custom_bypass.remove(domain)
            sources["bypass_domains"] = custom_bypass
            save_sources(cfg_dir, sources)
            print(f"Removed custom bypass domain: {domain}")
            print("Note: run `byway on` to re-apply updated bypass domains to active network interfaces.")
            return 0
        _eprint(f"Unknown bypass action: {sub_action}")
        return 2

    _eprint(f"Unknown rule action: {action}")
    return 2


def cmd_sub(args: argparse.Namespace) -> int:
    """Manage subscriptions in sources.json (manual sync only)."""
    cfg_dir = default_config_dir()
    sources = load_sources(cfg_dir)
    subs: List[Dict[str, Any]] = [dict(s) for s in sources["subscriptions"]]
    action = args.sub_action

    if action == "list":
        cache_dir = cfg_dir / "sources"
        print("=== Subscriptions (sources.json) ===")
        for s in subs:
            tag = " [primary]" if s.get("primary") else ""
            name_note = f"  name={s['name_override']}" if s.get("name_override") else ""
            url_display = s["url"] if args.show_url else redact_url(s["url"])
            cached = (cache_dir / f"{s['id']}.yaml").exists()
            cache_tag = "cached" if cached else "not-synced"
            print(f"- {s['id']}{tag}{name_note}  ({cache_tag})")
            print(f"  url: {url_display}")
        return 0

    if action == "add":
        sub_id = args.id.strip()
        if not SAFE_ID_RE.match(sub_id):
            _eprint(f"Invalid subscription id {sub_id!r}; expected {SAFE_ID_RE.pattern}")
            return 2
        if any(s["id"] == sub_id for s in subs):
            _eprint(f"Subscription id already exists: {sub_id!r}")
            return 1
        url = args.url.strip()
        if not url.startswith(("https://", "http://")):
            _eprint("Subscription URL must start with https:// or http://")
            return 2
        if args.primary:
            for s in subs:
                s["primary"] = False
        entry: Dict[str, Any] = {
            "id": sub_id,
            "url": url,
            "primary": bool(args.primary),
        }
        if args.name:
            entry["name_override"] = args.name.strip()
        if args.insecure_tls:
            entry["insecure_tls"] = True
        if args.ca_file:
            entry["ca_file"] = args.ca_file
        subs.append(entry)
        sources["subscriptions"] = subs
        save_sources(cfg_dir, sources)
        print(f"Added subscription {sub_id!r} ({redact_url(url)}).")
        print("Next: run `byway sync && byway build && byway reload` to pull and activate it.")
        return 0

    if action == "rm":
        sub_id = args.id.strip()
        target = next((s for s in subs if s["id"] == sub_id), None)
        if target is None:
            _eprint(f"Subscription not found: {sub_id!r}")
            return 1
        if len(subs) == 1:
            _eprint("Cannot remove the only remaining subscription.")
            return 1
        if target.get("primary"):
            _eprint(
                f"Subscription {sub_id!r} is currently primary. "
                "Run `byway sub set-primary <other-id>` first."
            )
            return 1
        sources["subscriptions"] = [s for s in subs if s["id"] != sub_id]
        save_sources(cfg_dir, sources)
        cache_path = cfg_dir / "sources" / f"{sub_id}.yaml"
        if not args.keep_cache and cache_path.exists():
            try:
                cache_path.unlink()
            except OSError:
                pass
        print(f"Removed subscription {sub_id!r}.")
        print("Next: run `byway build && byway reload` to update active config.")
        return 0

    if action == "set-primary":
        sub_id = args.id.strip()
        if not any(s["id"] == sub_id for s in subs):
            _eprint(f"Subscription not found: {sub_id!r}")
            return 1
        for s in subs:
            s["primary"] = s["id"] == sub_id
        sources["subscriptions"] = subs
        save_sources(cfg_dir, sources)
        print(f"Primary subscription -> {sub_id!r}")
        print("Next: run `byway build && byway reload` to apply baseline rules/DNS from the new primary.")
        return 0

    if action == "rename":
        sub_id = args.id.strip()
        target = next((s for s in subs if s["id"] == sub_id), None)
        if target is None:
            _eprint(f"Subscription not found: {sub_id!r}")
            return 1
        if args.clear:
            target.pop("name_override", None)
            msg = f"Cleared name_override for {sub_id!r}."
        else:
            if not args.name or not args.name.strip():
                _eprint("Provide a new name_override or pass --clear.")
                return 2
            target["name_override"] = args.name.strip()
            msg = f"Set name_override for {sub_id!r} -> {target['name_override']!r}."
        sources["subscriptions"] = subs
        save_sources(cfg_dir, sources)
        print(msg)
        print("Next: run `byway build && byway reload` to apply node renaming.")
        return 0

    _eprint(f"Unknown sub action: {action}")
    return 2


def cmd_group(args: argparse.Namespace) -> int:
    cfg_dir = default_config_dir()
    _, controller, secret = _runtime_endpoints(cfg_dir, controller_override=args.controller)
    if args.action == "list":
        code, body = _api_request(controller, secret, "GET", "/proxies", timeout=5)
        if code != 200:
            _eprint(f"API error HTTP {code}: {body.decode('utf-8', errors='replace')}")
            return 1
        proxies = json.loads(body.decode("utf-8")).get("proxies", {})
        for name, info in proxies.items():
            if info.get("type") in ("Selector", "Fallback", "URLTest", "LoadBalance"):
                now = info.get("now", "")
                options = ", ".join(info.get("all", []))
                print(f"{name} ({info.get('type')}): now={now}  [{options}]")
        return 0

    if args.action == "select":
        if not args.group_name or not args.node_name:
            _eprint("Usage: byway group select <group> <node>")
            return 2
        encoded = urllib.parse.quote(args.group_name, safe="")
        code, body = _api_request(
            controller, secret, "PUT", f"/proxies/{encoded}", payload={"name": args.node_name}, timeout=5
        )
        if code in (200, 204):
            print(f"Selected {args.group_name} -> {args.node_name}")
            return 0
        _eprint(f"Failed to select node (HTTP {code}): {body.decode('utf-8', errors='replace')}")
        return 1

    _eprint(f"Unknown group action: {args.action}")
    return 2


def cmd_delay(args: argparse.Namespace) -> int:
    cfg_dir = default_config_dir()
    _, controller, secret = _runtime_endpoints(cfg_dir, controller_override=args.controller)
    group_name = args.group or GROUP_PROXY
    encoded = urllib.parse.quote(group_name, safe="")
    qs = urllib.parse.urlencode({"url": args.url, "timeout": str(args.timeout)})
    code, body = _api_request(controller, secret, "GET", f"/group/{encoded}/delay?{qs}", timeout=max(10, args.timeout // 1000 + 5))
    if code == 200:
        data = json.loads(body.decode("utf-8"))
        for node, ms in sorted(data.items(), key=lambda kv: kv[1]):
            print(f"{node}: {ms} ms")
        return 0
    _eprint(f"Delay test failed (HTTP {code}): {body.decode('utf-8', errors='replace')}")
    return 1


def _resolve_proxy_chain(proxies: Dict[str, Any], group_name: str, max_depth: int = 8) -> List[str]:
    """Follow nested Mihomo group selections from group_name down to the active leaf."""
    start = proxies.get(group_name)
    if not isinstance(start, dict):
        return []
    curr = start.get("now")
    chain: List[str] = []
    visited = {group_name}
    while isinstance(curr, str) and curr and len(chain) < max_depth:
        chain.append(curr)
        if curr in visited:
            break
        visited.add(curr)
        nxt = proxies.get(curr)
        if isinstance(nxt, dict) and isinstance(nxt.get("now"), str) and nxt.get("now"):
            curr = nxt["now"]
        else:
            break
    return chain


def _collect_status(
    cfg_dir: Path,
    port_override: Optional[int] = None,
    controller_override: Optional[str] = None,
) -> Dict[str, Any]:
    mixed_port, controller, secret = _runtime_endpoints(cfg_dir, port_override, controller_override)
    sys_proxy = read_system_proxy()
    api_ok = False
    version = None
    mode = None
    proxy_now = None
    proxy_chain: List[str] = []
    final_now = None
    try:
        code, body = _api_request(controller, secret, "GET", "/version", timeout=2)
        if code == 200:
            api_ok = True
            version = json.loads(body.decode("utf-8")).get("version")
            ccode, cbody = _api_request(controller, secret, "GET", "/configs", timeout=2)
            if ccode == 200:
                mode = str(json.loads(cbody.decode("utf-8")).get("mode") or "").lower() or None
            pcode, pbody = _api_request(controller, secret, "GET", "/proxies", timeout=2)
            if pcode == 200:
                proxies = json.loads(pbody.decode("utf-8")).get("proxies", {})
                proxy_now = proxies.get(GROUP_PROXY, {}).get("now")
                proxy_chain = _resolve_proxy_chain(proxies, GROUP_PROXY)
                final_now = proxies.get(GROUP_FINAL, {}).get("now")
    except Exception:
        api_ok = False

    return {
        "mixed_port": mixed_port,
        "controller": controller,
        "core_running": api_ok,
        "core_version": version,
        "mode": mode,
        "port_reachable": is_tcp_reachable("127.0.0.1", mixed_port, timeout=0.4),
        "launchd_core": _is_launchd_loaded(LAUNCHD_CORE_LABEL),
        "launchd_menubar": _is_launchd_loaded(LAUNCHD_MENUBAR_LABEL),
        "system_proxy_enabled": sys_proxy["enabled"],
        "system_proxy_ours": proxy_matches_port(sys_proxy, mixed_port),
        "system_proxy_conflict": proxy_conflicts_with_port(sys_proxy, mixed_port),
        "system_proxy_protocols": {k: f"{h}:{p}" for k, (h, p) in sys_proxy["protocols"].items()},
        "proxy_now": proxy_now,
        "proxy_chain": proxy_chain,
        "proxy_leaf": proxy_chain[-1] if proxy_chain else proxy_now,
        "final_now": final_now,
        "usage": load_usage_cache(cfg_dir),
    }


def cmd_status(args: argparse.Namespace) -> int:
    cfg_dir = default_config_dir()
    st = _collect_status(cfg_dir, port_override=args.port, controller_override=args.controller)
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0
    print(f"Core: {'running' if st['core_running'] else 'stopped'} ({st['core_version'] or 'n/a'})")
    print(f"Ports: mixed={st['mixed_port']} ({'up' if st['port_reachable'] else 'down'}), controller={st['controller']}")
    print(f"LaunchAgents: core={'loaded' if st['launchd_core'] else 'unloaded'}, menubar={'loaded' if st['launchd_menubar'] else 'unloaded'}")
    if st["system_proxy_enabled"]:
        tag = "ours" if st["system_proxy_ours"] else "CONFLICT"
        print(f"System proxy: ON ({tag}) {st['system_proxy_protocols']}")
    else:
        print("System proxy: OFF (direct)")
    if st["core_running"]:
        mode_part = f"Mode: {st['mode']}  " if st.get("mode") else ""
        chain = st.get("proxy_chain") or []
        proxy_display = " -> ".join(chain) if len(chain) > 1 else st["proxy_now"]
        print(f"{mode_part}Selection: {GROUP_PROXY}={proxy_display}  {GROUP_FINAL}={st['final_now']}")
    usage_items = _ordered_usage_items(st.get("usage") or {})
    if usage_items:
        parts = [f"{it.get('label') or it.get('id')}: {format_usage_summary(it)}" for it in usage_items]
        print(f"Usage: {' | '.join(parts)}")
    return 0


def _check_file_mode_0600(path: Path) -> Tuple[bool, str]:
    if not path.exists():
        return False, "missing"
    mode = stat.S_IMODE(path.stat().st_mode)
    return mode == 0o600, oct(mode)


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg_dir = default_config_dir()
    mihomo_bin = default_mihomo_bin()
    issues = 0

    print(f"=== {APP_NAME} Doctor ===")
    if mihomo_bin.exists():
        proc = _run([str(mihomo_bin), "-v"], timeout=5)
        ver = (proc.stdout or proc.stderr).strip().splitlines()[0] if proc.returncode == 0 else "error"
        print(f"[OK] Core binary: {mihomo_bin} ({ver})")
    else:
        print(f"[FAIL] Core binary missing: {mihomo_bin}")
        issues += 1

    for fname in ("sources.json", "secret", "config.yaml"):
        ok, mode = _check_file_mode_0600(cfg_dir / fname)
        if ok:
            print(f"[OK] Permissions {fname}: {mode}")
        else:
            print(f"[WARN] Permissions {fname}: {mode} (expected 0o600)")
            if mode == "missing":
                issues += 1

    st = _collect_status(cfg_dir, port_override=args.port, controller_override=args.controller)
    print(f"[{'OK' if st['core_running'] else 'FAIL'}] Controller API ({st['controller']}): {'up' if st['core_running'] else 'down'}")
    if not st["core_running"]:
        issues += 1
    print(f"[{'OK' if st['port_reachable'] else 'FAIL'}] Mixed port ({st['mixed_port']}): {'up' if st['port_reachable'] else 'down'}")
    if not st["port_reachable"]:
        issues += 1
    if st["system_proxy_conflict"]:
        print(f"[WARN] System proxy points to another endpoint: {st['system_proxy_protocols']}")
    elif st["system_proxy_ours"]:
        print(f"[OK] System proxy points to 127.0.0.1:{st['mixed_port']}")
    else:
        print("[INFO] System proxy is OFF (direct)")

    if st["core_running"]:
        _, controller, secret = _runtime_endpoints(cfg_dir, args.port, args.controller)
        try:
            ui_code, _ = _api_request(controller, "", "GET", "/ui/", timeout=3)
            print(f"[{'OK' if ui_code == 200 else 'FAIL'}] Offline MetaCubeXD (/ui/): HTTP {ui_code}")
            if ui_code != 200:
                issues += 1
        except Exception as exc:
            print(f"[FAIL] Offline MetaCubeXD (/ui/): {exc}")
            issues += 1

        try:
            r_code, r_body = _api_request(controller, secret, "GET", "/providers/rules", timeout=5)
            if r_code == 200:
                providers = json.loads(r_body.decode("utf-8")).get("providers", {})
                print(f"[OK] Rule providers loaded: {len(providers)}")
                for name, info in sorted(providers.items()):
                    print(f"     - {name}: {info.get('ruleCount', 0)} rules ({info.get('behavior', '')})")
            else:
                print(f"[WARN] /providers/rules HTTP {r_code}")
        except Exception as exc:
            print(f"[WARN] /providers/rules failed: {exc}")

    if not args.skip_network and st["port_reachable"]:
        proxy_url = f"http://127.0.0.1:{st['mixed_port']}"
        probes = [
            ("https://github.com", "github.com"),
            ("https://www.zhihu.com", "zhihu.com"),
            ("http://captive.apple.com/hotspot-detect.html", "captive.apple.com"),
        ]
        for url, label in probes:
            proc = _run(
                [
                    "/usr/bin/curl",
                    "-sS",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code} %{time_total}s",
                    "-x",
                    proxy_url,
                    "--max-time",
                    "10",
                    url,
                ],
                timeout=12,
            )
            if proc.returncode == 0:
                print(f"[OK] Probe {label}: {proc.stdout.strip()}")
            else:
                print(f"[FAIL] Probe {label}: {proc.stderr.strip()}")
                issues += 1

    return 0 if issues == 0 else 1


def cmd_rescue(_args: argparse.Namespace) -> int:
    """Emergency fallback: unload com.user.mihomo* agents and clear all system proxies."""
    print(f"=== {APP_NAME} Rescue ===")
    for label in (LAUNCHD_MENUBAR_LABEL, LAUNCHD_CORE_LABEL):
        try:
            _bootout_if_loaded(label)
            print(f"Unloaded (if present): {label}")
        except Exception as exc:
            _eprint(f"Warning unloading {label}: {exc}")

    try:
        services = _get_all_enabled_services()
        _disable_proxy_on_services(services, clear_pac=True)
        print(f"Cleared system proxies on: {', '.join(services) or '(none)'}")
    except Exception as exc:
        _eprint(f"Warning clearing system proxies: {exc}")

    try:
        proc = _run(["/usr/sbin/scutil", "--proxy"], timeout=5)
        print("\nCurrent scutil --proxy:")
        print(proc.stdout.strip())
    except Exception as exc:
        _eprint(f"Warning reading scutil --proxy: {exc}")

    try:
        pgrep = _run(["/usr/bin/pgrep", "-lf", "clash-verge|verge-mihomo"], timeout=5)
        cv_procs = [line.strip() for line in pgrep.stdout.splitlines() if line.strip()]
        cv_port_up = is_tcp_reachable("127.0.0.1", 7897, timeout=0.3)
        if cv_procs or cv_port_up:
            print(
                f"\nClash Verge standby status: processes={len(cv_procs)}, "
                f"port 7897={'listening' if cv_port_up else 'not listening'}"
            )
    except Exception:
        pass

    print("\nNetwork is reset to DIRECT. You can re-enable another proxy client or restart mihomo when ready.")
    return 0


def _copy_to_clipboard(text: str) -> bool:
    """Copy text to macOS clipboard via pbcopy without leaking to stdout/args."""
    if not Path("/usr/bin/pbcopy").exists():
        return False
    proc = subprocess.run(
        ["/usr/bin/pbcopy"],
        input=text,
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )
    return proc.returncode == 0


def cmd_ui(args: argparse.Namespace) -> int:
    """Open clean MetaCubeXD URL (no secret in URL/history) and copy secret to clipboard."""
    cfg_dir = default_config_dir()
    _, controller, secret = _runtime_endpoints(cfg_dir, controller_override=args.controller)
    ui_url = format_controller_url(controller) + "/ui"

    copied = False
    if secret and not args.no_copy:
        copied = _copy_to_clipboard(secret)

    if args.print_only:
        print(ui_url)
    else:
        proc = _run(["/usr/bin/open", ui_url], timeout=5)
        if proc.returncode != 0:
            _eprint(f"Failed to open browser for {ui_url}: {proc.stderr.strip()}")
            return 1
        print(f"Opened {ui_url}")

    if secret and not args.no_copy:
        if copied:
            print("Controller secret copied to clipboard (press Cmd+V in MetaCubeXD Endpoint Setup; only needed once).")
        else:
            print(f"Could not copy secret automatically; read it from {cfg_dir / 'secret'}.")
    elif not secret:
        print(f"Note: no secret found at {cfg_dir / 'secret'} (run `byway build` to generate one).")
    return 0


def _prompt(text: str, default: Optional[str] = None) -> str:
    suffix = f" [{default}]" if default is not None else ""
    raw = input(f"{text}{suffix}: ").strip()
    if not raw and default is not None:
        return default
    return raw


def _prompt_yes_no(text: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    raw = input(f"{text} [{hint}]: ").strip().lower()
    if not raw:
        return default
    return raw in ("y", "yes")


def _slugify_sub_id(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", raw.strip()).strip("-")
    return cleaned or fallback


def cmd_init(args: argparse.Namespace) -> int:
    """Interactive first-time setup wizard for ~/.config/mihomo."""
    cfg_dir = default_config_dir()
    ensure_private_dir(cfg_dir)
    sources_path = cfg_dir / "sources.json"

    print(f"=== {APP_NAME} Setup Wizard ===")
    print(f"Config directory: {cfg_dir} (0700)")

    write_sources = True
    if sources_path.exists() and not args.force:
        if args.non_interactive:
            write_sources = False
            print(f"Keeping existing {sources_path} (pass --force to overwrite).")
        else:
            write_sources = _prompt_yes_no(f"{sources_path} already exists. Overwrite it?", default=False)

    if write_sources:
        if args.non_interactive:
            if not args.sub_url:
                _eprint("--non-interactive requires at least one --sub-url when creating sources.json")
                return 2
            mixed_port = args.port or 7890
            controller = args.controller or "127.0.0.1:9090"
            parse_host_port(controller)
            subs: List[Dict[str, Any]] = []
            for idx, url in enumerate(args.sub_url, start=1):
                if not url.startswith(("https://", "http://")):
                    _eprint(f"Invalid subscription URL (must start with http:// or https://): {redact_url(url)}")
                    return 2
                entry: Dict[str, Any] = {
                    "id": f"sub-{idx}",
                    "url": url,
                    "primary": idx == 1,
                }
                subs.append(entry)
        else:
            port_str = _prompt("Local mixed proxy port (HTTP + SOCKS5)", default=str(args.port or 7890))
            try:
                mixed_port = int(port_str)
                if not (1 <= mixed_port <= 65535):
                    raise ValueError
            except ValueError:
                _eprint(f"Invalid port: {port_str}")
                return 2

            controller = _prompt("Local Controller API address", default=args.controller or "127.0.0.1:9090")
            parse_host_port(controller)

            subs = []
            print("\nAdd one or more Clash/Mihomo YAML subscription URLs.")
            print("The first subscription is marked primary (provides baseline rules & DNS).")
            idx = 1
            while True:
                url = _prompt(f"Subscription #{idx} URL (https://...)")
                if not url:
                    if subs:
                        break
                    _eprint("At least one subscription URL is required.")
                    continue
                if not url.startswith(("https://", "http://")):
                    _eprint("URL must start with https:// or http://")
                    continue
                default_id = f"sub-{idx}"
                sub_id = _slugify_sub_id(_prompt("  Short ID (letters/digits/.-_)", default=default_id), default_id)
                while any(s["id"] == sub_id for s in subs):
                    sub_id = f"{sub_id}-{idx}"
                name_override = _prompt("  Optional node name override/prefix (leave blank to keep original)", default="")
                entry = {
                    "id": sub_id,
                    "url": url,
                    "primary": idx == 1,
                }
                if name_override:
                    entry["name_override"] = name_override
                subs.append(entry)
                idx += 1
                if not _prompt_yes_no("Add another subscription?", default=False):
                    break

        sources_payload = {
            "mixed_port": mixed_port,
            "controller": controller,
            "log_level": "warning",
            "subscriptions": subs,
            "proxy_providers": {},
        }
        write_private_file(sources_path, (json.dumps(sources_payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        print(f"Wrote {sources_path} (0600)")

    # Validate sources.json before continuing.
    load_sources(cfg_dir)

    mihomo_bin = default_mihomo_bin()
    if not args.skip_download:
        if not mihomo_bin.exists():
            print("\nInstalling official Mihomo core ...")
            rc = cmd_install_core(argparse.Namespace(version="latest", from_file=None, sha256=None, proxy=args.proxy))
            if rc != 0:
                return rc
        else:
            print(f"\nCore binary already installed: {mihomo_bin}")

        ui_index = cfg_dir / "ui" / "index.html"
        if not ui_index.exists():
            print("\nInstalling offline MetaCubeXD dashboard ...")
            rc = cmd_install_ui(argparse.Namespace(from_zip=None, url=None, proxy=args.proxy))
            if rc != 0:
                return rc
        else:
            print(f"Offline MetaCubeXD UI already installed: {cfg_dir / 'ui'}")

        print("\nSyncing subscriptions ...")
        rc = cmd_sync(argparse.Namespace(timeout=25))
        if rc != 0:
            return rc

        print("\nBuilding and validating config.yaml ...")
        rc = cmd_build(
            argparse.Namespace(
                check_only=False,
                port=None,
                controller=None,
                output=None,
                no_validate=not mihomo_bin.exists(),
            )
        )
        if rc != 0:
            return rc

    if not args.skip_menubar:
        can_build = (REPO_ROOT / "menubar" / "build_menubar.sh").exists() and _has_working_swiftc()
        prompt_text = (
            f"\nBuild native Swift menu bar app (~/Applications/{APP_NAME}.app)?"
            if can_build
            else f"\nInstall prebuilt Universal menu bar app from GitHub Releases (~/Applications/{APP_NAME}.app)?"
        )
        install_mb = True if args.non_interactive else _prompt_yes_no(prompt_text, default=True)
        if install_mb:
            mb_rc = cmd_install_menubar(
                argparse.Namespace(
                    from_zip=None,
                    sha256=None,
                    build=False,
                    prebuilt=not can_build,
                    version="latest",
                    proxy=args.proxy,
                    dest=None,
                    restart=False,
                )
            )
            if mb_rc != 0:
                _eprint("Warning: menu bar installation failed; you can retry later with `byway install-menubar`.")

    if not args.skip_service and (cfg_dir / "config.yaml").exists() and mihomo_bin.exists():
        do_svc = False if args.non_interactive else _prompt_yes_no("\nInstall and start background LaunchAgents now?", default=True)
        if do_svc:
            menubar_exec = _default_menubar_exec()
            target = "all" if menubar_exec.exists() else "core"
            rc = cmd_service(argparse.Namespace(action="install", target=target, controller=None, lines=60, clear=False))
            if rc == 0:
                cmd_service(argparse.Namespace(action="start", target=target, controller=None, lines=60, clear=False))

    print("\nSetup complete! Next steps:")
    print(f"  1. Reload your shell: {_shell_reload_hint()}")
    print("  2. Turn off System Proxy in any existing proxy GUI (if running)")
    print("  3. Enable proxy: byway on && byway doctor")
    print("  4. Open MetaCubeXD panel: byway ui  (secret will be copied to clipboard automatically)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    prog_name = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else "byway"
    if prog_name not in ("byway", "mihomoctl"):
        prog_name = "byway"
    parser = argparse.ArgumentParser(
        prog=prog_name,
        description=f"{APP_NAME} — Fast, silent, native proxy routing for macOS (powered by Mihomo)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Interactive first-time setup wizard")
    p_init.add_argument("--force", action="store_true", help="Overwrite existing sources.json without prompting")
    p_init.add_argument("--non-interactive", action="store_true", help="Run without interactive prompts")
    p_init.add_argument("--sub-url", action="append", help="Subscription URL (repeatable with --non-interactive)")
    p_init.add_argument("--port", type=int, help="Local mixed proxy port (default 7890)")
    p_init.add_argument("--controller", help="Controller host:port (default 127.0.0.1:9090)")
    p_init.add_argument("--proxy", help="Optional HTTP(S) proxy URL for downloading core/UI")
    p_init.add_argument("--skip-download", action="store_true", help="Only write sources.json; skip core/UI/sync/build")
    p_init.add_argument("--skip-menubar", action="store_true", help="Skip Swift menu bar compilation")
    p_init.add_argument("--skip-service", action="store_true", help="Skip LaunchAgent installation and start")
    p_init.set_defaults(func=cmd_init)

    p_open_ui = sub.add_parser("ui", help="Open MetaCubeXD dashboard and copy secret to clipboard")
    p_open_ui.add_argument("--controller", help="Override controller host:port")
    p_open_ui.add_argument("--no-copy", action="store_true", help="Do not copy controller secret to clipboard")
    p_open_ui.add_argument("--print-only", action="store_true", help="Print URL instead of opening browser")
    p_open_ui.set_defaults(func=cmd_ui)

    p_core = sub.add_parser("install-core", help="Install or update official mihomo binary")
    p_core.add_argument("--version", default="latest", help="Release tag or 'latest'")
    p_core.add_argument("--from-file", help="Install from local .gz archive")
    p_core.add_argument("--sha256", help="Expected SHA256 digest")
    p_core.add_argument("--proxy", help="Optional HTTP(S) proxy URL for download")
    p_core.set_defaults(func=cmd_install_core)

    p_ui = sub.add_parser("install-ui", help="Install offline MetaCubeXD dashboard")
    p_ui.add_argument("--from-zip", help="Install from local .zip or .tgz archive")
    p_ui.add_argument("--url", help="Custom archive URL")
    p_ui.add_argument("--proxy", help="Optional HTTP(S) proxy URL for download")
    p_ui.set_defaults(func=cmd_install_ui)

    p_mb = sub.add_parser("install-menubar", help="Build or download Universal Byway.app")
    p_mb.add_argument("--from-zip", help="Install from local Byway-universal.zip archive")
    p_mb.add_argument("--sha256", help="Expected SHA256 digest for archive verification")
    p_mb.add_argument("--build", action="store_true", help="Force compiling locally from Swift source")
    p_mb.add_argument("--prebuilt", action="store_true", help="Download prebuilt Universal app from GitHub Releases")
    p_mb.add_argument("--version", default="latest", help="Release tag or 'latest' when using --prebuilt")
    p_mb.add_argument("--proxy", help="Optional HTTP(S) proxy URL for download")
    p_mb.add_argument("--dest", help="Custom destination .app path")
    p_mb.add_argument("--restart", action="store_true", help="Restart com.user.mihomo-menubar LaunchAgent if loaded")
    p_mb.set_defaults(func=cmd_install_menubar)

    p_upg = sub.add_parser("upgrade", help="Safely upgrade Byway (and optionally core/UI)")
    p_upg.add_argument("--check", action="store_true", help="Only check for upstream updates without modifying files")
    p_upg.add_argument("--core", action="store_true", help="Also download latest official mihomo core binary")
    p_upg.add_argument("--ui", action="store_true", help="Also update offline MetaCubeXD dashboard")
    p_upg.add_argument("--all", action="store_true", help="Upgrade Byway, core binary, and offline UI")
    p_upg.add_argument("--no-menubar", action="store_true", help="Skip rebuilding/restarting Byway.app")
    p_upg.add_argument("--rebuild-menubar", action="store_true", help="Force rebuilding/reinstalling Byway.app")
    p_upg.add_argument("--proxy", help="Optional HTTP(S) proxy URL for downloads")
    p_upg.set_defaults(func=cmd_upgrade)

    p_sync = sub.add_parser("sync", help="Fetch subscriptions from sources.json into local cache")
    p_sync.add_argument("--timeout", type=int, default=20)
    p_sync.set_defaults(func=cmd_sync)

    p_usage = sub.add_parser("usage", help="Show subscription monthly traffic quota and usage")
    p_usage.add_argument("--refresh", action="store_true", help="Fetch fresh Subscription-Userinfo headers now")
    p_usage.add_argument("--json", action="store_true", help="Output raw usage cache as JSON")
    p_usage.add_argument("--timeout", type=int, default=15, help="HTTP timeout in seconds when refreshing")
    p_usage.set_defaults(func=cmd_usage)

    p_build = sub.add_parser("build", help="Merge cached subscriptions and validate config.yaml")
    p_build.add_argument("--check-only", action="store_true", help="Validate without replacing config.yaml")
    p_build.add_argument("--port", type=int, help="Override mixed-port")
    p_build.add_argument("--controller", help="Override external-controller host:port")
    p_build.add_argument("--output", help="Custom output config path")
    p_build.add_argument("--no-validate", action="store_true", help="Skip mihomo -t validation")
    p_build.set_defaults(func=cmd_build)

    p_svc = sub.add_parser("service", help="Manage user LaunchAgents")
    p_svc.add_argument("action", choices=["install", "start", "stop", "restart", "reload", "logs", "status"])
    p_svc.add_argument("--target", choices=["core", "menubar", "all"], default="core")
    p_svc.add_argument("--controller", help="Override controller host:port for reload")
    p_svc.add_argument("--lines", type=int, default=60)
    p_svc.add_argument("--clear", action="store_true")
    p_svc.set_defaults(func=cmd_service)

    p_proxy = sub.add_parser("proxy", help="Manage macOS system proxy safely")
    p_proxy.add_argument("action", choices=["on", "off", "status"])
    p_proxy.add_argument("--force", action="store_true", help="Override conflict circuit breaker")
    p_proxy.add_argument("--port", type=int, help="Override expected mixed-port")
    p_proxy.add_argument("--controller", help="Override expected controller host:port")
    p_proxy.set_defaults(func=cmd_proxy)

    p_mode = sub.add_parser("mode", help="Show or switch routing mode (rule / global / direct)")
    p_mode.add_argument("mode", nargs="?", choices=list(VALID_RUNTIME_MODES), help="Target routing mode")
    p_mode.add_argument("--controller", help="Override controller host:port")
    p_mode.set_defaults(func=cmd_mode)

    p_rule = sub.add_parser("rule", help="Manage custom rules and bypass domains in sources.json")
    rule_sub = p_rule.add_subparsers(dest="rule_action", required=True)
    p_rule_list = rule_sub.add_parser("list", help="List custom rules and bypass domains")
    p_rule_list.set_defaults(func=cmd_rule)

    p_rule_add = rule_sub.add_parser("add", help="Add a custom Mihomo rule (prepended by default)")
    p_rule_add.add_argument("rule", help="Rule string, e.g. 'DOMAIN-SUFFIX,openai.com,PROXY'")
    p_rule_add.add_argument("--append", action="store_true", help="Insert before MATCH instead of prepending")
    p_rule_add.add_argument("--no-apply", action="store_true", help="Only edit sources.json; skip build & reload")
    p_rule_add.set_defaults(func=cmd_rule)

    p_rule_rm = rule_sub.add_parser("rm", help="Remove a custom rule by exact text or 1-based index")
    p_rule_rm.add_argument("target", help="Exact rule string or 1-based index from `rule list`")
    p_rule_rm.add_argument("--append", action="store_true", help="Remove from rules_append instead of rules_prepend")
    p_rule_rm.add_argument("--no-apply", action="store_true", help="Only edit sources.json; skip build & reload")
    p_rule_rm.set_defaults(func=cmd_rule)

    p_rule_bypass = rule_sub.add_parser("bypass", help="Manage custom macOS system proxy bypass domains")
    p_rule_bypass.add_argument("bypass_action", nargs="?", default="list", choices=["list", "add", "rm"])
    p_rule_bypass.add_argument("domain", nargs="?", help="Domain or CIDR to add/remove")
    p_rule_bypass.set_defaults(func=cmd_rule)

    p_sub = sub.add_parser("sub", help="Manage subscriptions in sources.json")
    sub_sub = p_sub.add_subparsers(dest="sub_action", required=True)
    p_sub_list = sub_sub.add_parser("list", help="List configured subscriptions")
    p_sub_list.add_argument("--show-url", action="store_true", help="Show full unredacted subscription URLs")
    p_sub_list.set_defaults(func=cmd_sub)

    p_sub_add = sub_sub.add_parser("add", help="Add a subscription to sources.json")
    p_sub_add.add_argument("id", help="Short unique subscription ID (letters/digits/.-_)")
    p_sub_add.add_argument("url", help="Clash/Mihomo YAML subscription URL")
    p_sub_add.add_argument("--name", help="Optional node name override / prefix")
    p_sub_add.add_argument("--primary", action="store_true", help="Mark as the primary subscription")
    p_sub_add.add_argument("--insecure-tls", action="store_true", help="Skip TLS verification for this URL")
    p_sub_add.add_argument("--ca-file", help="Custom CA bundle path for this URL")
    p_sub_add.set_defaults(func=cmd_sub)

    p_sub_rm = sub_sub.add_parser("rm", help="Remove a non-primary subscription from sources.json")
    p_sub_rm.add_argument("id", help="Subscription ID to remove")
    p_sub_rm.add_argument("--keep-cache", action="store_true", help="Keep cached sources/<id>.yaml")
    p_sub_rm.set_defaults(func=cmd_sub)

    p_sub_pri = sub_sub.add_parser("set-primary", help="Switch which subscription provides baseline rules & DNS")
    p_sub_pri.add_argument("id", help="Subscription ID to mark primary")
    p_sub_pri.set_defaults(func=cmd_sub)

    p_sub_ren = sub_sub.add_parser("rename", help="Update or clear a subscription's name_override")
    p_sub_ren.add_argument("id", help="Subscription ID")
    p_sub_ren.add_argument("name", nargs="?", help="New name_override")
    p_sub_ren.add_argument("--clear", action="store_true", help="Remove name_override")
    p_sub_ren.set_defaults(func=cmd_sub)

    p_grp = sub.add_parser("group", help="Inspect or switch proxy groups")
    p_grp.add_argument("action", choices=["list", "select"])
    p_grp.add_argument("group_name", nargs="?")
    p_grp.add_argument("node_name", nargs="?")
    p_grp.add_argument("--controller", help="Override controller host:port")
    p_grp.set_defaults(func=cmd_group)

    p_delay = sub.add_parser("delay", help="Run latency test for a proxy group")
    p_delay.add_argument("group", nargs="?", default=GROUP_PROXY)
    p_delay.add_argument("--url", default=DEFAULT_TEST_URL)
    p_delay.add_argument("--timeout", type=int, default=5000)
    p_delay.add_argument("--controller", help="Override controller host:port")
    p_delay.set_defaults(func=cmd_delay)

    p_st = sub.add_parser("status", help="Show live runtime status")
    p_st.add_argument("--json", action="store_true")
    p_st.add_argument("--port", type=int)
    p_st.add_argument("--controller")
    p_st.set_defaults(func=cmd_status)

    p_doc = sub.add_parser("doctor", help="Run end-to-end health diagnostics")
    p_doc.add_argument("--port", type=int)
    p_doc.add_argument("--controller")
    p_doc.add_argument("--skip-network", action="store_true")
    p_doc.set_defaults(func=cmd_doctor)

    p_rescue = sub.add_parser("rescue", help="Emergency reset to direct connection")
    p_rescue.set_defaults(func=cmd_rescue)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        _eprint(f"Configuration error: {exc}")
        return 1
    except Exception as exc:
        _eprint(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
