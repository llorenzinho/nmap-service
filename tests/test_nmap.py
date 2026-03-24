"""
Test unitari per i componenti nmap (modelli, validatori, parser XML).
Non richiedono nmap installato né un database: sono puri unit test.
"""

import pytest
from pydantic import ValidationError

from nmap_service.cmd.models import (
    CommandResult,
    NmapResult,
    NmapScanConfig,
    PortInfo,
)
from nmap_service.cmd.nmap import NmapRunner
from nmap_service.config.runner import NmapCfg

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_xml(hosts: list[dict]) -> str:
    """Genera XML nmap minimale con gli host indicati."""
    host_blocks = []
    for h in hosts:
        ports_xml = ""
        for p in h.get("ports", []):
            service_tag = f'<service name="{p["service"]}"/>' if "service" in p else ""
            ports_xml += (
                f'<port protocol="{p["protocol"]}" portid="{p["port"]}">'
                f'<state state="{p["state"]}"/>{service_tag}</port>'
            )
        host_blocks.append(
            f"<host>"
            f'<address addr="{h["ip"]}" addrtype="ipv4"/>'
            f"<ports>{ports_xml}</ports>"
            f"</host>"
        )
    return f'<?xml version="1.0"?><nmaprun>{"".join(host_blocks)}</nmaprun>'


# ---------------------------------------------------------------------------
# NmapScanConfig – validatori
# ---------------------------------------------------------------------------


class TestNmapScanConfig:
    def test_valid_minimal(self):
        cfg = NmapScanConfig(target="192.168.1.1")
        assert cfg.target == "192.168.1.1"
        assert cfg.ports is None
        assert cfg.extra_flags == ""

    def test_valid_with_ports_range(self):
        cfg = NmapScanConfig(target="10.0.0.1", ports="1-1024")
        assert cfg.ports == "1-1024"

    def test_valid_with_ports_list(self):
        cfg = NmapScanConfig(target="10.0.0.1", ports="22,80,443")
        assert cfg.ports == "22,80,443"

    def test_target_stripped_of_whitespace(self):
        cfg = NmapScanConfig(target="  192.168.1.1  ")
        assert cfg.target == "192.168.1.1"

    def test_target_empty_raises(self):
        with pytest.raises(ValidationError, match="target"):
            NmapScanConfig(target="")

    def test_target_whitespace_only_raises(self):
        with pytest.raises(ValidationError):
            NmapScanConfig(target="   ")

    def test_ports_invalid_pattern_raises(self):
        with pytest.raises(ValidationError, match="ports"):
            NmapScanConfig(target="10.0.0.1", ports="abc-invalid")

    def test_ports_with_letters_raises(self):
        with pytest.raises(ValidationError):
            NmapScanConfig(target="10.0.0.1", ports="22,http")

    @pytest.mark.parametrize(
        "flag", ["-oX file.xml", "-oA out", "-oN out.txt", "-oG out.gnmap"]
    )
    def test_extra_flags_output_flags_raise(self, flag):
        with pytest.raises(ValidationError, match="extra_flags"):
            NmapScanConfig(target="10.0.0.1", extra_flags=flag)

    def test_extra_flags_stripped(self):
        cfg = NmapScanConfig(target="10.0.0.1", extra_flags="  -sV  ")
        assert cfg.extra_flags == "-sV"

    def test_timeout_must_be_positive(self):
        with pytest.raises(ValidationError):
            NmapScanConfig(target="10.0.0.1", timeout=0)

    def test_timeout_negative_raises(self):
        with pytest.raises(ValidationError):
            NmapScanConfig(target="10.0.0.1", timeout=-1)


# ---------------------------------------------------------------------------
# PortInfo – validatori
# ---------------------------------------------------------------------------


class TestPortInfo:
    def test_valid_tcp_port(self):
        p = PortInfo(port=22, protocol="tcp", service="ssh")
        assert p.port == 22
        assert p.protocol == "tcp"

    def test_protocol_normalized_to_lowercase(self):
        p = PortInfo(port=80, protocol="TCP")
        assert p.protocol == "tcp"

    def test_valid_udp(self):
        p = PortInfo(port=53, protocol="UDP", service="dns")
        assert p.protocol == "udp"

    def test_valid_sctp(self):
        p = PortInfo(port=36412, protocol="sctp")
        assert p.protocol == "sctp"

    def test_invalid_protocol_raises(self):
        with pytest.raises(ValidationError, match="Protocollo"):
            PortInfo(port=80, protocol="icmp")

    def test_port_out_of_range_raises(self):
        with pytest.raises(ValidationError):
            PortInfo(port=0, protocol="tcp")
        with pytest.raises(ValidationError):
            PortInfo(port=65536, protocol="tcp")

    def test_default_service_unknown(self):
        p = PortInfo(port=12345, protocol="tcp")
        assert p.service == "unknown"


# ---------------------------------------------------------------------------
# CommandResult
# ---------------------------------------------------------------------------


class TestCommandResult:
    def test_success_when_returncode_zero(self):
        r = CommandResult(command="echo hi", stdout="hi\n", stderr="", returncode=0)
        assert r.success is True

    def test_failure_when_returncode_nonzero(self):
        r = CommandResult(command="false", stdout="", stderr="error", returncode=1)
        assert r.success is False

    def test_str_returns_stdout(self):
        r = CommandResult(command="echo hi", stdout="hi\n", stderr="", returncode=0)
        assert str(r) == "hi\n"

    def test_model_dump_contains_success(self):
        r = CommandResult(command="ls", stdout="", stderr="", returncode=0)
        d = r.model_dump()
        assert "success" in d
        assert d["success"] is True


