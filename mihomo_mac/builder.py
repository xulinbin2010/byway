"""Multi-subscription Mihomo configuration builder (zero third-party Python dependencies)."""

from __future__ import annotations

import datetime
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

from . import (
    DEFAULT_CONFIG_DIR_NAME,
    DEFAULT_MIHOMO_BIN_REL,
    GROUP_FALLBACK,
    GROUP_FINAL,
    GROUP_PROXY,
    GROUP_URL_TEST,
    LEGACY_CONFIG_DIR_NAME,
    RESERVED_PROXY_NAMES,
)

DEFAULT_TEST_URL = "https://www.gstatic.com/generate_204"
VALID_LOG_LEVELS = {"silent", "error", "warning", "info", "debug"}
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")

DEFAULT_FALLBACK_RULES: List[str] = [
    "DOMAIN-SUFFIX,local,DIRECT",
    "DOMAIN-SUFFIX,lan,DIRECT",
    "DOMAIN,captive.apple.com,DIRECT",
    "IP-CIDR,127.0.0.0/8,DIRECT,no-resolve",
    "IP-CIDR,10.0.0.0/8,DIRECT,no-resolve",
    "IP-CIDR,172.16.0.0/12,DIRECT,no-resolve",
    "IP-CIDR,192.168.0.0/16,DIRECT,no-resolve",
    "IP-CIDR,169.254.0.0/16,DIRECT,no-resolve",
    "IP-CIDR6,::1/128,DIRECT,no-resolve",
    "IP-CIDR6,fc00::/7,DIRECT,no-resolve",
    "IP-CIDR6,fe80::/10,DIRECT,no-resolve",
    "MATCH,FINAL",
]

DEFAULT_FALLBACK_DNS: Dict[str, Any] = {
    "enable": True,
    "ipv6": False,
    "enhanced-mode": "fake-ip",
    "default-nameserver": ["223.5.5.5", "119.29.29.29"],
    "nameserver": [
        "https://1.1.1.1/dns-query#PROXY",
        "https://dns.google/dns-query#PROXY",
    ],
    "proxy-server-nameserver": [
        "https://dns.alidns.com/dns-query#DIRECT",
        "https://doh.pub/dns-query#DIRECT",
    ],
    "fake-ip-filter": [
        "*.lan",
        "*.local",
        "captive.apple.com",
        "connectivitycheck.gstatic.com",
        "+.msftconnecttest.com",
        "time.*.com",
        "ntp.*.com",
    ],
}

_RUBY_YAML_TO_JSON = r"""
require "yaml"
require "json"
require "date"
src = STDIN.read
data =
  begin
    YAML.safe_load(src, permitted_classes: [Date, Time], aliases: true)
  rescue ArgumentError
    YAML.safe_load(src, [Date, Time], [], true)
  end
STDOUT.write(JSON.generate(data))
"""


class ConfigError(ValueError):
    """Raised when sources or subscription configs are invalid."""


def default_config_dir() -> Path:
    env_dir = os.environ.get("BYWAY_CONFIG_DIR") or os.environ.get("MIHOMO_CONFIG_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    primary = Path.home() / DEFAULT_CONFIG_DIR_NAME
    if primary.exists():
        return primary
    legacy = Path.home() / LEGACY_CONFIG_DIR_NAME
    if legacy.exists():
        return legacy
    return primary


def default_mihomo_bin() -> Path:
    env_bin = os.environ.get("MIHOMO_BIN")
    if env_bin:
        return Path(env_bin).expanduser()
    return Path.home() / DEFAULT_MIHOMO_BIN_REL


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def write_private_file(path: Path, data: bytes) -> None:
    """Atomically write bytes to path with mode 0600."""
    ensure_private_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def redact_url(url: str) -> str:
    """Redact path tokens and query strings from a subscription URL for safe logging."""
    try:
        parts = urlsplit(url)
        segments = [seg for seg in parts.path.split("/") if seg]
        if len(segments) >= 2:
            safe_path = "/" + "<redacted>/" + segments[-1]
        elif len(segments) == 1:
            safe_path = "/<redacted>"
        else:
            safe_path = ""
        return urlunsplit((parts.scheme, parts.netloc, safe_path, "", ""))
    except Exception:
        return "<redacted-url>"


def parse_host_port(addr: str) -> Tuple[str, int]:
    """Parse 'host:port' or '[ipv6]:port' into (host, port)."""
    addr = addr.strip()
    if not addr:
        raise ConfigError("Empty address; expected host:port")
    if addr.startswith("["):
        end = addr.find("]")
        if end == -1 or end + 1 >= len(addr) or addr[end + 1] != ":":
            raise ConfigError(f"Invalid IPv6 host:port: {addr!r}")
        host = addr[1:end]
        port_str = addr[end + 2 :]
    else:
        if addr.count(":") != 1:
            raise ConfigError(f"Invalid host:port: {addr!r}")
        host, port_str = addr.rsplit(":", 1)
    if not host:
        raise ConfigError(f"Missing host in {addr!r}")
    try:
        port = int(port_str)
    except ValueError as exc:
        raise ConfigError(f"Invalid port in {addr!r}") from exc
    if not (1 <= port <= 65535):
        raise ConfigError(f"Port out of range (1-65535): {port}")
    return host, port


def format_controller_url(controller: str) -> str:
    host, port = parse_host_port(controller)
    if host in ("0.0.0.0", "::", "*"):
        host = "127.0.0.1"
    if ":" in host:
        return f"http://[{host}]:{port}"
    return f"http://{host}:{port}"


def _normalize_yaml_types(obj: Any) -> Any:
    """Ensure parsed YAML values are JSON-serializable (dates/times/non-str keys)."""
    if isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): _normalize_yaml_types(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_normalize_yaml_types(v) for v in obj]
    return obj


