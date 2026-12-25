"""Bullseye compatibility checks. No live WARP registration or external traffic."""
import contextlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from test_warp_xray import wx


class BullseyeTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.folder = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        for name, value in {'DEBIAN': 11, 'BASE': self.folder, 'BOX': self.folder / 'box',
                            'BRIDGE': self.folder / 'test.socket', 'HEALTH_UNITS': []}.items():
            stack.enter_context(patch.object(wx, name, value))
        self.apt = stack.enter_context(patch.object(wx, 'apt', side_effect=AssertionError('host apt')))
        self.run = stack.enter_context(patch.object(wx, 'run', side_effect=AssertionError('host command')))
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def test_versions(self):
        for v in ('11', '11.11', '12', '13'):
            self.assertEqual(wx.debian_version(dict(ID='debian', VERSION_ID=v)), int(v.split('.')[0]))
        for data in [dict(ID='debian', VERSION_ID='10'), dict(ID='ubuntu', VERSION_ID='22'),
                     dict(ID='debian', VERSION_ID='11', VERSION_CODENAME='bookworm')]:
            with self.assertRaises(ValueError):
                wx.debian_version(data)

    def test_classic_v2ray_and_reject_ambiguous_flags(self):
        binary = self.folder / 'v2ray'
        live = self.folder / 'config.json'
        live.touch()
        argv = [str(binary), '-config', str(live)]
        self.assertEqual(wx.check_service_config(binary, argv, self.folder, None), str(live))
        checked = wx.check_service_config(binary, argv, self.folder, live)
        with patch.object(wx, 'run') as run:
            wx.validate(checked, live)
            run.assert_called_once_with([str(binary), '-test', '-config', live], capture=True)
        for extra in (['-confdir', '/tmp'], ['-config=b.json'], ['-format=jsonv5'], ['--']):
            with self.assertRaises(ValueError):
                wx.check_service_config(binary, argv + extra, self.folder, live)

    def test_reuse_and_host_upgrade_preserve_external(self):
        with patch.object(wx, 'probe', return_value=(True, {}, '')), patch.object(wx, 'start_box') as start:
            wx.install_warp(None)
            start.assert_not_called()
        with patch.object(wx, 'DEBIAN', 12), patch.object(wx, 'run') as run:
            self.assertTrue(wx.external())
            wx.remove_uninstall_components()
            run.assert_called_once_with(['systemctl', 'daemon-reload'])

    def test_external_outage_never_restarts_host_service(self):
        state = self.folder / 'health-state.json'
        wx.save(state, {'last_restart': 0, 'failures': 2})
        with patch.object(wx, 'probe', return_value=(False, {}, 'offline')):
            wx.check_warp_health(state)
        self.assertEqual(wx.load(state)['failures'], 3)

    def test_no_silent_fallback_on_unhealthy_native_client(self):
        with patch.object(wx, 'probe', return_value=(False, {}, 'offline')), \
                patch.object(wx.shutil, 'which', return_value='/usr/bin/warp-cli'), \
                self.assertRaisesRegex(ValueError, '现有 WARP'):
            wx.install_warp(None)

    def test_decline_never_provisions_docker(self):
        with patch.object(wx, 'probe', return_value=(False, {}, 'offline')), \
                patch.object(wx.shutil, 'which', return_value=None), \
                patch.object(wx.ui, 'confirm', return_value=False), self.assertRaisesRegex(ValueError, '取消'):
            wx.install_warp(None)
        self.assertFalse(wx.BOX.exists())

    def test_box_only_exposes_loopback_and_checks_identity(self):
        self.assertIn('ListenStream=127.0.0.1:40000', wx.bridge_units()[wx.BRIDGE])
        wx.BOX.mkdir()
        cid, token, image = '1' * 64, 'a' * 32, 'sha256:' + 'b' * 64
        wx.save(wx.BOX / 'owner.json', dict(label=token, id=cid, image=image))
        meta = {'Config': {'Labels': {wx.BOX_LABEL: token}}, 'Image': image,
                'HostConfig': {'NetworkMode': 'bridge', 'PortBindings': {}}}
        for mode in ['bridge', 'host']:
            meta['HostConfig']['NetworkMode'] = mode
            with patch.object(wx, 'docker', side_effect=[
                    subprocess.CompletedProcess([], 0, cid), subprocess.CompletedProcess([], 0, json.dumps([meta]))]):
                if mode == 'bridge':
                    self.assertIn(cid, wx.warp_command())
                else:
                    with self.assertRaises(ValueError):
                        wx.remove_box()
        with patch.object(wx, 'docker', return_value=subprocess.CompletedProcess([], 0, '0' * 64)), \
                self.assertRaises(ValueError):
            wx.remove_box()

    def test_custom_bridge_is_not_replaced(self):
        wx.BRIDGE.write_text('custom')
        with self.assertRaises(ValueError):
            wx.start_box()
        self.assertEqual(wx.BRIDGE.read_text(), 'custom')


def classic_test():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'config.json'
        binary = Path('/usr/bin/v2ray')
        conf = {'inbounds': [{'listen': '127.0.0.1', 'port': 12345, 'protocol': 'vmess',
                              'settings': {'clients': [{'id': str(uuid4())}]}}],
                'outbounds': [{'protocol': 'freedom', 'tag': 'direct'}]}
        wx.save(path, wx.patch_config(conf, wx.DOMAINS, 0))
        checked = wx.check_service_config(binary, [str(binary), '-config', str(path)], path.parent, path)
        wx.validate(checked, path)
        print('Debian 11 V2Ray VMess configuration passed.')


def bridge_test():
    # Build the real image and test both socket relays with a loopback echo server.
    # Do not start or register WARP in CI.
    if wx.BOX.exists() or wx.BRIDGE.exists() or not wx.shutil.which('docker'):
        raise RuntimeError('A clean runner with Docker is required')
    echo = 'systemd-socket-activate -l 127.0.0.1:40000 --accept --inetd /bin/cat &'
    with tempfile.TemporaryDirectory() as tmp, patch.object(wx, 'BASE', Path(tmp)), \
            patch.object(wx, 'BOX_START', wx.BOX_START.replace('warp-svc &', echo)):
        try:
            wx.start_box()
            cid = wx.box_id()
            wx.docker('exec', cid, 'warp-cli', '--version')
            for _ in range(30):
                if (wx.BOX / 'bridge/warp.sock').is_socket():
                    break
                time.sleep(0.5)
            with socket.create_connection(('127.0.0.1', 40000), timeout=8) as client:
                client.sendall(b'X')
                if client.recv(1) != b'X':
                    raise RuntimeError('Bridge did not return the expected test byte')
            print('WARP package and bidirectional loopback bridge verified.')
        except Exception:
            wx.docker('logs', '--tail=30', wx.BOX_NAME, check=False)
            raise
        finally:
            if wx.boxed():
                wx.remove_box()
        assert not wx.BOX.exists() and not wx.BRIDGE.exists()


if __name__ == '__main__':
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.geteuid() != 0:
        raise SystemExit('Disposable Linux CI runner only')
    {'classic': classic_test, 'bridge': bridge_test}[sys.argv[1]]()
