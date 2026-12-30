"""Unit tests for Byway (isolated temp dirs & mocks; no real URLs or system mutation)."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from mihomo_mac import BYPASS_DOMAINS, GROUP_FALLBACK, GROUP_FINAL, GROUP_PROXY, GROUP_URL_TEST
from mihomo_mac.builder import (
    ConfigError,
    DEFAULT_FALLBACK_DNS,
    DEFAULT_FALLBACK_RULES,
    build_config,
    load_or_create_secret,
    load_sources,
    merge_subscriptions,
    parse_host_port,
    parse_subscription_content,
    redact_url,
    write_private_file,
)
from mihomo_mac.cli import (
    _effective_bypass_domains,
    _resolve_proxy_chain,
    _safe_extract_menubar_zip,
    _shell_reload_hint,
    cmd_init,
    cmd_install_menubar,
    cmd_mode,
    cmd_proxy,
    cmd_rescue,
    cmd_rule,
    cmd_service,
    cmd_sub,
    cmd_sync,
    cmd_ui,
    cmd_upgrade,
    cmd_usage,
    discover_active_network_services,
    format_bytes,
    format_usage_summary,
    is_port_in_use,
    load_usage_cache,
    parse_scutil_proxy,
    parse_subscription_userinfo,
    proxy_conflicts_with_port,
    proxy_matches_port,
    summarize_system_proxy,
)


def _sample_sources() -> dict:
    return {
        "mixed_port": 7890,
        "controller": "127.0.0.1:9090",
        "log_level": "warning",
        "subscriptions": [
            {
                "id": "primary-node",
                "url": "https://example.invalid/secret-token-1/family.yaml",
                "primary": True,
                "name_override": "Node-A",
            },
            {
                "id": "backup-node",
                "url": "https://example.org/secret-token-2/family.yaml",
                "primary": False,
                "name_override": "Node-B",
            },
        ],
        "proxy_providers": {},
    }


def _sample_doc(node_name: str, rules=None, with_dns: bool = False, extra_groups=None) -> dict:
    doc = {
        "mode": "rule",
        "proxies": [{"name": node_name, "type": "vless", "server": "203.0.113.1", "port": 443}],
        "rules": rules if rules is not None else ["DOMAIN-SUFFIX,github.com,PROXY", "MATCH,FINAL"],
    }
    if with_dns:
        doc["dns"] = {"enable": True, "enhanced-mode": "fake-ip"}
        doc["rule-providers"] = {
            "geosite-cn": {"type": "http", "behavior": "domain", "format": "mrs", "url": "https://example.test/cn.mrs"}
        }
    if extra_groups is not None:
        doc["proxy-groups"] = extra_groups
    return doc


class TestBuilder(unittest.TestCase):
    def test_redact_url_hides_token(self) -> None:
        redacted = redact_url("https://203.0.113.10/superSecretTokenXYZ/family.yaml?foo=bar")
        self.assertNotIn("superSecretTokenXYZ", redacted)
        self.assertNotIn("foo=bar", redacted)
        self.assertEqual(redacted, "https://203.0.113.10/<redacted>/family.yaml")

    def test_parse_host_port(self) -> None:
        self.assertEqual(parse_host_port("127.0.0.1:9090"), ("127.0.0.1", 9090))
        self.assertEqual(parse_host_port("[::1]:19090"), ("::1", 19090))
        with self.assertRaises(ConfigError):
            parse_host_port("127.0.0.1:99999")
        with self.assertRaises(ConfigError):
            parse_host_port("invalid")

    def test_merge_inherits_primary_baseline_and_anti_risk_groups(self) -> None:
        sources = _sample_sources()
        docs = {
            "primary-node": _sample_doc(
                "orig-a",
                rules=["DOMAIN-SUFFIX,claude.ai,PROXY", "RULE-SET,geosite-cn,DIRECT", "MATCH,FINAL"],
                with_dns=True,
                extra_groups=[{"name": GROUP_FINAL, "type": "select", "proxies": [GROUP_PROXY, "DIRECT"]}],
            ),
            "backup-node": _sample_doc("orig-b", rules=["MATCH,DIRECT"], with_dns=False),
        }
        merged = merge_subscriptions(sources, docs, secret="s3cr3t", port_override=17897, controller_override="127.0.0.1:19090")

        self.assertEqual(merged["mixed-port"], 17897)
        self.assertEqual(merged["external-controller"], "127.0.0.1:19090")
        self.assertFalse(merged["allow-lan"])
        self.assertEqual(merged["external-ui"], "ui")
        self.assertEqual(merged["secret"], "s3cr3t")
        self.assertEqual(merged["profile"], {"store-selected": True, "store-fake-ip": True})
        self.assertEqual(merged["find-process-mode"], "strict")
        self.assertTrue(merged["unified-delay"])
        self.assertTrue(merged["tcp-concurrent"])
        self.assertEqual([p["name"] for p in merged["proxies"]], ["Node-A", "Node-B"])
        self.assertEqual(merged["rules"], ["DOMAIN-SUFFIX,claude.ai,PROXY", "RULE-SET,geosite-cn,DIRECT", "MATCH,FINAL"])
        self.assertIn("dns", merged)
        self.assertIn("geosite-cn", merged["rule-providers"])

        groups = {g["name"]: g for g in merged["proxy-groups"]}
        self.assertEqual(groups[GROUP_PROXY]["proxies"], ["Node-A", "Node-B", GROUP_FALLBACK, GROUP_URL_TEST, "DIRECT"])
        self.assertEqual(groups[GROUP_FALLBACK]["type"], "fallback")
        self.assertTrue(groups[GROUP_FALLBACK]["lazy"])
        self.assertEqual(groups[GROUP_URL_TEST]["type"], "url-test")
        self.assertTrue(groups[GROUP_URL_TEST]["lazy"])
        self.assertEqual(groups[GROUP_FINAL]["proxies"], [GROUP_PROXY, "DIRECT"])

    def test_duplicate_name_auto_disambiguated(self) -> None:
        sources = _sample_sources()
        sources["subscriptions"][1]["name_override"] = "Node-A"
        docs = {
            "primary-node": _sample_doc("orig-a"),
            "backup-node": _sample_doc("orig-b"),
        }
        merged = merge_subscriptions(sources, docs, secret="x")
        self.assertEqual([p["name"] for p in merged["proxies"]], ["Node-A", "backup-node-Node-A"])
        groups = {g["name"]: g for g in merged["proxy-groups"]}
        self.assertEqual(
            groups[GROUP_PROXY]["proxies"],
            ["Node-A", "backup-node-Node-A", GROUP_FALLBACK, GROUP_URL_TEST, "DIRECT"],
        )

    def test_reserved_name_rejected(self) -> None:
        sources = _sample_sources()
        sources["subscriptions"][0]["name_override"] = GROUP_PROXY
        docs = {
            "primary-node": _sample_doc("orig-a"),
            "backup-node": _sample_doc("orig-b"),
        }
        with self.assertRaises(ConfigError):
            merge_subscriptions(sources, docs, secret="x")

    def test_smart_layered_mixed_single_and_multi_node_subscriptions(self) -> None:
        sources = _sample_sources()
        multi_doc = {
            "mode": "rule",
            "proxies": [
                {"name": "HK-01", "type": "vless", "server": "203.0.113.2", "port": 443},
                {"name": "JP-02", "type": "vless", "server": "203.0.113.3", "port": 443},
            ],
            "rules": ["MATCH,PROXY"],
        }
        docs = {"primary-node": _sample_doc("orig-a"), "backup-node": multi_doc}
        merged = merge_subscriptions(sources, docs, secret="x")
        # Multi-node sub nodes stay clean without redundant prefix; single-node keeps its override.
        self.assertEqual([p["name"] for p in merged["proxies"]], ["Node-A", "HK-01", "JP-02"])

        groups = {g["name"]: g for g in merged["proxy-groups"]}
        # PROXY has single-node directly + multi-node as a dedicated subscription group.
        self.assertEqual(
            groups[GROUP_PROXY]["proxies"],
            ["Node-A", "Node-B", GROUP_FALLBACK, GROUP_URL_TEST, "DIRECT"],
        )
        self.assertEqual(groups["Node-B"]["type"], "select")
        self.assertEqual(groups["Node-B"]["proxies"], ["HK-01", "JP-02"])
        # Global auto groups still cover all underlying nodes across subscriptions.
        self.assertEqual(groups[GROUP_FALLBACK]["proxies"], ["Node-A", "HK-01", "JP-02"])
        self.assertEqual(groups[GROUP_URL_TEST]["proxies"], ["Node-A", "HK-01", "JP-02"])

    def test_smart_layered_multi_subs_dedup_and_group_collision_safety(self) -> None:
        sources = {
            "mixed_port": 7890,
            "controller": "127.0.0.1:9090",
            "log_level": "warning",
            "subscriptions": [
                {"id": "sub-a", "url": "https://example.invalid/a.yaml", "primary": True, "name_override": "AirportA"},
                {"id": "sub-b", "url": "https://example.invalid/b.yaml", "primary": False, "name_override": "AirportB"},
                {"id": "sub-c", "url": "https://example.invalid/c.yaml", "primary": False},
            ],
            "proxy_providers": {},
        }
        docs = {
            "sub-a": {
                "mode": "rule",
                "proxies": [
                    {"name": "HK-01", "type": "vless", "server": "198.51.100.1", "port": 443},
                    {"name": "AirportA", "type": "vless", "server": "198.51.100.2", "port": 443},
                ],
                "proxy-groups": [
                    {"name": "AI", "type": "select", "proxies": ["HK-01", "AirportA", GROUP_PROXY]},
                    {"name": "sub-c", "type": "select", "proxies": [GROUP_PROXY, "DIRECT"]},
                ],
                "rules": ["DOMAIN-SUFFIX,openai.com,AI", "MATCH,FINAL"],
            },
            "sub-b": {
                "mode": "rule",
                "proxies": [
                    {"name": "HK-01", "type": "trojan", "server": "198.51.100.3", "port": 443},
                    {"name": "US-01", "type": "trojan", "server": "198.51.100.4", "port": 443},
                ],
            },
            "sub-c": {
                "mode": "rule",
                "proxies": [
                    {"name": "SG-01", "type": "ss", "server": "198.51.100.5", "port": 8388},
                    {"name": "JP-01", "type": "ss", "server": "198.51.100.6", "port": 8388},
                ],
            },
        }
        merged = merge_subscriptions(sources, docs, secret="x")
        group_names = [g["name"] for g in merged["proxy-groups"]]
        groups = {g["name"]: g for g in merged["proxy-groups"]}

        # Subscription group sub-c avoids colliding with primary custom group 'sub-c'.
        self.assertIn("sub-c", groups)
        self.assertIn("sub-c (sub)", groups)
        self.assertEqual(
            groups[GROUP_PROXY]["proxies"],
            ["AirportA", "AirportB", "sub-c (sub)", GROUP_FALLBACK, GROUP_URL_TEST, "DIRECT"],
        )
        # Subscription groups appear immediately after PROXY.
        self.assertEqual(group_names[:4], [GROUP_PROXY, "AirportA", "AirportB", "sub-c (sub)"])
        # Node colliding with its own group name 'AirportA' is auto-disambiguated and remapped in custom groups.
        self.assertEqual(groups["AirportA"]["proxies"], ["HK-01", "sub-a-AirportA"])
        self.assertEqual(groups["AI"]["proxies"], ["HK-01", "sub-a-AirportA", GROUP_PROXY])
        # Duplicate 'HK-01' in AirportB gets AirportB- prefix while unique 'US-01' stays clean.
        self.assertEqual(groups["AirportB"]["proxies"], ["AirportB-HK-01", "US-01"])
        self.assertEqual(groups["sub-c (sub)"]["proxies"], ["SG-01", "JP-01"])

        # All proxy names and group names must be globally unique.
        all_proxy_names = [p["name"] for p in merged["proxies"]]
        self.assertEqual(len(all_proxy_names), len(set(all_proxy_names)))
        self.assertEqual(len(group_names), len(set(group_names)))
        self.assertFalse(set(all_proxy_names) & set(group_names))

    def test_resolve_proxy_chain(self) -> None:
        proxies = {
            GROUP_PROXY: {"type": "Selector", "now": "AirportA"},
            "AirportA": {"type": "Selector", "now": "HK-01"},
            "HK-01": {"type": "VLESS"},
            "LoopA": {"type": "Selector", "now": "LoopB"},
            "LoopB": {"type": "Selector", "now": "LoopA"},
        }
        self.assertEqual(_resolve_proxy_chain(proxies, GROUP_PROXY), ["AirportA", "HK-01"])
        self.assertEqual(_resolve_proxy_chain(proxies, "AirportA"), ["HK-01"])
        # Cycle safety terminates cleanly
        self.assertEqual(_resolve_proxy_chain(proxies, "LoopA"), ["LoopB", "LoopA"])

    def test_primary_count_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td)
            bad = _sample_sources()
            bad["subscriptions"][1]["primary"] = True
            write_private_file(cfg_dir / "sources.json", json.dumps(bad).encode("utf-8"))
            with self.assertRaises(ConfigError):
                load_sources(cfg_dir)

    def test_file_permissions_0600_and_atomic_build(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td)
            write_private_file(cfg_dir / "sources.json", json.dumps(_sample_sources()).encode("utf-8"))
            write_private_file(cfg_dir / "sources/primary-node.yaml", json.dumps(_sample_doc("a", with_dns=True)).encode("utf-8"))
            write_private_file(cfg_dir / "sources/backup-node.yaml", json.dumps(_sample_doc("b")).encode("utf-8"))
            secret = load_or_create_secret(cfg_dir)
            self.assertGreaterEqual(len(secret), 32)
            self.assertEqual(stat.S_IMODE((cfg_dir / "secret").stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((cfg_dir / "sources.json").stat().st_mode), 0o600)

            res = build_config(config_dir=cfg_dir, port_override=17897, controller_override="127.0.0.1:19090", validate=False)
            self.assertTrue(res["written"])
            cfg_path = cfg_dir / "config.yaml"
            self.assertEqual(stat.S_IMODE(cfg_path.stat().st_mode), 0o600)
            built = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(built["mixed-port"], 17897)
            self.assertEqual(built["external-controller"], "127.0.0.1:19090")

    def test_standard_yaml_with_anchors_aliases_and_unicode(self) -> None:
        raw_yaml = """
