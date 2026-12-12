"""Exercise real Xray and V2Fly with disposable loopback services in Linux CI."""

import hashlib
import zipfile

from argparse import Namespace
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4


def systemctl(*args, check=True):
    return subprocess.run(['systemctl', *args], check=check, timeout=20)


def read_bytes(conn, size):
    chunk = b''
    while len(chunk) < size:
        data = conn.recv(size - len(chunk))
        if not data:
            raise RuntimeError('Unexpected SOCKS EOF')
        chunk += data
    return chunk


def verify_route(port):
    # Capture the real SOCKS request at the local WARP address, without external traffic.
    host = b'warp-test.invalid'
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(('127.0.0.1', 40000))
        listener.listen()
        listener.settimeout(6)
        with socket.create_connection(('127.0.0.1', port), timeout=6) as client:
            client.sendall(b'\x05\x01\x00')
            assert read_bytes(client, 2) == b'\x05\x00'
            client.sendall(b'\x05\x01\x00\x03' + bytes([len(host)]) + host + b'\x01\xbb')
            client.sendall(b'route-check')
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(5)
                version, n = read_bytes(conn, 2)
                assert version == 5 and 0 in read_bytes(conn, n)
                conn.sendall(b'\x05\x00')
                assert read_bytes(conn, 4) == b'\x05\x01\x00\x03'
                assert read_bytes(conn, read_bytes(conn, 1)[0]) == host
                assert read_bytes(conn, 2) == b'\x01\xbb'
                conn.sendall(b'\x05\x00\x00\x01\x7f\x00\x00\x01\x01\xbb')
                assert read_bytes(conn, 11) == b'route-check'
    print('Real routing to the loopback WARP SOCKS destination passed.', flush=True)


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true' or os.geteuid() != 0:
        raise SystemExit('Run only as root in the GitHub Actions systemd test job.')
    xray = Path(sys.argv[1]).resolve(strict=True)
    exercise(xray)
    # Official release asset digest from GitHub's releases API.
    with tempfile.TemporaryDirectory(prefix='v2fly-', dir='/run') as directory:
        archive = Path(directory) / 'v2fly.zip'
        subprocess.run(['curl', '-q', '-fsSL', '--retry', '2', '--max-time', '120',
                        'https://github.com/v2fly/v2ray-core/releases/download/v5.53.0/v2ray-linux-64.zip',
                        '-o', str(archive)], check=True)
        expected = '6bbb8aee65a57d0b12599b4b7c842b3ad0daca4436e661d94015c447cb31b4fa'
        if hashlib.sha256(archive.read_bytes()).hexdigest() != expected:
            raise RuntimeError('V2Fly archive SHA256 mismatch')
        v2ray = Path(directory) / 'v2ray'
        with zipfile.ZipFile(archive) as z:
            v2ray.write_bytes(z.read('v2ray'))
        v2ray.chmod(0o700)
        exercise(v2ray)


def exercise(binary):
    print(f'Testing {binary.name}: config, failed start, rollback, routing and restore', flush=True)
    v2 = binary.name == 'v2ray'
    flag = '-c' if v2 else '-config'
    helpers = runpy.run_path('warp-xray.py')
    unit_name = f'warp-xray-test-{uuid4().hex}.service'
    unit = Path('/run/systemd/system') / unit_name

    # Keep this port reserved until the failed Xray candidate has rolled back.
    with tempfile.TemporaryDirectory(prefix='warp-xray test ', dir='/run') as temp, socket.socket() as collision:
        work = Path(temp)
        collision.bind(('127.0.0.1', 0))
        collision.listen()
        with socket.socket() as original_port:
            original_port.bind(('127.0.0.1', 0))
            port = original_port.getsockname()[1]
        live = work / 'config.json'
        domains = work / 'test-domains.txt'
        domains.write_text('warp-test.invalid\n')
        vmess = []
        if v2:
            with socket.socket() as extra_port:
                extra_port.bind(('127.0.0.1', 0))
                vmess.append({'listen': '127.0.0.1', 'port': extra_port.getsockname()[1],
                              'protocol': 'vmess', 'settings': {'clients': [{'id': str(uuid4())}]}})
        helpers['save'](live, {
            'inbounds': [{'listen': '127.0.0.1', 'port': port,
                          'protocol': 'socks', 'settings': {'auth': 'noauth'}}] + vmess,
            'outbounds': [{'tag': 'direct', 'protocol': 'freedom'}],
        })
        original_bytes = live.read_bytes()
        base = work / 'plans'
        base.mkdir()
        setup = Namespace(config=live, service=unit_name, rule_index=0, domains=domains, add_sniffing=not v2)
        try:
            unit.write_text(f'[Service]\nType=simple\nWorkingDirectory=/run\n'
                            f'ExecStart="{binary}" run {flag} "{live}"\n')
            systemctl('daemon-reload')
            helpers['restart_xray'](unit_name)
            with patch.dict(helpers['apply'].__globals__, BASE=base,
                            probe=lambda: (True, {'warp': 'on'}, '')):
                failed_plan = helpers['prepare'](setup)
                candidate_path = failed_plan / 'candidate.json'
                candidate = helpers['load'](candidate_path)
                candidate['inbounds'][0]['port'] = collision.getsockname()[1]
                helpers['save'](candidate_path, candidate)
                manifest_path = failed_plan / 'manifest.json'
                manifest = helpers['load'](manifest_path)
                manifest['candidate_sha256'] = helpers['digest'](candidate_path)
                helpers['save'](manifest_path, manifest)
                # A conflict passes Xray's syntax check and fails during start.
                helpers['validate'](binary, candidate_path)
                try:
                    helpers['apply'](Namespace(plan=failed_plan))
                except ValueError as exc:
                    if '已恢复操作前的配置' not in str(exc):
                        raise
                else:
                    raise AssertionError('A conflicting listen port should have failed to start Xray')
                assert live.read_bytes() == original_bytes
                assert not (failed_plan / 'applied').exists()
                systemctl('is-active', '--quiet', unit_name)

                good_plan = helpers['prepare'](setup)
                helpers['apply'](Namespace(plan=good_plan))
                assert live.read_bytes() == (good_plan / 'candidate.json').read_bytes()
                verify_route(port)
                systemctl('stop', unit_name)
                assert helpers['service_properties'](unit_name, 'MainPID')['MainPID'] == '0'
                helpers['restore'](Namespace(plan=good_plan))
                assert live.read_bytes() == original_bytes
                systemctl('is-active', '--quiet', unit_name)
        except Exception:
            subprocess.run(['journalctl', '-u', unit_name, '-n', '30', '--no-pager'], timeout=10)
            raise
        finally:
            systemctl('stop', unit_name, check=False)
            unit.unlink(missing_ok=True)
            systemctl('daemon-reload')


if __name__ == '__main__':
    main()