def _parse_yaml_with_ruby(raw_text: str, source_id: str) -> Any:
    ruby_bin = "/usr/bin/ruby" if Path("/usr/bin/ruby").exists() else shutil.which("ruby")
    if not ruby_bin:
        raise ConfigError(
            f"Subscription {source_id!r} uses standard YAML, but neither PyYAML nor Ruby is available to parse it."
        )
    proc = subprocess.run(
        [ruby_bin, "-W0", "-e", _RUBY_YAML_TO_JSON],
        input=raw_text,
        capture_output=True,
        text=True,
        timeout=15,
        env={"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"},
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()[:3]
        raise ConfigError(f"Failed to parse YAML subscription {source_id!r}: {' '.join(detail)}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"YAML-to-JSON conversion failed for {source_id!r}: {exc}") from exc


def load_yaml_document(raw_text: str, source_id: str) -> Any:
    """Parse JSON-subset YAML or standard YAML 1.2 with zero required Python packages.

    Order:
    1. `json.loads` (fast path for JSON-subset YAML)
    2. Optional `PyYAML` (`yaml.safe_load`) if installed in the active Python
    3. macOS built-in `/usr/bin/ruby` (`YAML.safe_load` via libyaml, with anchors/aliases)
    """
    stripped = raw_text.lstrip("\ufeff \t\r\n")
    if not stripped:
        raise ConfigError(f"Subscription {source_id!r} is empty")
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError:
        yaml = None

    if yaml is not None:
        try:
            return _normalize_yaml_types(yaml.safe_load(stripped))
        except Exception as exc:
            raise ConfigError(f"Invalid YAML in subscription {source_id!r}: {exc}") from exc

    return _parse_yaml_with_ruby(stripped, source_id)


def _validate_str_list(data: Dict[str, Any], key: str) -> List[str]:
    val = data.get(key)
    if val is None:
        return []
    if not isinstance(val, list):
        raise ConfigError(f"{key} must be a list of non-empty strings")
    cleaned: List[str] = []
    for idx, item in enumerate(val):
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"{key}[{idx}] must be a non-empty string")
        cleaned.append(item.strip())
    return cleaned


def validate_sources(data: Any) -> Dict[str, Any]:
    """Validate a parsed sources.json dict and return normalized structure."""
    if not isinstance(data, dict):
        raise ConfigError("sources.json root must be a JSON object")

    mixed_port = data.get("mixed_port", 7890)
    if not isinstance(mixed_port, int) or isinstance(mixed_port, bool) or not (1 <= mixed_port <= 65535):
        raise ConfigError(f"Invalid mixed_port: {mixed_port!r}")

    controller = data.get("controller", "127.0.0.1:9090")
    if not isinstance(controller, str):
        raise ConfigError("controller must be a string 'host:port'")
    parse_host_port(controller)

    log_level = data.get("log_level", "warning")
    if log_level not in VALID_LOG_LEVELS:
        raise ConfigError(f"Invalid log_level {log_level!r}; expected one of {sorted(VALID_LOG_LEVELS)}")

    subs = data.get("subscriptions")
    if not isinstance(subs, list) or not subs:
        raise ConfigError("subscriptions must be a non-empty list")

    seen_ids = set()
    primary_count = 0
    for idx, sub in enumerate(subs):
        if not isinstance(sub, dict):
            raise ConfigError(f"subscriptions[{idx}] must be an object")
        sub_id = sub.get("id")
        if not isinstance(sub_id, str) or not SAFE_ID_RE.match(sub_id):
            raise ConfigError(f"subscriptions[{idx}].id must match {SAFE_ID_RE.pattern}")
        if sub_id in seen_ids:
            raise ConfigError(f"Duplicate subscription id: {sub_id!r}")
        seen_ids.add(sub_id)

        url = sub.get("url")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            raise ConfigError(f"Subscription {sub_id!r} must have an http(s) URL")
        if "primary" in sub and not isinstance(sub["primary"], bool):
            raise ConfigError(f"Subscription {sub_id!r} primary must be a boolean")
        if sub.get("primary"):
            primary_count += 1
        if "name_override" in sub and sub["name_override"] is not None:
            if not isinstance(sub["name_override"], str) or not sub["name_override"].strip():
                raise ConfigError(f"Subscription {sub_id!r} name_override must be a non-empty string")
        if "insecure_tls" in sub and not isinstance(sub["insecure_tls"], bool):
            raise ConfigError(f"Subscription {sub_id!r} insecure_tls must be a boolean")
        if "ca_file" in sub and sub["ca_file"] is not None and not isinstance(sub["ca_file"], str):
            raise ConfigError(f"Subscription {sub_id!r} ca_file must be a string path")

    if primary_count != 1:
        raise ConfigError(f"Expected exactly 1 primary subscription, found {primary_count}")

    proxy_providers = data.get("proxy_providers", {})
    if not isinstance(proxy_providers, dict):
        raise ConfigError("proxy_providers must be a JSON object")

    rules_prepend = _validate_str_list(data, "rules_prepend")
    rules_append = _validate_str_list(data, "rules_append")
    bypass_domains = _validate_str_list(data, "bypass_domains")

    result: Dict[str, Any] = {
        "mixed_port": mixed_port,
        "controller": controller,
        "log_level": log_level,
        "subscriptions": subs,
        "proxy_providers": proxy_providers,
        "rules_prepend": rules_prepend,
        "rules_append": rules_append,
        "bypass_domains": bypass_domains,
    }
    return result


def load_sources(config_dir: Path) -> Dict[str, Any]:
    """Load and validate sources.json."""
    sources_path = config_dir / "sources.json"
    if not sources_path.exists():
        raise ConfigError(f"Missing sources file: {sources_path}")
    try:
        data = json.loads(sources_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON in {sources_path}: {exc}") from exc
    return validate_sources(data)


def save_sources(config_dir: Path, data: Dict[str, Any]) -> Path:
    """Validate and atomically write sources.json with mode 0600."""
    normalized = validate_sources(data)
    payload: Dict[str, Any] = {
        "mixed_port": normalized["mixed_port"],
        "controller": normalized["controller"],
        "log_level": normalized["log_level"],
        "subscriptions": normalized["subscriptions"],
        "proxy_providers": normalized["proxy_providers"],
    }
    if normalized["rules_prepend"]:
        payload["rules_prepend"] = normalized["rules_prepend"]
    if normalized["rules_append"]:
        payload["rules_append"] = normalized["rules_append"]
    if normalized["bypass_domains"]:
        payload["bypass_domains"] = normalized["bypass_domains"]
    sources_path = config_dir / "sources.json"
    write_private_file(sources_path, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return sources_path


def parse_subscription_content(raw_text: str, source_id: str) -> Dict[str, Any]:
    """Parse a Mihomo/Clash subscription payload (JSON or standard YAML 1.2)."""
    parsed = load_yaml_document(raw_text, source_id)
    if not isinstance(parsed, dict):
        raise ConfigError(
            f"Subscription {source_id!r} must decode to a YAML/JSON mapping (Base64/URI links are not supported)"
        )
    proxies = parsed.get("proxies")
    if not isinstance(proxies, list) or not proxies:
        raise ConfigError(f"Subscription {source_id!r} must contain a non-empty 'proxies' list")
    for idx, proxy in enumerate(proxies):
        if not isinstance(proxy, dict) or not isinstance(proxy.get("name"), str) or not proxy["name"].strip():
            raise ConfigError(f"Subscription {source_id!r} proxies[{idx}] must be a dict with non-empty 'name'")
    return parsed


def load_or_create_secret(config_dir: Path) -> str:
    """Read ~/.config/mihomo/secret or create a 32-byte random secret with mode 0600."""
    secret_path = config_dir / "secret"
    if secret_path.exists():
        secret = secret_path.read_text(encoding="utf-8").strip()
        if secret:
            os.chmod(secret_path, 0o600)
            return secret
    secret = secrets.token_urlsafe(32)
    write_private_file(secret_path, (secret + "\n").encode("utf-8"))
    return secret


def _apply_name_override(
    proxies: List[Dict[str, Any]],
    override: Optional[str],
) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    result: List[Dict[str, Any]] = []
    rename_map: Dict[str, str] = {}
    single = len(proxies) == 1
    for item in proxies:
        copied = dict(item)
        orig_name = copied["name"].strip()
        if override:
            target_name = override.strip() if single else f"{override.strip()}-{orig_name}"
        else:
            target_name = orig_name
        copied["name"] = target_name
        if orig_name != target_name:
            rename_map[orig_name] = target_name
        result.append(copied)
    return result, rename_map


def _allocate_group_name(sub_label: str, sub_id: str, used: set[str]) -> str:
    """Choose a unique proxy-group name for a multi-node subscription."""
    if sub_label not in used:
        return sub_label
    if sub_label != sub_id:
        cand = f"{sub_label} ({sub_id})"
        if cand not in used:
            return cand
    cand = f"{sub_label} (sub)"
    if cand not in used:
        return cand
    idx = 2
    while True:
        cand = f"{sub_label} (sub-{idx})"
        if cand not in used:
            return cand
        idx += 1


def _allocate_node_name(desired: str, sub_label: str, sub_id: str, used: set[str]) -> str:
    """Keep node names clean; only prefix/disambiguate when colliding with existing names."""
    if desired not in used:
        return desired
    candidates: List[str] = []
    if desired != sub_label and not desired.startswith(f"{sub_label}-"):
        candidates.append(f"{sub_label}-{desired}")
    if sub_id != sub_label and not desired.startswith(f"{sub_id}-"):
        candidates.append(f"{sub_id}-{desired}")
    for cand in candidates:
        if cand not in used:
            return cand
    base = candidates[0] if candidates else f"{sub_id}-{desired}"
    idx = 2
    while True:
        cand = f"{base}-{idx}"
        if cand not in used:
            return cand
        idx += 1


def _build_proxy_groups(
    proxy_entries: List[str],
    subscription_groups: List[Dict[str, Any]],
    static_node_names: List[str],
    primary_doc: Dict[str, Any],
    provider_names: List[str],
    primary_rename_map: Dict[str, str],
) -> List[Dict[str, Any]]:
    """Build anti-risk-control proxy groups while preserving custom primary groups."""
    proxy_select: Dict[str, Any] = {
        "name": GROUP_PROXY,
        "type": "select",
        "proxies": [*proxy_entries, GROUP_FALLBACK, GROUP_URL_TEST, "DIRECT"],
    }
    if provider_names:
        proxy_select["use"] = list(provider_names)

    fallback_group: Dict[str, Any] = {
        "name": GROUP_FALLBACK,
        "type": "fallback",
        "proxies": list(static_node_names),
        "url": DEFAULT_TEST_URL,
        "interval": 300,
        "lazy": True,
    }
    if provider_names:
        fallback_group["use"] = list(provider_names)

    url_test_group: Dict[str, Any] = {
        "name": GROUP_URL_TEST,
        "type": "url-test",
        "proxies": list(static_node_names),
        "url": DEFAULT_TEST_URL,
        "interval": 300,
        "tolerance": 50,
        "lazy": True,
    }
    if provider_names:
        url_test_group["use"] = list(provider_names)

    final_proxies = [GROUP_PROXY, "DIRECT"]
    for existing in primary_doc.get("proxy-groups", []) or []:
        if isinstance(existing, dict) and existing.get("name") == GROUP_FINAL:
            cand = existing.get("proxies")
            if isinstance(cand, list) and cand and all(isinstance(x, str) for x in cand):
                final_proxies = [primary_rename_map.get(x, x) for x in cand]
            break

    final_group: Dict[str, Any] = {
        "name": GROUP_FINAL,
        "type": "select",
        "proxies": final_proxies,
    }

    groups: List[Dict[str, Any]] = [proxy_select, *subscription_groups, fallback_group, url_test_group, final_group]
    existing_names = {g["name"] for g in groups}

    # Preserve custom groups from primary subscription (remapping renamed nodes cleanly).
    for existing in primary_doc.get("proxy-groups", []) or []:
        if isinstance(existing, dict):
            name = existing.get("name")
            if isinstance(name, str) and name and name not in existing_names:
                cloned = dict(existing)
                if isinstance(cloned.get("proxies"), list):
                    cloned["proxies"] = [
                        primary_rename_map.get(p, p) if isinstance(p, str) else p for p in cloned["proxies"]
                    ]
                groups.append(cloned)
                existing_names.add(name)

    return groups


def merge_subscriptions(
    sources: Dict[str, Any],
    loaded_docs: Dict[str, Dict[str, Any]],
    secret: str,
    port_override: Optional[int] = None,
    controller_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Merge cached subscription documents with local runtime configuration layer."""
    subs = sources["subscriptions"]
    primary_sub = next(s for s in subs if s.get("primary"))
    ordered_subs = [primary_sub] + [s for s in subs if not s.get("primary")]

    primary_doc = loaded_docs[primary_sub["id"]]
    layered = len(ordered_subs) >= 2

    # Validate explicit name_override against reserved names up front.
    for sub in ordered_subs:
        override = (sub.get("name_override") or "").strip()
        if override and override in RESERVED_PROXY_NAMES:
            raise ConfigError(
                f"Subscription {sub['id']!r} name_override {override!r} collides with a reserved name"
            )

    # Collect custom group names from primary subscription so subscription groups and
    # disambiguated node names never collide with primary rules' group targets.
    primary_custom_group_names: set[str] = set()
    for existing in primary_doc.get("proxy-groups", []) or []:
        if isinstance(existing, dict):
            gname = existing.get("name")
            if isinstance(gname, str) and gname and gname not in RESERVED_PROXY_NAMES:
                primary_custom_group_names.add(gname)

    sub_group_name_by_id: Dict[str, str] = {}
    reserved_for_groups: set[str] = set(RESERVED_PROXY_NAMES) | primary_custom_group_names
    if layered:
        for sub in ordered_subs:
            sub_id = sub["id"]
            if len(loaded_docs[sub_id]["proxies"]) > 1:
                sub_label = (sub.get("name_override") or "").strip() or sub_id
                gname = _allocate_group_name(sub_label, sub_id, reserved_for_groups)
                sub_group_name_by_id[sub_id] = gname
                reserved_for_groups.add(gname)

    merged_proxies: List[Dict[str, Any]] = []
    used_names: set[str] = set(reserved_for_groups)
    primary_rename_map: Dict[str, str] = {}
    proxy_entries: List[str] = []
    subscription_groups: List[Dict[str, Any]] = []

    if not layered:
        # Single subscription: keep flat PROXY layout and existing name_override behavior.
        sub = ordered_subs[0]
        sub_id = sub["id"]
        sub_label = (sub.get("name_override") or "").strip() or sub_id
        renamed, rmap = _apply_name_override(loaded_docs[sub_id]["proxies"], sub.get("name_override"))
        primary_rename_map = dict(rmap)
        for proxy in renamed:
            orig_name = proxy["name"]
            if orig_name in RESERVED_PROXY_NAMES:
                raise ConfigError(f"Proxy name {orig_name!r} in subscription {sub_id!r} collides with a reserved name")
            final_name = _allocate_node_name(orig_name, sub_label, sub_id, used_names)
            if final_name != orig_name:
                proxy["name"] = final_name
                # Update rename map if an originally unmapped node had to be disambiguated.
                mapped_key = next((k for k, v in rmap.items() if v == orig_name), orig_name)
                primary_rename_map.setdefault(mapped_key, final_name)
            used_names.add(final_name)
            merged_proxies.append(proxy)
            proxy_entries.append(final_name)
    else:
        # Multi-subscription smart layering:
        # - Multi-node subscriptions get their own select group (nodes keep original names,
        #   auto-prefixed only on collision).
        # - Single-node subscriptions enter PROXY directly without a redundant wrapper group.
        for sub in ordered_subs:
            sub_id = sub["id"]
            doc = loaded_docs[sub_id]
            raw_proxies = doc["proxies"]
            override = (sub.get("name_override") or "").strip() or None
            sub_label = override or sub_id
            is_single = len(raw_proxies) == 1

            sub_nodes: List[str] = []
            for item in raw_proxies:
                copied = dict(item)
                orig_name = copied["name"].strip()
                desired_name = override if (is_single and override) else orig_name
                final_name = _allocate_node_name(desired_name, sub_label, sub_id, used_names)
                copied["name"] = final_name
                if sub is primary_sub and orig_name != final_name:
                    primary_rename_map.setdefault(orig_name, final_name)
                used_names.add(final_name)
                merged_proxies.append(copied)
                sub_nodes.append(final_name)

            if is_single:
                proxy_entries.append(sub_nodes[0])
            else:
                gname = sub_group_name_by_id[sub_id]
                proxy_entries.append(gname)
                subscription_groups.append(
                    {
                        "name": gname,
                        "type": "select",
                        "proxies": sub_nodes,
                    }
                )

    static_node_names = [p["name"] for p in merged_proxies]

    # Merge proxy-providers from primary subscription + sources.json (sources.json wins).
    merged_providers: Dict[str, Any] = {}
    if isinstance(primary_doc.get("proxy-providers"), dict):
        merged_providers.update(primary_doc["proxy-providers"])
    if sources.get("proxy_providers"):
        merged_providers.update(sources["proxy_providers"])
    provider_names = list(merged_providers.keys())

    mixed_port = port_override if port_override is not None else sources["mixed_port"]
    if not isinstance(mixed_port, int) or isinstance(mixed_port, bool) or not (1 <= mixed_port <= 65535):
        raise ConfigError(f"Invalid mixed_port override: {mixed_port!r}")
    controller = controller_override if controller_override is not None else sources["controller"]
    ctrl_host, ctrl_port = parse_host_port(controller)

    config: Dict[str, Any] = {}
    for key in ("mode", "ipv6", "unified-delay", "tcp-concurrent", "geodata-mode", "sniffer", "rule-providers"):
        if key in primary_doc:
            config[key] = primary_doc[key]
    if "mode" not in config:
        config["mode"] = "rule"
    if "unified-delay" not in config:
        config["unified-delay"] = True
    if "tcp-concurrent" not in config:
        config["tcp-concurrent"] = True

    if isinstance(primary_doc.get("dns"), dict) and primary_doc["dns"]:
        config["dns"] = primary_doc["dns"]
    else:
        config["dns"] = json.loads(json.dumps(DEFAULT_FALLBACK_DNS))

    # Local runtime overrides
    config["mixed-port"] = mixed_port
    config["allow-lan"] = False
    config["bind-address"] = "127.0.0.1"
    config["log-level"] = sources.get("log_level", "warning")
    config["external-controller"] = controller
    config["secret"] = secret
    config["external-ui"] = "ui"
    cors_origins = [
        f"http://127.0.0.1:{ctrl_port}",
        f"http://localhost:{ctrl_port}",
    ]
    if ctrl_host not in ("127.0.0.1", "localhost", "0.0.0.0", "::", "*"):
        origin_host = f"[{ctrl_host}]" if ":" in ctrl_host else ctrl_host
        cors_origins.append(f"http://{origin_host}:{ctrl_port}")
    config["external-controller-cors"] = {
        "allow-origins": cors_origins,
        "allow-private-network": True,
    }
    config["profile"] = {
        "store-selected": True,
        "store-fake-ip": True,
    }
    config["find-process-mode"] = "strict"

    config["proxies"] = merged_proxies
    if merged_providers:
        config["proxy-providers"] = merged_providers
    config["proxy-groups"] = _build_proxy_groups(
        proxy_entries,
        subscription_groups,
        static_node_names,
        primary_doc,
        provider_names,
        primary_rename_map,
    )

    primary_rules = primary_doc.get("rules")
    if isinstance(primary_rules, list) and primary_rules:
        base_rules = list(primary_rules)
    else:
        base_rules = list(DEFAULT_FALLBACK_RULES)

    prepend_rules = [r.strip() for r in (sources.get("rules_prepend") or []) if isinstance(r, str) and r.strip()]
    append_rules = [r.strip() for r in (sources.get("rules_append") or []) if isinstance(r, str) and r.strip()]

    if append_rules:
        match_idx = next(
            (
                i
                for i, rule in enumerate(base_rules)
                if isinstance(rule, str) and rule.strip().upper().startswith("MATCH,")
            ),
            None,
        )
        if match_idx is not None:
            combined_rules = prepend_rules + base_rules[:match_idx] + append_rules + base_rules[match_idx:]
        else:
            combined_rules = prepend_rules + base_rules + append_rules
    else:
        combined_rules = prepend_rules + base_rules

    config["rules"] = combined_rules

    return config


def serialize_config(config: Dict[str, Any]) -> bytes:
    """Serialize Mihomo config as canonical JSON-formatted YAML 1.2 (UTF-8)."""
    return (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def validate_with_mihomo(config_dir: Path, config_path: Path, mihomo_bin: Optional[Path] = None) -> str:
    """Run `mihomo -d <dir> -f <file> -t` and raise ConfigError on failure."""
    binary = mihomo_bin or default_mihomo_bin()
    if not binary.exists():
        raise ConfigError(f"Mihomo binary not found at {binary}; run `byway install-core` first")
    proc = subprocess.run(
        [str(binary), "-d", str(config_dir), "-f", str(config_path), "-t"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    output = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode != 0:
        raise ConfigError(f"mihomo -t validation failed (exit {proc.returncode}):\n{output}")
    return output


def build_config(
    config_dir: Optional[Path] = None,
    port_override: Optional[int] = None,
    controller_override: Optional[str] = None,
    output_path: Optional[Path] = None,
    check_only: bool = False,
    validate: bool = True,
    mihomo_bin: Optional[Path] = None,
) -> Dict[str, Any]:
    """Load cached subscriptions, merge config, validate with mihomo -t, and atomically install."""
    cfg_dir = config_dir or default_config_dir()
    ensure_private_dir(cfg_dir)
    sources = load_sources(cfg_dir)
    secret = load_or_create_secret(cfg_dir)

    sources_cache_dir = cfg_dir / "sources"
    loaded_docs: Dict[str, Dict[str, Any]] = {}
    primary_id = next(s["id"] for s in sources["subscriptions"] if s.get("primary"))
    for sub in sources["subscriptions"]:
        sub_id = sub["id"]
        cache_path = sources_cache_dir / f"{sub_id}.yaml"
        if not cache_path.exists():
            raise ConfigError(f"Missing cached subscription {cache_path}; run `byway sync` first")
        raw = cache_path.read_text(encoding="utf-8")
        loaded_docs[sub_id] = parse_subscription_content(raw, sub_id)

    primary_doc = loaded_docs[primary_id]
    used_default_rules = not (isinstance(primary_doc.get("rules"), list) and primary_doc["rules"])
    used_default_dns = not (isinstance(primary_doc.get("dns"), dict) and primary_doc["dns"])

    merged = merge_subscriptions(
        sources=sources,
        loaded_docs=loaded_docs,
        secret=secret,
        port_override=port_override,
        controller_override=controller_override,
    )
    payload = serialize_config(merged)
    target_path = output_path or (cfg_dir / "config.yaml")
    ensure_private_dir(target_path.parent)

    old_umask = os.umask(0o077)
    fd, tmp_name = tempfile.mkstemp(prefix=".config.", suffix=".yaml", dir=str(target_path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, 0o600)

        validation_output = ""
        if validate:
            validation_output = validate_with_mihomo(cfg_dir, tmp_path, mihomo_bin=mihomo_bin)

        if not check_only:
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, target_path)
            kept = True
        else:
            tmp_path.unlink()
            kept = False
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
    finally:
        os.umask(old_umask)

    return {
        "config_path": str(target_path),
        "written": kept,
        "mixed_port": merged["mixed-port"],
        "controller": merged["external-controller"],
        "proxies": [p["name"] for p in merged["proxies"]],
        "groups": [g["name"] for g in merged["proxy-groups"]],
        "rule_providers": sorted((merged.get("rule-providers") or {}).keys()),
        "rules_count": len(merged.get("rules") or []),
        "custom_rules_prepend": len(sources.get("rules_prepend") or []),
        "custom_rules_append": len(sources.get("rules_append") or []),
        "has_dns": "dns" in merged,
        "used_default_rules": used_default_rules,
        "used_default_dns": used_default_dns,
        "validation_output": validation_output,
    }


def backup_file(path: Path) -> Optional[Path]:
    if not path.exists():
        return None
    backup_path = path.with_suffix(path.suffix + ".bak")
    shutil.copy2(path, backup_path)
    return backup_path
