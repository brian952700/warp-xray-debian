"""End-to-end file transactions with simulated proxy services."""
import argparse
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_warp_xray import wx


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.cfg = self.root / 'config.json'
        self.base = self.root / 'data'
        self.base.mkdir()
        self.initial = {'outbounds': [{'protocol': 'freedom', 'tag': 'direct'}],
                        'inbounds': [{'protocol': 'vmess', 'port': 17401}],
                        'routing': {'rules': [{'type': 'field', 'network': 'tcp,udp',
                                               'outboundTag': 'direct'}]}}
        wx.save(self.cfg, self.initial)
        self.original = self.cfg.read_bytes()
        self.args = argparse.Namespace(config=self.cfg, service='v2ray.service', domains=None,
                                       add_sniffing=False, rule_index=0, plan=None)
        for name, value in dict(BASE=self.base, INSTALL_ROOT=self.root / 'tools',
                                WRAPPER=self.root / 'wrapper', WARP_KEY=self.root / 'key',
                                WARP_REPO=self.root / 'repo', WARP_DIRS=[], HEALTH_UNITS=[],
                                mutation_lock=contextlib.nullcontext).items():
            stack.enter_context(patch.object(wx, name, value))
        stack.enter_context(patch.object(wx.os, 'chown', create=True))
        self.context = stack.enter_context(patch.object(wx, 'service_context', return_value='v2ray'))
        self.validate = stack.enter_context(patch.object(wx, 'validate'))
        self.restart = stack.enter_context(patch.object(wx, 'restart_xray'))
        self.probe = stack.enter_context(patch.object(wx, 'probe', return_value=(True, {}, '')))
        self.confirm = stack.enter_context(patch.object(wx.ui, 'confirm', return_value=True))
        self.output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def old_install(self, custom=False):
        with patch.object(wx, 'DOMAINS', wx.HISTORICAL_DOMAINS[0]):
            plan = wx.prepare(self.args)
        m = wx.load(plan / 'manifest.json')
        if custom:
            m['domain_source'] = 'custom'
        else:
            del m['domain_source']
        wx.save(plan / 'manifest.json', m)
        wx.apply(argparse.Namespace(plan=plan))
        self.restart.reset_mock()
        return plan

    def test_legacy_update_keeps_original_and_noop_does_not_restart(self):
        first = self.old_install()
        prior = self.cfg.read_bytes()
        wx.update_rules(self.args)
        plan, m = wx.select_uninstall_plan()
        self.assertNotEqual(first, plan)
        self.assertEqual((plan / 'original.json').read_bytes(), self.original)
        self.assertEqual((plan / 'previous.json').read_bytes(), prior)
        self.assertIn('antigravity.google', self.output.getvalue())
        self.assertEqual(wx.load(self.cfg), wx.patch_config(self.initial, wx.DOMAINS, 0))
        self.assertEqual(m['domain_source'], 'builtin')
        with patch.object(wx, 'save') as save:
            wx.update_rules(self.args)
            save.assert_not_called()
        self.restart.assert_called_once_with('v2ray.service')
        wx.restore_for_uninstall(plan, m)
        self.assertEqual(self.cfg.read_bytes(), self.original)

    def test_custom_source_is_kept_even_when_it_matches_an_old_default(self):
        self.old_install(custom=True)
        with self.assertRaisesRegex(ValueError, '自定义'):
            wx.update_rules(self.args)
        self.restart.assert_not_called()

    def test_user_cancel_and_later_edits_are_preserved(self):
        self.old_install()
        self.confirm.return_value = False
        wx.update_rules(self.args)
        self.assertEqual(len(list(self.base.glob('plan-*'))), 1)

        def edit(*args):
            self.cfg.write_bytes(b'{"edited":true}')
            return True
        self.confirm.side_effect = edit
        with self.assertRaises(ValueError):
            wx.update_rules(self.args)
        self.assertEqual(self.cfg.read_bytes(), b'{"edited":true}')
        self.restart.assert_not_called()

    def test_rollback_keeps_previous_version_selectable(self):
        prior = self.old_install()
        before = self.cfg.read_bytes()
        self.restart.side_effect = [ValueError('failed'), None]
        with self.assertRaisesRegex(ValueError, '已恢复操作前'):
            wx.update_rules(self.args)
        self.assertEqual(self.cfg.read_bytes(), before)
        self.assertEqual(wx.select_uninstall_plan()[0], prior)

    def test_invalid_candidate_has_no_partial_plan(self):
        self.validate.side_effect = subprocess.CalledProcessError(1, ['v2ray'])
        with self.assertRaises(subprocess.CalledProcessError):
            wx.prepare(self.args)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_route_conflicts_and_partial_rules(self):
        legacy = dict(self.initial, routing={'settings': self.initial['routing']})
        with self.assertRaisesRegex(ValueError, 'settings.rules'):
            wx.patch_config(legacy, wx.DOMAINS, 0)
        with self.assertRaisesRegex(ValueError, '抢先匹配'):
            wx.patch_config(self.initial, wx.DOMAINS, 1)
        cfg = wx.patch_config(self.initial, wx.DOMAINS, 0)
        cfg['outbounds'][1]['settings']['servers'][0]['port'] = 1234
        self.assertEqual(wx.inspect_rules(cfg)[0], '残缺或冲突')
        cfg['routing']['rules'].pop(0)
        self.assertIsNone(wx.inspect_rules(cfg)[2])

    def test_start_stability_is_longer_than_one_second(self):
        self.restart.side_effect = None
        states = [{'SubState': 'running', 'MainPID': '325'}] * 2 + [{'ActiveState': 'failed'}]
        with patch.object(wx, 'service_properties', side_effect=states), patch.object(wx, 'run'), \
                patch.object(wx.time, 'sleep'), self.assertRaises(ValueError):
            ORIGINAL_RESTART('v2ray.service')

    def test_invalid_target_blocks_install_before_mutation(self):
        self.context.side_effect = ValueError('wrong target')
        with patch.object(wx, 'local_units', return_value={}), patch.object(wx, 'install_warp') as install, \
                patch.object(wx, 'ask_config', return_value=(self.cfg, self.initial)), \
                patch.object(wx, 'ask_service', return_value='v2ray.service'), self.assertRaises(ValueError):
            wx.setup(None)
        install.assert_not_called()

    def test_cleanup_only_own_interrupted_install(self):
        self.args.plan = plan = wx.prepare(self.args)
        receipt = plan / 'warp-setup.json'
        with patch.object(wx.ui, 'ask', return_value='CLEANUP'), patch.object(wx, 'apt') as apt, \
                patch.object(wx, 'package_installed', return_value=True):
            wx.save(receipt, {'kind': 'existing'})
            with self.assertRaises(ValueError):
                wx.cleanup_setup(self.args)
            apt.assert_not_called()
            wx.save(receipt, {'kind': 'new'})
            wx.cleanup_setup(self.args)
            apt.assert_called_once_with(['purge', '-y', 'cloudflare-warp'])
            self.assertFalse(receipt.exists())
            self.assertEqual(self.cfg.read_bytes(), self.original)

    def test_version_prune_preview_and_keep_previous(self):
        releases = wx.INSTALL_ROOT / 'releases'
        dirs = [releases / (c * 40) for c in 'abcd']
        for d in dirs:
            d.mkdir(parents=True)
            for file in ('warp-xray.py', 'warp-xray.sh'):
                (d / file).touch()
        (dirs[3] / 'local').touch()
        wx.WRAPPER.write_text(f'exec python3 "{dirs[0] / "warp-xray.py"}"')
        (wx.INSTALL_ROOT / 'previous-release').write_text(dirs[1].name)
        self.confirm.return_value = False
        wx.prune(None)
        self.assertTrue(dirs[2].exists())
        self.confirm.return_value = True
        wx.prune(None)
        self.assertEqual([d.is_dir() for d in dirs], [True, True, False, True])


