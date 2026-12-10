"""Exercise the actual startup decision without a real radio or credentials."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

spec=importlib.util.spec_from_file_location('hotspot',Path(__file__).parent/'hotspot/duck-hotspot-setup.py')
wifi=importlib.util.module_from_spec(spec);spec.loader.exec_module(wifi)

class Boot(unittest.TestCase):
    def boot(self, saved, ip):
        with tempfile.TemporaryDirectory() as tmp, patch.object(wifi,'RUNTIME',Path(tmp)), patch.object(wifi,'Setup') as factory, patch.object(wifi,'find_wifi',return_value='wlan0'), patch.object(wifi,'station_ip',return_value=ip), patch.object(wifi.time,'sleep') as pause, patch.object(wifi,'nmcli',return_value='wifi:yes' if saved else ''), patch.object(wifi.socketserver,'ThreadingUnixStreamServer') as server:
            (Path(tmp)/'setup.sock').touch()
            server.side_effect=lambda address,handler: (Path(address).touch() or MagicMock())
            wifi.main()
            factory.assert_called_once_with('wlan0','躺平鸭')
            return factory.return_value,pause.call_count
    def test_first_boot(self):
        s,n=self.boot(False,'');s.recover_ap.assert_called_once();self.assertEqual(n,3)
    def test_saved_but_unreachable(self):
        s,n=self.boot(True,'');s.recover_ap.assert_called_once();self.assertEqual(n,30)
    def test_home_network_connected(self):
        s,_=self.boot(True,'192.168.8.22');s.recover_ap.assert_not_called();s.state.assert_called_once_with('connected',ip='192.168.8.22')
    def test_join_failed_returns_to_ap(self):
        s=wifi.Setup('wlan0','躺平鸭')
        with tempfile.TemporaryDirectory() as tmp, patch.object(wifi,'WIFI_PROFILES',Path(tmp)),patch.object(wifi,'load_profile'),patch.object(wifi,'nmcli',return_value=s.ap_id),patch.object(wifi.time,'sleep'),patch.object(s,'activate',side_effect=wifi.NetworkError('fixture')),patch.object(s,'recover_ap') as ap:
            s.join(('fixture','test-only','wpa-psk',False),True);ap.assert_called_once()
