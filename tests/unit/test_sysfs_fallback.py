from pathlib import Path
from unittest.mock import patch

from sa_home_node import netif
from sa_home_node.monitor.sensors.hostscan import _metric_iface
from sa_home_node.wol import _is_wireless


class TestIsWirelessFallback:
    def test_wlan0_returns_true_on_permission_error(self):
        with patch.object(Path, "exists", side_effect=PermissionError(13, "Permission denied", "/sys/class/net/wlan0")):
            assert _is_wireless("wlan0") is True

    def test_eth0_returns_false_on_permission_error(self):
        with patch.object(Path, "exists", side_effect=PermissionError(13, "Permission denied", "/sys/class/net/eth0")):
            assert _is_wireless("eth0") is False


class TestIsTunFallback:
    def test_tun0_returns_false_on_permission_error(self):
        with patch.object(Path, "exists", side_effect=PermissionError(13, "Permission denied", "/sys/class/net/tun0")):
            assert netif.is_tun("tun0") is False


class TestMetricIfaceFallback:
    def test_wlan0_does_not_raise_on_permission_error(self):
        with (
            patch("os.path.exists", side_effect=PermissionError(13, "Permission denied", "/sys/class/net/wlan0/device")),
            patch("sa_home_node.monitor.sensors.hostscan.netif.is_tun", return_value=False),
        ):
            result = _metric_iface("wlan0")
        assert isinstance(result, bool)
