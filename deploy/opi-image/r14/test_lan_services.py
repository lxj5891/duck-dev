"""Run the packaged LAN adapter with isolated bus and service fixtures."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main, mock
import runpy
import tempfile

class ServiceButtons(TestCase):
    def setUp(self):
        build = runpy.run_path(str(Path(__file__).with_name("apply-standalone.py")))
        self.mod = {"__name__": "lan_service_fixture"}
        exec(compile(build["lan_service_helper"](), "lan-services.py", "exec"), self.mod)
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        root = Path(files.name)
        (root/"tty").touch()
        cfg = root/"duck.toml"
        cfg.write_text(f'[bus]\nport="{root}/tty"\n')
        self.mod["Ctx"].cfg_path = str(cfg)
        self.off = dict(hd1910=True, robotd="inactive", padd="inactive", pid=0, ready=False, policy=False)
        self.on = dict(self.off, robotd="active", padd="active", pid=3, ready=True, policy=True)
        self.enable = mock.Mock(return_value={"msg":"enabled"})
        self.start = mock.Mock(return_value={"msg":"started"})
        self.unit = mock.Mock(side_effect=[SimpleNamespace(stdout="enabled"),SimpleNamespace(stdout="disabled"),SimpleNamespace(returncode=0)])
        self.mod.update(snapshot=mock.Mock(side_effect=[self.off,self.on]),robotd_pids=lambda:[],
                        image_config_command=lambda _:True,op_enable_duck_services=self.enable,
                        op_robotd_start=self.start,user_unit=self.unit)
    def run_action(self, action, occupied=False):
        owners=SimpleNamespace(returncode=0 if occupied else 1, stdout=b"987" if occupied else b"",stderr=b"")
        with mock.patch("shutil.which",return_value="/usr/bin/fuser"),mock.patch("subprocess.run",return_value=owners):
            return self.mod["operate"](action)
    def test_other_bus_owner_blocks_both_actions(self):
        for action in ("start","enable"):
            self.mod["snapshot"].side_effect=None
            self.mod["snapshot"].return_value=self.off
            with self.assertRaisesRegex(RuntimeError,"总线"):self.run_action(action,occupied=True)
        self.enable.assert_not_called()
        self.start.assert_not_called()
    def test_start_calls_only_robotd_and_reads_back(self):
        self.assertTrue(self.run_action("start")["ready"])
        self.start.assert_called_once_with({})
        self.enable.assert_not_called()
    def test_full_enable_does_not_reenable_conflicting_setup_voice(self):
        self.enable.side_effect=RuntimeError("stock refusal")
        with self.assertRaisesRegex(RuntimeError,"stock refusal"):self.run_action("enable")
        self.unit.assert_not_called()
        self.start.assert_not_called()
    def test_no_success_without_actual_unit_readback(self):
        self.mod["snapshot"].side_effect=[self.off,self.off]
        with self.assertRaisesRegex(RuntimeError,"回执"):self.run_action("enable")
        self.enable.assert_called_once_with({})

if __name__=="__main__":main()