# Standard Clash/Mihomo YAML subscription
mode: rule
base: &defaults
  tls: true
  udp: true
proxies:
  - <<: *defaults
    name: "HK-01"
    type: vless
    server: 198.51.100.1
    port: 443
  - name: "JP-02"
    type: trojan
    server: 198.51.100.2
    port: 443
    updated_on: 2026-12-29
proxy-groups:
  - name: "🚀 AI专用"
    type: select
    proxies:
      - HK-01
      - JP-02
rules:
  - DOMAIN-SUFFIX,openai.com,🚀 AI专用
  - MATCH,FINAL
"""
        parsed = parse_subscription_content(raw_yaml, "airport-a")
        self.assertEqual(len(parsed["proxies"]), 2)
        self.assertTrue(parsed["proxies"][0]["tls"])
        self.assertEqual(parsed["proxies"][0]["name"], "HK-01")
        self.assertEqual(parsed["proxies"][1]["name"], "JP-02")

        # Verify custom proxy-groups are preserved and renamed nodes are remapped cleanly.
        sources = {
            "mixed_port": 7890,
            "controller": "127.0.0.1:9090",
            "log_level": "warning",
            "subscriptions": [
                {
                    "id": "airport-a",
                    "url": "https://example.invalid/token/sub.yaml",
                    "primary": True,
                    "name_override": "AirA",
                }
            ],
            "proxy_providers": {},
        }
        merged = merge_subscriptions(sources, {"airport-a": parsed}, secret="sec")
        groups = {g["name"]: g for g in merged["proxy-groups"]}
        self.assertIn("🚀 AI专用", groups)
        self.assertEqual(groups["🚀 AI专用"]["proxies"], ["AirA-HK-01", "AirA-JP-02"])
        self.assertEqual(merged["dns"]["enhanced-mode"], DEFAULT_FALLBACK_DNS["enhanced-mode"])

    def test_fallback_rules_and_dns_when_primary_omits_them(self) -> None:
        raw_minimal_yaml = """