ORIGINAL_RESTART = wx.restart_xray


class InterfaceTests(unittest.TestCase):
    def test_status_local_timeout_still_probes_all_families(self):
        with patch.object(wx, 'run', side_effect=subprocess.TimeoutExpired('systemctl', 4)), \
                patch.object(wx, 'client_status', return_value=(True, 'connected')), \
                patch.object(wx, 'probe', return_value=(True, {}, '')) as probe, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            wx.status(None)
        self.assertEqual(probe.call_count, 3)
        self.assertIn('未知', output.getvalue())
        self.assertIn('IPv4', output.getvalue())

    def test_detect_v2ray_defaults_from_running_service(self):
        data = 'Id=v2ray.service\nActiveState=active\nMainPID=10\n\nId=warp-svc.service\nActiveState=active'
        with patch.object(wx, 'run', return_value=subprocess.CompletedProcess([], 0, data, '')), \
                patch.object(wx, 'process_config', return_value='/etc/v2ray/custom.json'), \
                patch.object(wx, 'ask_config', return_value=('/etc/v2ray/custom.json', {})) as config, \
                patch.object(wx, 'ask_service', return_value='v2ray.service') as service, \
                patch.object(wx, 'service_context', return_value='v2ray'), contextlib.redirect_stdout(io.StringIO()):
            wx.choose_target()
        config.assert_called_once_with('/etc/v2ray/custom.json')
        service.assert_called_once_with('v2ray.service')

    def test_menu_after_cancelled_uninstall(self):
        with patch.object(wx, 'local_units', return_value={}), \
                patch.object(wx.ui, 'ask', side_effect=['7', '0']) as ask, \
                patch.object(wx, 'uninstall', return_value=None):
            wx.menu(None)
        self.assertEqual(ask.call_count, 2)