# ---------------------------------------------------------------------------
# NmapResult – parser XML
# ---------------------------------------------------------------------------


class TestNmapResultXmlParsing:
    def test_single_host_single_open_port(self):
        xml = _make_xml(
            [
                {
                    "ip": "192.168.1.1",
                    "ports": [
                        {
                            "port": 22,
                            "protocol": "tcp",
                            "state": "open",
                            "service": "ssh",
                        },
                    ],
                }
            ]
        )
        result = NmapResult(xml_output=xml)
        assert len(result.hosts) == 1
        assert result.hosts[0].ip == "192.168.1.1"
        assert len(result.hosts[0].open_ports) == 1
        assert result.hosts[0].open_ports[0].port == 22
        assert result.hosts[0].open_ports[0].service == "ssh"

    def test_closed_ports_excluded(self):
        xml = _make_xml(
            [
                {
                    "ip": "10.0.0.1",
                    "ports": [
                        {"port": 22, "protocol": "tcp", "state": "open"},
                        {"port": 80, "protocol": "tcp", "state": "closed"},
                        {"port": 443, "protocol": "tcp", "state": "filtered"},
                    ],
                }
            ]
        )
        result = NmapResult(xml_output=xml)
        assert len(result.hosts[0].open_ports) == 1
        assert result.hosts[0].open_ports[0].port == 22

    def test_multiple_hosts(self):
        xml = _make_xml(
            [
                {
                    "ip": "10.0.0.1",
                    "ports": [{"port": 22, "protocol": "tcp", "state": "open"}],
                },
                {
                    "ip": "10.0.0.2",
                    "ports": [{"port": 80, "protocol": "tcp", "state": "open"}],
                },
            ]
        )
        result = NmapResult(xml_output=xml)
        assert len(result.hosts) == 2
        ips = {h.ip for h in result.hosts}
        assert ips == {"10.0.0.1", "10.0.0.2"}

    def test_host_with_no_open_ports(self):
        xml = _make_xml(
            [
                {
                    "ip": "10.0.0.5",
                    "ports": [
                        {"port": 22, "protocol": "tcp", "state": "closed"},
                    ],
                }
            ]
        )
        result = NmapResult(xml_output=xml)
        assert len(result.hosts) == 1
        assert result.hosts[0].open_ports == []

    def test_empty_host_list_when_no_hosts(self):
        xml = '<?xml version="1.0"?><nmaprun></nmaprun>'
        result = NmapResult(xml_output=xml)
        assert result.hosts == []

    def test_invalid_xml_raises_validation_error(self):
        with pytest.raises(ValidationError, match="XML"):
            NmapResult(xml_output="not-xml-at-all")

    def test_port_service_defaults_to_unknown_when_missing(self):
        xml = _make_xml(
            [
                {
                    "ip": "10.0.0.1",
                    "ports": [
                        {
                            "port": 8080,
                            "protocol": "tcp",
                            "state": "open",
                        },  # no service key
                    ],
                }
            ]
        )
        result = NmapResult(xml_output=xml)
        assert result.hosts[0].open_ports[0].service == "unknown"

    def test_multiple_open_ports_on_same_host(self):
        xml = _make_xml(
            [
                {
                    "ip": "10.0.0.1",
                    "ports": [
                        {
                            "port": 22,
                            "protocol": "tcp",
                            "state": "open",
                            "service": "ssh",
                        },
                        {
                            "port": 80,
                            "protocol": "tcp",
                            "state": "open",
                            "service": "http",
                        },
                        {
                            "port": 443,
                            "protocol": "tcp",
                            "state": "open",
                            "service": "https",
                        },
                    ],
                }
            ]
        )
        result = NmapResult(xml_output=xml)
        ports = {p.port for p in result.hosts[0].open_ports}
        assert ports == {22, 80, 443}


# ---------------------------------------------------------------------------
# NmapRunner – costruzione del comando (unit, senza eseguire nmap)
# ---------------------------------------------------------------------------


class TestNmapRunnerBuildCommand:
    @pytest.fixture()
    def runner(self):
        return NmapRunner(cfg=NmapCfg(timeout=10))

    def _build(self, runner, **kwargs) -> str:
        from nmap_service.cmd.models import NmapScanConfig

        cfg = NmapScanConfig(timeout=10, **kwargs)
        return runner._build_command(cfg)

    def test_command_contains_nmap_binary(self, runner):
        cmd = self._build(runner, target="10.0.0.1")
        assert cmd.startswith("nmap")

    def test_command_contains_target(self, runner):
        cmd = self._build(runner, target="192.168.0.1")
        assert "192.168.0.1" in cmd

    def test_command_contains_oX_flag(self, runner):
        cmd = self._build(runner, target="10.0.0.1")
        assert "-oX" in cmd
        assert "-" in cmd  # output su stdout

    def test_command_contains_ports_when_specified(self, runner):
        cmd = self._build(runner, target="10.0.0.1", ports="22,80")
        assert "-p" in cmd
        assert "22,80" in cmd

    def test_command_without_ports_has_no_p_flag(self, runner):
        cmd = self._build(runner, target="10.0.0.1")
        assert "-p " not in cmd

    def test_command_contains_extra_flags(self, runner):
        cmd = self._build(runner, target="10.0.0.1", extra_flags="-sV")
        assert "-sV" in cmd