proxies:
  - name: "Solo-JP"
    type: ss
    server: 198.51.100.9
    port: 8388
"""
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td)
            sources = {
                "mixed_port": 7890,
                "controller": "127.0.0.1:9090",
                "log_level": "warning",
                "subscriptions": [
                    {"id": "min", "url": "https://example.invalid/min.yaml", "primary": True}
                ],
                "proxy_providers": {},
            }
            write_private_file(cfg_dir / "sources.json", json.dumps(sources).encode("utf-8"))
            write_private_file(cfg_dir / "sources/min.yaml", raw_minimal_yaml.encode("utf-8"))

            res = build_config(config_dir=cfg_dir, validate=False)
            self.assertTrue(res["used_default_rules"])
            self.assertTrue(res["used_default_dns"])
            built = json.loads((cfg_dir / "config.yaml").read_text(encoding="utf-8"))
            self.assertEqual(built["rules"], DEFAULT_FALLBACK_RULES)
            self.assertEqual(built["dns"], DEFAULT_FALLBACK_DNS)

    def test_base64_or_non_mapping_subscription_rejected(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            parse_subscription_content("dmxlc3M6Ly9leGFtcGxl\n", "raw-b64")
        self.assertIn("mapping", str(ctx.exception))


class TestCLIStageA(unittest.TestCase):
    def test_ui_opens_clean_url_and_copies_secret(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td)
            write_private_file(cfg_dir / "sources.json", json.dumps(_sample_sources()).encode("utf-8"))
            write_private_file(cfg_dir / "secret", b"my-super-secret-token\n")
            copied = []
            opened = []

            args = mock.Mock(controller=None, no_copy=False, print_only=False)
            with (
                mock.patch.dict(os.environ, {"MIHOMO_CONFIG_DIR": str(cfg_dir)}),
                mock.patch("mihomo_mac.cli._copy_to_clipboard", side_effect=lambda s: (copied.append(s), True)[1]),
                mock.patch(
                    "mihomo_mac.cli._run",
                    side_effect=lambda cmd, timeout=5: (opened.append(cmd), mock.Mock(returncode=0, stderr=""))[1],
                ),
            ):
                rc = cmd_ui(args)

            self.assertEqual(rc, 0)
            self.assertEqual(copied, ["my-super-secret-token"])
            self.assertEqual(opened, [["/usr/bin/open", "http://127.0.0.1:9090/ui"]])
            # Guarantee secret is never placed in URL arguments
            self.assertNotIn("my-super-secret-token", opened[0][1])

    def test_init_non_interactive_writes_0600_sources_and_preserves_existing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td)
            args = mock.Mock(
                force=False,
                non_interactive=True,
                sub_url=["https://example.invalid/tok1/sub.yaml", "https://example.org/tok2/sub.yaml"],
                port=7890,
                controller="127.0.0.1:9090",
                proxy=None,
                skip_download=True,
                skip_menubar=True,
                skip_service=True,
            )
            with mock.patch.dict(os.environ, {"MIHOMO_CONFIG_DIR": str(cfg_dir)}):
                rc = cmd_init(args)
                self.assertEqual(rc, 0)
                src_path = cfg_dir / "sources.json"
                self.assertEqual(stat.S_IMODE(src_path.stat().st_mode), 0o600)
                data = json.loads(src_path.read_text(encoding="utf-8"))
                self.assertEqual(len(data["subscriptions"]), 2)
                self.assertTrue(data["subscriptions"][0]["primary"])
                self.assertFalse(data["subscriptions"][1]["primary"])

                # Second call without --force preserves existing sources.json
                args2 = mock.Mock(**vars(args))
                args2.sub_url = ["https://example.net/other.yaml"]
                rc2 = cmd_init(args2)
                self.assertEqual(rc2, 0)
                data2 = json.loads(src_path.read_text(encoding="utf-8"))
                self.assertEqual(len(data2["subscriptions"]), 2)

    def test_parse_subscription_userinfo_and_format_bytes(self) -> None:
        parsed = parse_subscription_userinfo("upload=1073741824; download=2147483648; total=10737418240; expire=1893456000")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["upload"], 1073741824)
        self.assertEqual(parsed["download"], 2147483648)
        self.assertEqual(parsed["total"], 10737418240)
        self.assertEqual(parsed["expire"], 1893456000)

        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(1024 * 1024), "1.0 MiB")
        self.assertEqual(format_bytes(1024 ** 3), "1.00 GiB")
        self.assertEqual(format_bytes(3 * (1024 ** 4)), "3.00 TiB")

        summary = format_usage_summary(parsed)
        self.assertIn("3.00 GiB / 10.00 GiB (30.0%)", summary)
        self.assertIn("exp ", summary)

        no_expire = parse_subscription_userinfo("UPLOAD=100; DOWNLOAD=200; TOTAL=1000")
        self.assertIsNotNone(no_expire)
        assert no_expire is not None
        self.assertIsNone(no_expire["expire"])
        self.assertIsNone(parse_subscription_userinfo("invalid header"))
        self.assertIsNone(parse_subscription_userinfo(""))

    def test_sync_and_usage_refresh_save_0600_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td)
            write_private_file(cfg_dir / "sources.json", json.dumps(_sample_sources()).encode("utf-8"))

            body_a = json.dumps(_sample_doc("Node-A", with_dns=True)).encode("utf-8")
            body_b = json.dumps(_sample_doc("Node-B")).encode("utf-8")

            def fake_fetch(req, timeout, ca_file=None, insecure=False, proxy=None):
                if "secret-token-1" in req.full_url:
                    return body_a, {"subscription-userinfo": "upload=1073741824; download=1073741824; total=10737418240"}
                return body_b, {"subscription-userinfo": "upload=0; download=536870912; total=2147483648"}

            with (
                mock.patch.dict(os.environ, {"MIHOMO_CONFIG_DIR": str(cfg_dir)}),
                mock.patch("mihomo_mac.cli._urlopen_with_tls_response", side_effect=fake_fetch),
            ):
                rc = cmd_sync(mock.Mock(timeout=10))
                self.assertEqual(rc, 0)
                usage_path = cfg_dir / "usage.json"
                self.assertTrue(usage_path.exists())
                self.assertEqual(stat.S_IMODE(usage_path.stat().st_mode), 0o600)
                raw_text = usage_path.read_text(encoding="utf-8")
                self.assertNotIn("secret-token-1", raw_text)
                self.assertNotIn("example.invalid", raw_text)

                cache = load_usage_cache(cfg_dir)
                self.assertEqual(cache["subscriptions"]["primary-node"]["label"], "Node-A")
                self.assertEqual(cache["subscriptions"]["primary-node"]["total"], 10737418240)
                self.assertEqual(cache["subscriptions"]["backup-node"]["label"], "Node-B")

                # Cached usage read succeeds without network call
                rc_u = cmd_usage(mock.Mock(refresh=False, json=False, timeout=10))
                self.assertEqual(rc_u, 0)

                # Refresh updates cache without modifying cached YAML mtime/content
                (cfg_dir / "sources" / "primary-node.yaml").write_text("SENTINEL", encoding="utf-8")
                rc_r = cmd_usage(mock.Mock(refresh=True, json=True, timeout=10))
                self.assertEqual(rc_r, 0)
                self.assertEqual((cfg_dir / "sources" / "primary-node.yaml").read_text(encoding="utf-8"), "SENTINEL")


class TestSystemAndSafety(unittest.TestCase):
    def test_scutil_parse_and_conflict_detection(self) -> None:
        sample_clash = """<dictionary> {
  HTTPEnable : 1
  HTTPPort : 7897
  HTTPProxy : 127.0.0.1
  HTTPSEnable : 1
  HTTPSPort : 7897
  HTTPSProxy : 127.0.0.1
  ProxyAutoConfigEnable : 0
  SOCKSEnable : 1
  SOCKSPort : 7897
  SOCKSProxy : 127.0.0.1
}
"""
        summary = summarize_system_proxy(parse_scutil_proxy(sample_clash))
        self.assertTrue(summary["enabled"])
        self.assertTrue(proxy_matches_port(summary, 7897))
        self.assertFalse(proxy_conflicts_with_port(summary, 7897))
        self.assertTrue(proxy_conflicts_with_port(summary, 7890))
        self.assertFalse(proxy_matches_port(summary, 7890))

        sample_off = """<dictionary> {
  HTTPEnable : 0
  HTTPSEnable : 0
  ProxyAutoConfigEnable : 0
  SOCKSEnable : 0
}
"""
        off_summary = summarize_system_proxy(parse_scutil_proxy(sample_off))
        self.assertFalse(off_summary["enabled"])
        self.assertFalse(proxy_conflicts_with_port(off_summary, 7890))

        sample_pac = """<dictionary> {
  ProxyAutoConfigEnable : 1
  ProxyAutoConfigURLString : http://127.0.0.1:8888/pac
}
"""
        pac_summary = summarize_system_proxy(parse_scutil_proxy(sample_pac))
        self.assertTrue(proxy_conflicts_with_port(pac_summary, 7890))

    def test_discover_active_network_services_filters_virtual_and_disabled(self) -> None:
        all_svcs = """An asterisk (*) denotes that a network service is disabled.
USB 10/100/1000 LAN
Wi-Fi
Thunderbolt Bridge
Tailscale
*Disabled Dock
"""
        order = """An asterisk (*) denotes that a network service is disabled.
(1) USB 10/100/1000 LAN
(Hardware Port: USB 10/100/1000 LAN, Device: en7)

(2) Wi-Fi
(Hardware Port: Wi-Fi, Device: en0)

(3) Thunderbolt Bridge
(Hardware Port: Thunderbolt Bridge, Device: bridge0)

(4) Tailscale
(Hardware Port: io.tailscale.ipn.macsys, Device: utun4)
"""
        fake_ifconfig = {
            "en7": "en7: flags=8863\n\tstatus: inactive\n",
            "en0": "en0: flags=8863\n\tinet 192.168.1.20 netmask 0xffffff00\n\tstatus: active\n",
            "bridge0": "bridge0: flags=8863\n\tstatus: active\n",
            "utun4": "utun4: flags=8051\n\tinet 100.64.0.1\n",
        }
        active = discover_active_network_services(all_svcs, order, lambda dev: fake_ifconfig.get(dev, ""))
        self.assertEqual(active, ["Wi-Fi"])

    def test_bypass_domains_complete(self) -> None:
        for expected in ("localhost", "127.0.0.1", "::1", "*.local", "*.lan", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "captive.apple.com"):
            self.assertIn(expected, BYPASS_DOMAINS)

    def test_port_in_use_detection(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            port = srv.getsockname()[1]
            self.assertTrue(is_port_in_use("127.0.0.1", port))
        # Verify freed port returns False (may wait minimally).
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
            srv.bind(("127.0.0.1", 0))
            free_port = srv.getsockname()[1]
        self.assertFalse(is_port_in_use("127.0.0.1", free_port))

    def test_rescue_unloads_and_clears_all_services(self) -> None:
        calls = []

        def fake_bootout(label: str) -> None:
            calls.append(("bootout", label))

        def fake_disable(services, clear_pac: bool = False) -> None:
            calls.append(("disable", list(services), clear_pac))

        with (
            mock.patch("mihomo_mac.cli._bootout_if_loaded", side_effect=fake_bootout),
            mock.patch("mihomo_mac.cli._get_all_enabled_services", return_value=["Wi-Fi", "USB 10/100/1000 LAN"]),
            mock.patch("mihomo_mac.cli._disable_proxy_on_services", side_effect=fake_disable),
            mock.patch("mihomo_mac.cli._run") as fake_run,
        ):
            fake_run.return_value = mock.Mock(stdout="<dictionary> {}", returncode=0)
            rc = cmd_rescue(None)

        self.assertEqual(rc, 0)
        self.assertEqual(calls[0], ("bootout", "com.user.mihomo-menubar"))
        self.assertEqual(calls[1], ("bootout", "com.user.mihomo"))
        self.assertEqual(calls[2], ("disable", ["Wi-Fi", "USB 10/100/1000 LAN"], True))

    def test_proxy_on_conflict_circuit_breaker(self) -> None:
        args = mock.Mock(action="on", force=False, port=7890, controller="127.0.0.1:9090")
        clash_summary = summarize_system_proxy(
            parse_scutil_proxy(
                "<dictionary> {\n  HTTPEnable : 1\n  HTTPPort : 7897\n  HTTPProxy : 127.0.0.1\n}\n"
            )
        )
        with (
            mock.patch("mihomo_mac.cli._runtime_endpoints", return_value=(7890, "127.0.0.1:9090", "sec")),
            mock.patch("mihomo_mac.cli.read_system_proxy", return_value=clash_summary),
            mock.patch("mihomo_mac.cli.is_tcp_reachable", return_value=True),
            mock.patch("mihomo_mac.cli._api_request", return_value=(200, b'{"version":"v1.19"}')),
            mock.patch("mihomo_mac.cli._enable_proxy_on_services") as mock_enable,
        ):
            rc = cmd_proxy(args)
        self.assertEqual(rc, 2)
        mock_enable.assert_not_called()

    def test_service_stop_disables_our_system_proxy_first(self) -> None:
        events = []
        args = mock.Mock(action="stop", target="core", controller=None)
        ours_summary = summarize_system_proxy(
            parse_scutil_proxy(
                "<dictionary> {\n  HTTPEnable : 1\n  HTTPPort : 7890\n  HTTPProxy : 127.0.0.1\n}\n"
            )
        )
        with (
            mock.patch("mihomo_mac.cli._runtime_endpoints", return_value=(7890, "127.0.0.1:9090", "sec")),
            mock.patch("mihomo_mac.cli.read_system_proxy", return_value=ours_summary),
            mock.patch("mihomo_mac.cli._get_all_enabled_services", return_value=["Wi-Fi"]),
            mock.patch("mihomo_mac.cli._disable_proxy_on_services", side_effect=lambda s, clear_pac=False: events.append(("disable", s))),
            mock.patch("mihomo_mac.cli._bootout_if_loaded", side_effect=lambda l: events.append(("bootout", l))),
        ):
            rc = cmd_service(args)
        self.assertEqual(rc, 0)
        self.assertEqual(events, [("disable", ["Wi-Fi"]), ("bootout", "com.user.mihomo")])


class TestPhase1RulesSubsMode(unittest.TestCase):
    def test_custom_rules_prepend_and_append_before_match(self) -> None:
        sources = _sample_sources()
        sources["rules_prepend"] = ["DOMAIN-SUFFIX,openai.com,PROXY"]
        sources["rules_append"] = ["DOMAIN-SUFFIX,corp.example,DIRECT"]
        docs = {
            "primary-node": _sample_doc(
                "orig-a",
                rules=["DOMAIN-SUFFIX,github.com,PROXY", "MATCH,FINAL"],
                with_dns=True,
            ),
            "backup-node": _sample_doc("orig-b"),
        }
        merged = merge_subscriptions(sources, docs, secret="sec")
        self.assertEqual(
            merged["rules"],
            [
                "DOMAIN-SUFFIX,openai.com,PROXY",
                "DOMAIN-SUFFIX,github.com,PROXY",
                "DOMAIN-SUFFIX,corp.example,DIRECT",
                "MATCH,FINAL",
            ],
        )

    def test_rule_add_rm_and_rollback_on_validation_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td)
            write_private_file(cfg_dir / "sources.json", json.dumps(_sample_sources()).encode("utf-8"))
            write_private_file(cfg_dir / "sources/primary-node.yaml", json.dumps(_sample_doc("a", with_dns=True)).encode("utf-8"))
            write_private_file(cfg_dir / "sources/backup-node.yaml", json.dumps(_sample_doc("b")).encode("utf-8"))

            with (
                mock.patch.dict(os.environ, {"MIHOMO_CONFIG_DIR": str(cfg_dir), "MIHOMO_BIN": str(cfg_dir / "no-bin")}),
                mock.patch("mihomo_mac.cli._api_request", return_value=(204, b"")),
            ):
                rc = cmd_rule(mock.Mock(rule_action="add", rule="DOMAIN-SUFFIX,openai.com,PROXY", append=False, no_apply=False))
                self.assertEqual(rc, 0)
                loaded = load_sources(cfg_dir)
                self.assertEqual(loaded["rules_prepend"], ["DOMAIN-SUFFIX,openai.com,PROXY"])
                built = json.loads((cfg_dir / "config.yaml").read_text(encoding="utf-8"))
                self.assertEqual(built["rules"][0], "DOMAIN-SUFFIX,openai.com,PROXY")

                # Rollback when build_config fails validation
                with mock.patch("mihomo_mac.cli.build_config", side_effect=ConfigError("bad rule syntax")):
                    rc_bad = cmd_rule(mock.Mock(rule_action="add", rule="BADTYPE,foo,DIRECT", append=False, no_apply=False))
                self.assertEqual(rc_bad, 1)
                self.assertEqual(load_sources(cfg_dir)["rules_prepend"], ["DOMAIN-SUFFIX,openai.com,PROXY"])

                # Remove by 1-based index
                rc_rm = cmd_rule(mock.Mock(rule_action="rm", target="1", append=False, no_apply=True))
                self.assertEqual(rc_rm, 0)
                self.assertEqual(load_sources(cfg_dir)["rules_prepend"], [])

                # Custom bypass domains merged with defaults
                self.assertEqual(cmd_rule(mock.Mock(rule_action="bypass", bypass_action="add", domain="*.corp.internal")), 0)
                effective = _effective_bypass_domains(cfg_dir)
                self.assertIn("*.corp.internal", effective)
                self.assertIn("localhost", effective)
                self.assertEqual(cmd_rule(mock.Mock(rule_action="bypass", bypass_action="rm", domain="*.corp.internal")), 0)
                self.assertNotIn("*.corp.internal", _effective_bypass_domains(cfg_dir))

    def test_sub_management_add_primary_rename_rm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_dir = Path(td)
            write_private_file(cfg_dir / "sources.json", json.dumps(_sample_sources()).encode("utf-8"))
            write_private_file(cfg_dir / "sources/backup-node.yaml", b"proxies: []\n")

            with mock.patch.dict(os.environ, {"MIHOMO_CONFIG_DIR": str(cfg_dir)}):
                rc_add = cmd_sub(
                    argparse.Namespace(
                        sub_action="add",
                        id="sg-node",
                        url="https://example.net/secret/sg.yaml",
                        name="SG-1",
                        primary=False,
                        insecure_tls=False,
                        ca_file=None,
                    )
                )
                self.assertEqual(rc_add, 0)
                self.assertEqual(len(load_sources(cfg_dir)["subscriptions"]), 3)

                # Cannot remove current primary
                rc_rm_pri = cmd_sub(argparse.Namespace(sub_action="rm", id="primary-node", keep_cache=False))
                self.assertEqual(rc_rm_pri, 1)

                # Switch primary, rename, then remove backup
                self.assertEqual(cmd_sub(argparse.Namespace(sub_action="set-primary", id="sg-node")), 0)
                primaries = [s["id"] for s in load_sources(cfg_dir)["subscriptions"] if s.get("primary")]
                self.assertEqual(primaries, ["sg-node"])

                self.assertEqual(cmd_sub(argparse.Namespace(sub_action="rename", id="sg-node", name="SG-Prime", clear=False)), 0)
                sg = next(s for s in load_sources(cfg_dir)["subscriptions"] if s["id"] == "sg-node")
                self.assertEqual(sg["name_override"], "SG-Prime")

                self.assertEqual(cmd_sub(argparse.Namespace(sub_action="rm", id="backup-node", keep_cache=False)), 0)
                self.assertFalse((cfg_dir / "sources/backup-node.yaml").exists())
                self.assertEqual(stat.S_IMODE((cfg_dir / "sources.json").stat().st_mode), 0o600)

    def test_mode_get_and_patch(self) -> None:
        calls = []

        def fake_api(ctrl, sec, method, path, payload=None, timeout=5):
            calls.append((method, path, payload))
            if method == "GET":
                return 200, b'{"mode":"rule"}'
            return 204, b""

        with (
            mock.patch("mihomo_mac.cli._runtime_endpoints", return_value=(7890, "127.0.0.1:9090", "sec")),
            mock.patch("mihomo_mac.cli._api_request", side_effect=fake_api),
        ):
            self.assertEqual(cmd_mode(mock.Mock(mode=None, controller=None)), 0)
            self.assertEqual(cmd_mode(mock.Mock(mode="global", controller=None)), 0)
            self.assertEqual(cmd_mode(mock.Mock(mode="bogus", controller=None)), 2)

        self.assertEqual(calls[0], ("GET", "/configs", None))
        self.assertEqual(calls[1], ("PATCH", "/configs", {"mode": "global"}))


class TestUpgradeAndMenubarInstall(unittest.TestCase):
    def _make_menubar_zip(self, bad_path: bool = False) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            if bad_path:
                zf.writestr("../escape.txt", b"boom")
            else:
                zf.writestr("Byway.app/Contents/Info.plist", b"<plist/>")
                zf.writestr("Byway.app/Contents/MacOS/Byway", b"#!/bin/sh\necho ok\n")
        return buf.getvalue()

    def test_safe_extract_menubar_zip_verifies_sha256_and_blocks_zip_slip(self) -> None:
        good_bytes = self._make_menubar_zip(bad_path=False)
        good_sha = hashlib.sha256(good_bytes).hexdigest()
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "Byway.app"
            with mock.patch("mihomo_mac.cli._run", return_value=mock.Mock(returncode=0)):
                installed = _safe_extract_menubar_zip(good_bytes, dest, expected_sha256=good_sha)
            self.assertEqual(installed, dest)
            self.assertTrue((dest / "Contents/MacOS/Byway").exists())

            with self.assertRaises(RuntimeError):
                _safe_extract_menubar_zip(good_bytes, dest, expected_sha256="0" * 64)

            bad_bytes = self._make_menubar_zip(bad_path=True)
            with self.assertRaises(RuntimeError):
                _safe_extract_menubar_zip(bad_bytes, dest)

    def test_install_menubar_from_zip(self) -> None:
        good_bytes = self._make_menubar_zip(bad_path=False)
        with tempfile.TemporaryDirectory() as td:
            zip_path = Path(td) / "Byway-universal.zip"
            zip_path.write_bytes(good_bytes)
            dest = Path(td) / "Applications/Byway.app"
            with mock.patch("mihomo_mac.cli._run", return_value=mock.Mock(returncode=0)):
                rc = cmd_install_menubar(
                    argparse.Namespace(
                        from_zip=str(zip_path),
                        sha256=hashlib.sha256(good_bytes).hexdigest(),
                        build=False,
                        prebuilt=False,
                        version="latest",
                        proxy=None,
                        dest=str(dest),
                        restart=False,
                    )
                )
            self.assertEqual(rc, 0)
            self.assertTrue((dest / "Contents/MacOS/Byway").exists())

    def test_upgrade_check_and_dirty_tree_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_repo = Path(td)
            (fake_repo / ".git").mkdir()

            def fake_run_check(cmd, timeout=15, check=False):
                if "fetch" in cmd:
                    return mock.Mock(returncode=0, stdout="", stderr="")
                if "rev-parse" in cmd:
                    return mock.Mock(returncode=0, stdout="abc1234\n", stderr="")
                if "rev-list" in cmd:
                    return mock.Mock(returncode=0, stdout="0\t2\n", stderr="")
                if "log" in cmd:
                    return mock.Mock(returncode=0, stdout="def5678 feat: shiny\n", stderr="")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with (
                mock.patch("mihomo_mac.cli.REPO_ROOT", fake_repo),
                mock.patch("mihomo_mac.cli._run", side_effect=fake_run_check),
            ):
                rc = cmd_upgrade(
                    argparse.Namespace(
                        check=True,
                        core=False,
                        ui=False,
                        all=False,
                        no_menubar=False,
                        rebuild_menubar=False,
                        proxy=None,
                    )
                )
            self.assertEqual(rc, 0)

            # Dirty tree must refuse to pull
            with (
                mock.patch("mihomo_mac.cli.REPO_ROOT", fake_repo),
                mock.patch(
                    "mihomo_mac.cli._run",
                    return_value=mock.Mock(returncode=0, stdout=" M mihomo_mac/cli.py\n", stderr=""),
                ),
            ):
                rc_dirty = cmd_upgrade(
                    argparse.Namespace(
                        check=False,
                        core=False,
                        ui=False,
                        all=False,
                        no_menubar=False,
                        rebuild_menubar=False,
                        proxy=None,
                    )
                )
            self.assertEqual(rc_dirty, 1)

    def test_shell_reload_hint_across_shells(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            self.assertEqual(
                _shell_reload_hint({"HOME": str(home), "SHELL": "/bin/zsh"}),
                "source ~/.zshrc",
            )
            zdot = home / ".config" / "zsh"
            self.assertEqual(
                _shell_reload_hint({"HOME": str(home), "SHELL": "/bin/zsh", "ZDOTDIR": str(zdot)}),
                "source ~/.config/zsh/.zshrc",
            )
            self.assertEqual(
                _shell_reload_hint({"HOME": str(home), "SHELL": "/bin/bash"}),
                "source ~/.bash_profile",
            )
            (home / ".profile").write_text("# profile\n", encoding="utf-8")
            self.assertEqual(
                _shell_reload_hint({"HOME": str(home), "SHELL": "/bin/bash"}),
                "source ~/.profile",
            )
            self.assertEqual(
                _shell_reload_hint({"HOME": str(home), "SHELL": "/opt/homebrew/bin/fish"}),
                "source ~/.config/fish/conf.d/byway.fish",
            )
            self.assertIn(
                "PATH",
                _shell_reload_hint({"HOME": str(home), "SHELL": "/opt/homebrew/bin/nu"}),
            )

    def test_proxy_zsh_works_in_both_zsh_and_bash(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        proxy_zsh = repo_root / "shell" / "proxy.zsh"
        for shell_bin in ("/bin/bash", "/bin/zsh"):
            if not Path(shell_bin).exists():
                continue
            script = (
                f'BYWAY_CTL=/usr/bin/true source "{proxy_zsh}" && '
                '_byway_set_env 127.0.0.1 17890 && '
                'test "$http_proxy" = "http://127.0.0.1:17890" && '
                'test "$all_proxy" = "socks5h://127.0.0.1:17890" && '
                'byway env off >/dev/null && '
                'test -z "${http_proxy:-}" && '
                'byway env status | grep -q "direct"'
            )
            proc = subprocess.run(
                [shell_bin, "-c", script],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"{shell_bin} failed: {proc.stderr}\n{proc.stdout}")

    def test_install_sh_multi_shell_isolated_home(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("install.sh targets macOS (Darwin)")
        repo_root = Path(__file__).resolve().parent.parent
        install_sh = repo_root / "install.sh"

        def run_install(home: Path, extra_env: dict[str, str], args: list[str] | None = None) -> subprocess.CompletedProcess[str]:
            env = {
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "HOME": str(home),
                **extra_env,
            }
            return subprocess.run(
                ["/bin/bash", str(install_sh), *(args or [])],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )

        # 1. Fresh zsh (no ~/.zshrc yet) + idempotent rerun
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            p1 = run_install(home, {"SHELL": "/bin/zsh"})
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertTrue((home / ".local/bin/byway").is_symlink())
            self.assertTrue((home / ".local/bin/mihomoctl").is_symlink())
            zshrc = (home / ".zshrc").read_text(encoding="utf-8")
            self.assertIn("# >>> byway >>>", zshrc)
            self.assertIn("shell/proxy.zsh", zshrc)
            p2 = run_install(home, {"SHELL": "/bin/zsh"})
            self.assertEqual(p2.returncode, 0, p2.stderr)
            self.assertEqual((home / ".zshrc").read_text(encoding="utf-8"), zshrc)

        # 2. Custom ZDOTDIR
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            zdot = home / ".config" / "zsh"
            p = run_install(home, {"SHELL": "/bin/zsh", "ZDOTDIR": str(zdot)})
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue((zdot / ".zshrc").exists())
            self.assertFalse((home / ".zshrc").exists())
            self.assertIn("source ~/.config/zsh/.zshrc", p.stdout)

        # 3. Bash with existing ~/.profile (must not shadow ~/.profile by creating ~/.bash_profile)
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / ".profile").write_text("export FOO=bar\n", encoding="utf-8")
            p = run_install(home, {"SHELL": "/bin/bash"})
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertFalse((home / ".bash_profile").exists())
            profile_txt = (home / ".profile").read_text(encoding="utf-8")
            self.assertIn("BASH_VERSION", profile_txt)
            self.assertIn("shell/proxy.zsh", profile_txt)
            self.assertIn("source ~/.profile", p.stdout)

        # 4. Bash fresh (creates ~/.bash_profile)
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            p = run_install(home, {"SHELL": "/bin/bash"})
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue((home / ".bash_profile").exists())
            self.assertIn("source ~/.bash_profile", p.stdout)

        # 5. Fish (writes conf.d/byway.fish, idempotent)
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            p1 = run_install(home, {"SHELL": "/opt/homebrew/bin/fish"})
            self.assertEqual(p1.returncode, 0, p1.stderr)
            fish_conf = home / ".config/fish/conf.d/byway.fish"
            self.assertTrue(fish_conf.exists())
            txt = fish_conf.read_text(encoding="utf-8")
            self.assertIn("shell/proxy.fish", txt)
            self.assertIn("fish_add_path", txt)
            p2 = run_install(home, {"SHELL": "/opt/homebrew/bin/fish"})
            self.assertEqual(p2.returncode, 0, p2.stderr)
            self.assertIn("leaving unchanged", p2.stdout)

        # 6. Unknown shell (nu): links CLI, skips rc files, exits 0 with helpful message
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            p = run_install(home, {"SHELL": "/opt/homebrew/bin/nu"})
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue((home / ".local/bin/byway").is_symlink())
            self.assertFalse((home / ".zshrc").exists())
            self.assertIn("automatic shell integration supports zsh, bash, and fish", p.stdout)

        # 7. --no-shell / --no-zshrc and --shell override
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            p = run_install(home, {"SHELL": "/bin/zsh"}, ["--no-shell"])
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertFalse((home / ".zshrc").exists())
            p_override = run_install(home, {"SHELL": "/bin/zsh"}, ["--shell", "fish"])
            self.assertEqual(p_override.returncode, 0, p_override.stderr)
            self.assertTrue((home / ".config/fish/conf.d/byway.fish").exists())
            self.assertFalse((home / ".zshrc").exists())

    def test_proxy_zsh_configured_port_fallback(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        proxy_zsh = repo_root / "shell" / "proxy.zsh"
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cfg_dir = home / ".config" / "byway"
            cfg_dir.mkdir(parents=True)
            # sources.json without mixed_port should still fall back to 7890
            (cfg_dir / "sources.json").write_text('{"subscriptions": []}\n', encoding="utf-8")
            script = f'HOME="{home}" BYWAY_CTL=/usr/bin/true source "{proxy_zsh}" && _byway_configured_port'
            for shell_bin in ("/bin/bash", "/bin/zsh"):
                if not Path(shell_bin).exists():
                    continue
                proc = subprocess.run([shell_bin, "-c", script], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.strip(), "7890")

    def test_uninstall_sh_cleans_multi_shell_configs_isolated(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("uninstall.sh targets macOS (Darwin)")
        repo_root = Path(__file__).resolve().parent.parent
        uninstall_sh = repo_root / "uninstall.sh"

        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            # Place a no-op stub at ~/.local/bin/byway so uninstall.sh never calls launchctl/networksetup
            bin_dir = home / ".local" / "bin"
            bin_dir.mkdir(parents=True)
            stub = bin_dir / "byway"
            stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            stub.chmod(0o755)

            zdot = home / ".config" / "zsh"
            zdot.mkdir(parents=True)
            (zdot / ".zshrc").write_text(
                "export KEEP_ME=1\n\n# >>> byway >>>\nsource /x/shell/proxy.zsh\n# <<< byway <<<\n",
                encoding="utf-8",
            )
            (home / ".profile").write_text(
                "export PROFILE_KEEP=1\n\n# >>> byway >>>\n. /x/shell/proxy.zsh\n# <<< byway <<<\n",
                encoding="utf-8",
            )
            fish_conf = home / ".config" / "fish" / "conf.d" / "byway.fish"
            fish_conf.parent.mkdir(parents=True)
            fish_conf.write_text("# >>> byway >>>\nsource /x/shell/proxy.fish\n# <<< byway <<<\n", encoding="utf-8")

            env = {
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
                "HOME": str(home),
                "SHELL": "/opt/homebrew/bin/fish",
                "ZDOTDIR": str(zdot),
            }
            proc = subprocess.run(
                ["/bin/bash", str(uninstall_sh)],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(stub.exists())
            self.assertFalse(fish_conf.exists())
            self.assertEqual((zdot / ".zshrc").read_text(encoding="utf-8"), "export KEEP_ME=1\n")
            self.assertEqual((home / ".profile").read_text(encoding="utf-8"), "export PROFILE_KEEP=1\n")
            self.assertIn("set -e http_proxy", proc.stdout)


if __name__ == "__main__":
    unittest.main()
