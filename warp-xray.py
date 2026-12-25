#!/usr/bin/env python3
"""WARP official client + Xray / V2Ray routing. Debian 11+. Standard library only."""
import argparse
from contextlib import contextmanager
import copy
import datetime
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata

BASE = Path('/var/lib/warp-xray')
ARCHIVES = Path('/var/backups/warp-xray')
INSTALL_ROOT = Path('/usr/local/lib/warp-xray')
WRAPPER = Path('/usr/local/bin/warp-xray')
HEALTH_UNITS = [Path('/etc/systemd/system/warp-xray-health.timer'),
                Path('/etc/systemd/system/warp-xray-health.service')]
LEGACY_HEALTH_EXEC = 'ExecStart=/usr/bin/python3 /usr/local/lib/warp-xray/warp-xray.py watchdog'
HEALTH_EXEC = 'ExecStart=/usr/local/bin/warp-xray watchdog'
HEALTH_FALLBACK_URL = 'https://one.one.one.one/cdn-cgi/trace'
WARP_REPO = Path('/etc/apt/sources.list.d/cloudflare-client.list')
WARP_KEY = Path('/usr/share/keyrings/cloudflare-warp-archive-keyring.gpg')
WARP_DIRS = [Path('/var/lib/cloudflare-warp'), Path('/var/log/cloudflare-warp'),
             Path('/etc/cloudflare-warp')]
TAG = 'warp-google-managed'
BLOCK = 'warp-google-udp-managed'
DOMAINS = ['google.com', 'googleapis.com', 'gstatic.com', 'googleusercontent.com',
           'googlevideo.com', 'youtube.com', 'youtu.be', 'ytimg.com',
           'gvt1.com', 'youtube-nocookie.com', 'recaptcha.net',
           'ggpht.com', 'googleadservices.com', 'googlesyndication.com',
           'doubleclick.net', 'antigravity.google', 'google.co.jp', 'google.co.uk', 'google.com.hk']


# Exact lists shipped before plan manifests distinguished custom domains.
HISTORICAL_DOMAINS = (
    ['google.com', 'googleapis.com', 'gstatic.com', 'googleusercontent.com',
     'googlevideo.com', 'youtube.com', 'youtu.be', 'ytimg.com', 'ggpht.com',
     'googleadservices.com', 'googlesyndication.com', 'doubleclick.net',
     'google.co.jp', 'google.co.uk', 'google.com.hk'],
    ['google.com', 'googleapis.com', 'gstatic.com', 'googleusercontent.com',
     'googlevideo.com', 'youtube.com', 'youtu.be', 'ytimg.com', 'ggpht.com',
     'googleadservices.com', 'googlesyndication.com', 'doubleclick.net',
     'antigravity.google', 'google.co.jp', 'google.co.uk', 'google.com.hk'],
    ['google.com', 'googleapis.com', 'gstatic.com', 'googleusercontent.com',
     'googlevideo.com', 'youtube.com', 'youtu.be', 'ytimg.com', 'gvt1.com',
     'youtube-nocookie.com', 'recaptcha.net', 'ggpht.com', 'googleadservices.com',
     'googlesyndication.com', 'doubleclick.net', 'antigravity.google',
     'google.co.jp', 'google.co.uk', 'google.com.hk'],
)
RESTART_COOLDOWN = 900
SERVICE_RE = r'[A-Za-z0-9_@.][A-Za-z0-9_.@-]*\.service'


class TerminalUI:
    """Small, dependency-free terminal UI. Never clear previous diagnostics."""
    no_color = False
    palette = {'title': '1;36', 'info': '36', 'ok': '32', 'warn': '33',
               'error': '31', 'muted': '90', 'prompt': '1;36'}
    labels = {'info': '提示', 'ok': '成功', 'warn': '注意', 'error': '失败'}

    def paint(self, text, kind):
        enabled = (not self.no_color and 'NO_COLOR' not in os.environ and
                   os.environ.get('TERM') != 'dumb' and sys.stdout.isatty())
        return f'\033[{self.palette[kind]}m{text}\033[0m' if enabled else str(text)

    def width(self):
        return max(12, min(72, shutil.get_terminal_size(fallback=(80, 24)).columns - 4))

    def wrap(self, text, columns=None):
        # Chinese terminal glyphs occupy two columns. ANSI is added after wrapping.
        columns = self.width() if columns is None else columns
        lines, line, size = [], '', 0
        for char in str(text):
            if char == '\n':
                lines.append(line)
                line, size = '', 0
                continue
            width = 0 if unicodedata.combining(char) else (2 if unicodedata.east_asian_width(char) in 'WF' else 1)
            if size + width > columns and line:
                lines.append(line)
                line, size = '', 0
            line += char
            size += width
        lines.append(line)
        return lines

    def formatted(self, text, kind=None, columns=None):
        return '\n'.join('  ' + (self.paint(line, kind) if kind else line)
                         for line in self.wrap(text, columns))

    def text(self, text='', kind=None):
        print(self.formatted(text, kind), flush=True)

    def section_text(self, title, subtitle=None):
        columns = self.width()
        divider = self.formatted('─' * columns, 'muted', columns)
        lines = ['', divider, self.formatted(title, 'title', columns)]
        if subtitle:
            lines.append(self.formatted(subtitle, 'muted', columns))
        return '\n'.join([*lines, divider, ''])

    def section(self, title, subtitle=None):
        print(self.section_text(title, subtitle), flush=True)

    def message(self, kind, text):
        self.text(f'[{self.labels[kind]}] {text}', kind)

    def detail(self, label, value):
        print(self.paint('  ' + label + '  ', 'muted') +
              str(value).replace('\n', '\n    '), flush=True)

    def command(self, command):
        print('', flush=True)
        print(self.paint('  $ ' + command, 'info'), flush=True)

    def ask(self, label, default=None, hint=None, prefix=''):
        columns = self.width()
        lines = [prefix, self.formatted(label, 'prompt', columns)]
        if hint:
            lines.append(self.formatted(hint, 'muted', columns))
        suffix = f' [默认：{default}]' if default is not None else ''
        lines.append(self.paint('  >' + suffix + ' ', 'prompt'))
        answer = input('\n'.join(lines)).strip()
        return answer if answer else (default if default is not None else '')

    def confirm(self, label, hint=None):
        while True:
            value = self.ask(label + ' [y/N]', hint=hint).lower()
            if value in ('y', 'yes', '是'):
                return True
            if value in ('', 'n', 'no', '否'):
                return False
            self.message('warn', '请输入 y 或 n；直接回车表示否。')


ui = TerminalUI()


def route_rules(cfg):
    if not isinstance(cfg, dict):
        raise ValueError('配置顶层必须是 JSON 对象。')
    route = cfg.get('routing', {})
    if not isinstance(route, dict) or not isinstance(route.get('settings', {}), dict):
        raise ValueError('请检查 routing 和 settings 的 JSON 结构。')
    if route.get('settings', {}).get('rules'):
        raise ValueError('发现旧式 routing.settings.rules。请先核对优先级并迁移到 routing.rules，已停止自动修改。')
    for key, items in [('routing.rules', route.get('rules', [])),
                       ('inbounds', cfg.get('inbounds', [])), ('outbounds', cfg.get('outbounds', []))]:
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            raise ValueError(f'{key} 必须是 JSON 对象数组。')
    return route.get('rules', [])


def catchall_networks(rule):
    if set(rule) - {'type', 'network', 'outboundTag', 'balancerTag', 'ruleTag'}:
        return set()
    value = rule.get('network', '')
    if isinstance(value, list):
        value = ','.join(map(str, value))
    return {v.strip().lower() for v in str(value).split(',')} & {'tcp', 'udp'}


def safe_position(rules, index):
    if not 0 <= index <= len(rules):
        raise ValueError('rule-index 超出范围。')
    for i, rule in enumerate(rules[:index]):
        if catchall_networks(rule):
            raise ValueError(f'第 {i} 条为无条件网络规则，会抢先匹配。请插入到它之前。')


def show_rules(rules):
    lines = ['现有路由   序号 · 目标 · 网络 · 条件']
    for i, rule in enumerate(rules):
        target = rule.get('outboundTag') or rule.get('balancerTag') or '(未标注)'
        fields = ', '.join(k for k in rule if k not in ('type', 'network', 'outboundTag', 'balancerTag'))
        label = '无条件匹配' if catchall_networks(rule) else fields or '请核对'
        lines.append(f'[{i}]  {target}  ·  {rule.get("network", "全部")}  ·  {label}')
    ui.text('\n'.join(lines))


def ask_rule_index(rules):
    if not rules:
        ui.message('info', '没有现有路由，将添加到位置 0。')
        return 0
    show_rules(rules)
    first = next((i for i, r in enumerate(rules) if catchall_networks(r)), None)
    ui.text('保留前面的 API 和拦截规则。Google 分流应放在兜底规则之前。', 'muted')
    while True:
        answer = ui.ask(f'插入位置  0 ～ {len(rules)}', default=str(first) if first is not None else None,
                        hint='输入 N 放在原第 N 条之前。最大值表示末尾。')
        try:
            index = int(answer)
        except ValueError:
            ui.message('warn', '请输入整数。')
            continue
        try:
            safe_position(rules, index)
            return index
        except ValueError as exc:
            ui.message('warn', str(exc))


def run(argv, check=True, capture=False, timeout=90):
    return subprocess.run([str(x) for x in argv], check=check, text=True,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None, timeout=timeout)


def apt(args):
    # Package hooks (including initramfs) can legitimately take many minutes.
    # Never kill apt/dpkg using the short timeout used for service commands.
    title = '更新软件源' if args[0] == 'update' else ('卸载 WARP 软件包' if args[0] == 'purge' else '安装 / 检查软件包')
    ui.section(title, '以下为系统包管理器输出；耗时操作会等待完成。')
    result = run(['apt-get', '-o', 'DPkg::Lock::Timeout=300'] + args, timeout=None)
    print('', flush=True)
    ui.message('ok', title + '完成。')
    return result


def debian_version(data):
    version = data.get('VERSION_ID', '').strip('"')
    if data.get('ID', '').strip('"') != 'debian' or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', version):
        raise ValueError('无法识别 Debian 版本。')
    major = int(version.split('.')[0])
    if major < 11:
        raise ValueError('仅面向 Debian 11 及以上。')
    if major == 11 and data.get('VERSION_CODENAME', 'bullseye').strip('"') != 'bullseye':
        raise ValueError('Debian 11 的系统代号与版本不符，请核对 /etc/os-release。')
    return major


def root():
    global DEBIAN
    if os.geteuid() != 0:
        raise ValueError('请使用 sudo/root 运行。')
    data = dict(line.split('=', 1) for line in Path('/etc/os-release').read_text().splitlines()
                if '=' in line)
    DEBIAN = debian_version(data)
    os.umask(0o077)
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)


@contextmanager
def mutation_lock():
    import fcntl

    with open('/run/warp-xray-admin.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def mutate(operation, *args):
    with mutation_lock():
        return operation(*args)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_config(path):
    if not Path(path).is_file():
        raise ValueError('需要具体的配置/清单文件，不能填写目录：' + str(path))
    return Path(path).read_bytes()


def parse_config(content):
    # Reject JSONC, duplicate keys, and malformed JSON rather than silently discard settings.
    def unique(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('重复 JSON 字段：' + key)
            result[key] = value
        return result
    cfg = json.loads(content.decode('utf-8-sig'), object_pairs_hook=unique)
    if not isinstance(cfg, dict):
        raise ValueError('配置或清单顶层必须是 JSON 对象。')
    return cfg


def load(path):
    return parse_config(read_config(path))


def managed_present(cfg):
    route_rules(cfg)
    return (any(x.get('tag') in (TAG, BLOCK) for x in cfg.get('outbounds', [])) or
            any(x.get('outboundTag') in (TAG, BLOCK)
                for x in cfg.get('routing', {}).get('rules', [])))


def save(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def patch_config(source, domains, index, sniff=False, socks_style='legacy'):
    route_rules(source)
    cfg = copy.deepcopy(source)
    outs = cfg.setdefault('outbounds', [])
    if not outs:
        raise ValueError('配置没有现有默认出站，拒绝让 WARP 意外成为默认出口。')
    if any(x.get('tag') in (TAG, BLOCK) for x in outs):
        raise ValueError('已存在脚本管理的出站；请先恢复原配置，或手动调整现有分流。')
    route = cfg.setdefault('routing', {})
    rules = route.setdefault('rules', [])
    safe_position(rules, index)
    if not domains:
        raise ValueError('域名列表为空。')
    settings = {'servers': [{'address': '127.0.0.1', 'port': 40000}]}
    if socks_style == 'current':
        settings = {'address': '127.0.0.1', 'port': 40000}
    outs.extend([{'tag': TAG, 'protocol': 'socks', 'settings': settings},
                 {'tag': BLOCK, 'protocol': 'blackhole', 'settings': {}}])
    match = ['domain:' + d for d in domains]
    # WARP local proxy UDP support is not assumed. Reject matched UDP, never send it direct.
    rules[index:index] = [
        {'type': 'field', 'network': 'udp', 'domain': match, 'outboundTag': BLOCK},
        {'type': 'field', 'network': 'tcp', 'domain': match, 'outboundTag': TAG}]
    if sniff:
        for inbound in cfg.get('inbounds', []):
            if inbound.get('protocol') not in ('vless', 'vmess', 'trojan', 'shadowsocks', 'socks', 'http'):
                continue
            # Preserve custom sniffing; only add a missing section.
            if 'sniffing' not in inbound:
                inbound['sniffing'] = {'enabled': True, 'destOverride': ['http', 'tls', 'quic'],
                                       'routeOnly': True}
    return cfg


def is_v2ray(binary):
    return Path(binary).name.lower() == 'v2ray'


class V2Ray4(str):
    """Executable path from a verified classic V2Ray -config command line."""


def check_service_config(binary, args, cwd, config):
    v2ray = is_v2ray(binary)
    if not v2ray and 'xray' not in binary.name.lower():
        raise ValueError('服务主进程不是 Xray 或 V2Ray。面板请使用 export，不要直接覆盖生成的配置。')
    configs = []
    classic = v2ray and args[1:2] != ['run']
    if v2ray:
        allowed = ('-config', '--config', '-format', '--format')
        if not classic:
            allowed += ('-c', '--c')
        # Go flag parsing stops at the first positional argument. Check the
        # complete argv before trusting any file option later in the command.
        options = iter(args[1:] if classic else args[2:])
        for arg in options:
            flag, separator, value = arg.partition('=')
            if flag not in allowed:
                raise ValueError('V2Ray 自动配置要求显式单文件参数，不支持目录或额外启动参数。')
            value = value if separator else next(options, '')
            if not value or value.startswith('-'):
                raise ValueError('V2Ray 启动参数不完整。')
            if flag in ('-format', '--format') and value not in ('json', 'auto'):
                raise ValueError('V2Ray 自动配置仅支持传统 JSON（routing），请检查 -format。')
    for i, arg in enumerate(args[1:], 1):
        if 'confdir' in arg.lower():
            raise ValueError('检测到多文件配置目录，仅支持 export。')
        if arg in ('-c', '--c', '-config', '--config'):
            if i + 1 >= len(args):
                raise ValueError('配置参数不完整。')
            configs.append(args[i + 1])
        elif any(arg.startswith(k + '=') for k in ('-c', '--c', '-config', '--config')):
            configs.append(arg.split('=', 1)[1])
    resolved = [(cwd / p).resolve() for p in configs]
    if v2ray and any(p.suffix.lower() != '.json' for p in resolved):
        raise ValueError('V2Ray 需要单文件 JSON。')
    if config is None and len(resolved) == 1 and resolved[0].is_file():
        return str(resolved[0])
    if config is None or resolved != [Path(config).resolve()]:
        raise ValueError('实际进程不是仅加载指定的单个配置文件；请使用 export，或核对 systemctl cat。')
    return V2Ray4(binary) if classic else str(binary)


def service_properties(service, *names):
    command = ['systemctl', 'show', '--all', '--no-pager']
    for name in names:
        command.extend(['-p', name])
    result = run([*command, '--', service], capture=True, timeout=6)
    return dict(row.split('=', 1) for row in result.stdout.splitlines() if '=' in row)


def stopped_service_context(service, config):
    # The effective unit includes systemd drop-ins. Use D-Bus argv rather than
    # splitting the human-readable ExecStart string, which loses argument boundaries.
    props = service_properties(service, 'LoadState', 'NeedDaemonReload', 'WorkingDirectory',
                               'RootDirectory', 'RootImage', 'BindPaths', 'BindReadOnlyPaths',
                               'TemporaryFileSystem', 'MountImages', 'Environment',
                               'EnvironmentFiles', 'PassEnvironment')
    if (props.get('LoadState') != 'loaded' or props.get('NeedDaemonReload') == 'yes' or
            any(props.get(key) for key in ('RootImage', 'BindPaths', 'BindReadOnlyPaths',
                                          'TemporaryFileSystem', 'MountImages',
                                          'EnvironmentFiles', 'PassEnvironment')) or
            props.get('RootDirectory') not in (None, '', '/') or
            any(key + '=' in props.get('Environment', '') for key in
                ('XRAY_LOCATION_CONFDIR', 'V2RAY_LOCATION_CONFDIR', 'v2ray.location.confdir'))):
        raise ValueError('代理服务已停止且当前 systemd 单元无法确认配置路径，请检查服务定义。')
    bus = 'org.freedesktop.systemd1'
    command = ['busctl', '--system', '--json=short', '--timeout=5']
    unit = run([*command, 'call', bus, '/org/freedesktop/systemd1', bus + '.Manager',
                'LoadUnit', 's', service], capture=True, timeout=6)
    path, = json.loads(unit.stdout)['data']
    result = run([*command, 'get-property', bus, path, bus + '.Service', 'ExecStart'],
                 capture=True, timeout=6)
    entries = json.loads(result.stdout)['data']
    if len(entries) != 1:
        raise ValueError('代理服务已停止且服务没有唯一的 ExecStart，无法安全恢复。')
    executable, args, *_ = entries[0]
    binary = Path(executable)
    cwd = Path(props.get('WorkingDirectory') or '/')
    if (not binary.is_absolute() or not cwd.is_absolute() or not args or
            any('$' in arg for arg in args)):
        raise ValueError('代理服务已停止且 ExecStart 依赖动态参数，无法安全恢复。')
    return check_service_config(binary.resolve(strict=True), args, cwd, config)


def service_context(service, config, *, allow_stopped=False):
    if not re.fullmatch(SERVICE_RE, service):
        raise ValueError('service 必须是 systemd 服务名称，例如 xray.service。')
    state = service_properties(service, 'MainPID', 'ActiveState')
    pid = int(state.get('MainPID', '0'))
    if not pid:
        if allow_stopped and state.get('ActiveState') in ('inactive', 'failed'):
            return stopped_service_context(service, config)
        raise ValueError('代理服务没有可验证的运行进程，请检查 systemd 服务状态。')
    return process_config(pid, config)


def process_config(pid, config=None):
    args = Path(f'/proc/{pid}/cmdline').read_bytes().decode().strip('\0').split('\0')
    binary = Path(f'/proc/{pid}/exe').resolve()
    cwd = Path(f'/proc/{pid}/cwd').resolve()
    env = Path(f'/proc/{pid}/environ').read_bytes().split(b'\0')
    if any(e.startswith((b'XRAY_LOCATION_CONFDIR=', b'V2RAY_LOCATION_CONFDIR=', b'v2ray.location.confdir=')) and e.split(b'=', 1)[1] for e in env):
        raise ValueError('检测到配置目录环境变量，仅支持 export。')
    return check_service_config(binary, args, cwd, config)


def validate(binary, path):
    # Keep output on terminal; never publish full configs or private keys in reports.
    ui.message('info', '正在校验代理配置…')
    if isinstance(binary, V2Ray4):
        command = ['-test', '-config']
    else:
        command = ['test', '-c'] if is_v2ray(binary) else ['run', '-test', '-config']
    run([binary, *command, path], capture=True)
    ui.message('ok', '代理配置校验通过。')


def probe(family=None, *, timeout=18, url=None):
    # Pin only the SOCKS destination. Keep the original hostname for TLS/SNI
    # and leave the IPv4 loopback proxy connection unrestricted.
    destination = {'ipv4': '1.1.1.1', 'ipv6': '[2606:4700:4700::1111]'}.get(family)
    target = url or ('https://one.one.one.one/cdn-cgi/trace' if destination
                     else 'https://www.cloudflare.com/cdn-cgi/trace')
    curl_timeout = min(12, timeout * 0.9)
    # SOCKS5h may encode an IPv6 literal as a domain. Local resolution of the
    # pinned numeric address sends an IPv6 SOCKS target without a DNS lookup.
    proxy = 'socks5' if destination and not url else 'socks5h'
    cmd = ['curl', '-q', '--silent', '--show-error', '--fail', '--noproxy', '',
           '--connect-timeout', str(min(5, curl_timeout)), '--max-time', str(curl_timeout),
           '--proxy', f'{proxy}://127.0.0.1:40000']
    if destination and not url:
        cmd.extend(['--connect-to', f'one.one.one.one:443:{destination}:443'])
    cmd.append(target)
    try:
        result = run(cmd, check=False, capture=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, {}, str(exc)
    fields = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    if result.returncode:
        return False, fields, result.stderr.strip() or f'curl 退出码 {result.returncode}'
    if fields.get('warp') not in ('on', 'plus'):
        return False, fields, '探测响应未确认 WARP 出口。'
    if family:
        try:
            matches = ipaddress.ip_address(fields.get('ip', '')).version == int(family[-1])
        except ValueError:
            matches = False
        if not matches:
            return False, fields, '探测响应中的 IP 与所选地址族不符。'
    return True, fields, ''


# Compatibility backend. Never install Bookworm packages on the Bullseye host.
DEBIAN = None
BOX = Path('/var/lib/warp-xray-bullseye')
BOX_NAME = 'warp-xray-bullseye'
BOX_LABEL = 'io.warp-xray.owner'
BRIDGE = Path('/etc/systemd/system/warp-xray-bullseye.socket')
DOCKERFILE = r"""FROM debian:12-slim
RUN set -eu; export DEBIAN_FRONTEND=noninteractive; \
    apt-get update; apt-get install -y --no-install-recommends ca-certificates curl gpg dbus systemd; \
    curl -q -fsS --retry 3 https://pkg.cloudflareclient.com/pubkey.gpg -o /tmp/cf.asc; \
    gpg --batch --dearmor -o /usr/share/keyrings/warp.gpg /tmp/cf.asc; \
    echo 'deb [signed-by=/usr/share/keyrings/warp.gpg] https://pkg.cloudflareclient.com/ bookworm main' > /etc/apt/sources.list.d/warp.list; \
    apt-get update -o APT::Update::Error-Mode=any; \
    apt-get install -y --no-install-recommends cloudflare-warp; \
    command -v warp-svc; command -v warp-cli; command -v systemd-socket-activate; \
    test -x /lib/systemd/systemd-socket-proxyd; \
    rm -rf /var/lib/apt/lists/* /tmp/cf.asc
COPY start.sh /start.sh
CMD ["/bin/bash","/start.sh"]
"""
BOX_START = r"""set -eu
mkdir -p /run/dbus
rm -f /run/dbus/pid /run/dbus/system_bus_socket /bridge/warp.sock
dbus-daemon --system --fork
systemd-socket-activate -l /bridge/warp.sock /lib/systemd/systemd-socket-proxyd 127.0.0.1:40000 &
warp-svc &
wait -n
exit 1
"""


def boxed():
    return (BOX / 'owner.json').is_file()


def external():
    return (DEBIAN == 11 or (BASE / 'external-warp').exists()) and not boxed()


def docker(*args, **options):
    if os.environ.get('DOCKER_CONTEXT') or os.environ.get('DOCKER_TLS_VERIFY'):
        raise ValueError('容器模式仅支持本机 Docker。请检查 DOCKER_CONTEXT 和 DOCKER_TLS_VERIFY。')
    return run(['docker', '--host=unix:///var/run/docker.sock', *args], **options)


def bridge_units():
    return {
        BRIDGE: '[Unit]\nDescription=WARP local SOCKS bridge\n[Socket]\n'
                'ListenStream=127.0.0.1:40000\n[Install]\nWantedBy=sockets.target\n',
        BRIDGE.with_suffix('.service'):
            '[Unit]\nDescription=WARP isolated client bridge\n[Service]\n'
            f'ExecStart=/lib/systemd/systemd-socket-proxyd {BOX}/bridge/warp.sock\n'
            'NoNewPrivileges=yes\nPrivateTmp=yes\n',
    }


def check_bridge(*, new=False):
    if BOX.is_symlink() or BOX.absolute() != BOX.resolve() or (BOX / 'bridge').is_symlink():
        raise ValueError('容器目录路径异常，停止操作。')
    if new and BOX.exists():
        raise ValueError('发现未识别的容器目录，请先核对 ' + str(BOX))
    for path, content in bridge_units().items():
        if path.is_symlink() or (path.exists() and (new or path.read_text() != content)):
            raise ValueError('存在同名或已修改的转发单元，停止操作。' + str(path))


def box_id(*, optional=False):
    check_bridge()
    owner = load(BOX / 'owner.json')
    token = owner.get('label', '')
    if not re.fullmatch('[0-9a-f]{32}', token):
        raise ValueError('容器归属记录异常。')
    result = docker('container', 'ls', '-aq', '--no-trunc', '--filter', 'name=^/' + BOX_NAME + '$',
                    capture=True, timeout=5)
    cid = result.stdout.strip()
    if not cid and optional:
        return None
    if not re.fullmatch('[0-9a-f]{64}', cid) or owner.get('id', cid) != cid:
        raise ValueError('找不到原有 WARP 容器或容器 ID 已变化。')
    meta, = json.loads(docker('container', 'inspect', cid, capture=True, timeout=5).stdout)
    if ((meta['Config']['Labels'] or {}).get(BOX_LABEL) != token or meta['Image'] != owner['image']
            or meta['HostConfig']['NetworkMode'] != 'bridge' or meta['HostConfig']['PortBindings']):
        raise ValueError('容器标记、镜像或网络设置不符，拒绝接管。')
    return cid


def build_image():
    with tempfile.TemporaryDirectory(prefix='.build-', dir=BASE) as tmp:
        dest = Path(tmp)
        (dest / 'Dockerfile').write_text(DOCKERFILE)
        (dest / 'start.sh').write_text(BOX_START)
        docker('build', '--pull', '--iidfile', str(dest / 'iid'), tmp, timeout=None)
        image = (dest / 'iid').read_text().strip()
        if not re.fullmatch('sha256:[a-f0-9]{64}', image):
            raise ValueError('Docker 未返回有效的镜像编号。')
        return image


def start_box(plan=None):
    import socket
    import secrets
    if not boxed():
        check_bridge(new=True)
        if not Path('/dev/net/tun').is_char_device() or not os.access('/lib/systemd/systemd-socket-proxyd', os.X_OK):
            raise ValueError('兼容模式需要 /dev/net/tun 和 systemd-socket-proxyd。请检查 VPS 的 TUN 支持。')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 40000))
        if not shutil.which('docker'):
            if not ui.confirm('安装并启用 Debian 的 docker.io？',
                              hint='Docker 会启动后台服务并管理网桥和防火墙。拒绝则退出，不修改代理配置。'):
                raise ValueError('已取消。可自行准备本机 Docker 或已有 WARP SOCKS5 后重试。')
            apt(['update'])
            apt(['install', '-y', '--no-install-recommends', 'docker.io'])
            run(['systemctl', 'enable', '--now', 'docker.service'])
        docker('info', '--format', '{{.ServerVersion}}', timeout=12)
        if docker('container', 'ls', '-aq', '--filter', 'name=^/' + BOX_NAME + '$', capture=True).stdout.strip():
            raise ValueError('已有同名容器，拒绝覆盖。')
        ui.message('info', '正在从 Debian 12 官方基础镜像和 Cloudflare 官方源构建 WARP…')
        image = build_image()
        BOX.mkdir(mode=0o700)
        (BOX / 'bridge').mkdir(mode=0o700)
        owner = {'label': secrets.token_hex(16), 'image': image, 'plan': plan.name if plan else None}
        save(BOX / 'owner.json', owner)
        docker('create', '--name', BOX_NAME, '--label', BOX_LABEL + '=' + owner['label'],
               '--network=bridge', '--init', '--restart=unless-stopped', '--device=/dev/net/tun',
               '--cap-add=NET_ADMIN', '--sysctl=net.ipv6.conf.all.disable_ipv6=0',
               '--log-opt=max-size=5m', '--log-opt=max-file=2',
               '--mount', f'type=bind,src={BOX}/bridge,dst=/bridge', image, capture=True)
        owner['id'] = box_id()
        write_health_file(BOX / 'owner.json', json.dumps(owner))
    cid = box_id()
    docker('start', cid, capture=True, timeout=30)
    for path, content in bridge_units().items():
        if not path.exists():
            write_health_file(path, content)
    run(['systemctl', 'daemon-reload'])
    run(['systemctl', 'enable', '--now', BRIDGE.name])
    if run(['systemctl', 'is-enabled', '--quiet', 'docker.service'], check=False).returncode:
        ui.message('warn', 'Docker 未设置为开机启动，请核对重启后的容器可用性。')


def remove_box():
    cid = box_id(optional=True)
    for path in bridge_units():
        if path.is_file():
            command = ['disable', '--now'] if path == BRIDGE else ['stop']
            run(['systemctl', *command, path.name])
            path.unlink()
    run(['systemctl', 'daemon-reload'])
    if cid:
        docker('stop', '--time=10', cid, timeout=25)
        docker('rm', '-v', cid)
    sock = BOX / 'bridge' / 'warp.sock'
    if sock.is_socket():
        sock.unlink()
    if (BOX / 'bridge').is_dir():
        (BOX / 'bridge').rmdir()
    (BOX / 'owner.json').unlink()
    BOX.rmdir()


def warp_command():
    if boxed():
        return ['docker', '--host=unix:///var/run/docker.sock', 'exec', box_id(), 'warp-cli', '--accept-tos']
    return ['warp-cli', '--accept-tos']


def install_compat(plan=None):
    if not boxed() and probe(timeout=6)[0]:
        (BASE / 'external-warp').touch()
        ui.message('ok', '复用已验证的 WARP 代理。保留其服务、注册与软件包。')
        return
    if external() and ((BASE / 'external-warp').exists() or shutil.which('warp-cli')):
        raise ValueError('现有 WARP 出口不可用，请先恢复本机 127.0.0.1:40000，不会改动已有安装。')
    if not boxed() and not ui.confirm('在本机 Docker 中构建并启动官方 WARP 客户端？',
            hint='实验性兼容模式。容器使用 Debian 12、TUN 和 NET_ADMIN，仅向本机提供代理。选择 y 表示接受 Cloudflare 条款。'):
        raise ValueError('已取消兼容模式，代理配置未修改。')
    start_box(plan)
    if not probe(timeout=4)[0]:
        for attempt in range(15):
            if run(warp_command() + ['status'], check=False, capture=True, timeout=5).returncode == 0:
                break
            time.sleep(1)
        configure_proxy()


def warp(args, *, timeout=90):
    # Avoid several bare "Success" lines; failures are printed with diagnostics.
    run(warp_command() + args, capture=True, timeout=timeout)


def package_installed(name):
    result = run(['dpkg-query', '-W', '-f=${db:Status-Status}', name],
                 check=False, capture=True, timeout=5)
    return result.returncode == 0 and result.stdout.strip() == 'installed'


def ensure_warp_registration():
    command = warp_command() + ['registration', 'show']
    for attempt in range(3):
        try:
            result = run(command, check=False, capture=True, timeout=5)
        except subprocess.TimeoutExpired:
            if attempt == 2:
                raise
        else:
            detail = (result.stderr + '\n' + result.stdout).strip()
            if re.search(r'(?im)^(?:error:\s*)?(?:missing registration|registration missing|no registration|not registered)[.!]?$', detail):
                warp(['registration', 'new'], timeout=30)
                return
            if result.returncode == 0:
                return
            if attempt == 2:
                # Registration output can contain account identifiers. Keep it
                # out of setup errors and leave vendor diagnostics to the journal.
                raise ValueError('无法确认 WARP 注册状态，请先检查 warp-cli registration show。')
        time.sleep(1)


def install_warp(_):
    if external() or boxed():
        return install_compat()
    installed = package_installed('cloudflare-warp')
    cli_present = shutil.which('warp-cli')
    if installed and not cli_present:
        raise ValueError('软件包已安装，但找不到 warp-cli。请检查 PATH 或修复 cloudflare-warp 软件包。')
    if installed and probe(timeout=4)[0]:
        run(['systemctl', 'enable', '--now', 'warp-svc.service'], timeout=20)
        ui.message('ok', '已复用正在工作的 WARP SOCKS5 代理。')
        return

    deps = ['curl', 'ca-certificates', 'python3']
    if not installed and not cli_present:
        deps.append('gnupg')
    missing = [name for name in deps if not package_installed(name)]
    if missing:
        apt(['update'])
        apt(['install', '-y', *missing])
    if not installed and not cli_present:
        data = dict(line.split('=', 1) for line in Path('/etc/os-release').read_text().splitlines() if '=' in line)
        codename = data.get('VERSION_CODENAME', '').strip('"')
        if not re.fullmatch('[a-z]+', codename):
            raise ValueError('无法识别发行版代号。')
        # Do not substitute bookworm/trixie repositories on future Debian releases.
        run(['curl', '-fsS', '--max-time', '20', '-o', '/dev/null',
             f'https://pkg.cloudflareclient.com/dists/{codename}/Release'])
        key = BASE / 'cloudflare-key.asc'
        run(['curl', '-fsS', '--max-time', '30', '-o', key, 'https://pkg.cloudflareclient.com/pubkey.gpg'])
        keyring = WARP_KEY
        run(['gpg', '--batch', '--yes', '--dearmor', '--output', keyring, key])
        keyring.chmod(0o644)
        repo = WARP_REPO
        if repo.exists():
            shutil.copy2(repo, BASE / ('repo-before-' + str(time.time_ns())))
        repo.write_text(f'deb [signed-by={keyring}] https://pkg.cloudflareclient.com/ {codename} main\n')
        repo.chmod(0o644)
        apt(['update'])
    # A previous interrupted installation may have created warp-cli without
    # completing package configuration. Ask APT to finish; do not upgrade it.
    if not installed:
        apt(['install', '--no-upgrade', '-y', 'cloudflare-warp'])
    run(['systemctl', 'enable', '--now', 'warp-svc.service'], timeout=30)
    configure_proxy()


def configure_proxy():
    ui.section('配置 WARP 本地代理', '保留现有注册，代理地址 127.0.0.1:40000。')
    ensure_warp_registration()
    warp(['mode', 'proxy'], timeout=10)
    warp(['proxy', 'port', '40000'], timeout=10)
    warp(['connect'], timeout=10)
    ui.message('info', '正在连接并测试真实 SOCKS5 请求…')
    deadline = time.monotonic() + 30
    while (remaining := deadline - time.monotonic()) > 0.1:
        if probe(timeout=min(6, remaining))[0]:
            ui.message('ok', 'WARP SOCKS5 实际请求成功。')
            return
        time.sleep(max(0, min(2, deadline - time.monotonic())))
    log = 'docker logs --tail 40 ' + BOX_NAME if boxed() else 'journalctl -u warp-svc'
    raise ValueError('WARP 未通过连通性检查，未修改代理配置。请查看 ' + log)


def domains_for(args):
    domains = DOMAINS if not args.domains else [x.strip().lower() for x in Path(args.domains).read_text().splitlines()
                                              if x.strip() and not x.lstrip().startswith('#')]
    for d in domains:
        if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', d) or '..' in d:
            raise ValueError('非法域名：' + d)
    return list(dict.fromkeys(domains))


def export(args):
    out = Path(args.output).resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any((out / p).exists() for p in ('outbounds.json', 'routing-rules.json')):
        raise ValueError('导出文件已存在，请选择新的目录。')
    cfg = patch_config({'outbounds': [{'protocol': 'freedom'}]}, domains_for(args), 0,
                       socks_style=args.socks_style)
    save(out / 'outbounds.json', cfg['outbounds'][1:])
    save(out / 'routing-rules.json', cfg['routing']['rules'])
    ui.message('ok', '配置片段已导出。')
    ui.detail('保存位置', out)
    ui.message('info', '请合并到面板或完整配置中，再由 Xray 校验；片段不是完整 config。')


@contextmanager
def staging_plan():
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    with tempfile.TemporaryDirectory(prefix='.prepare-', dir=BASE) as tmp:
        stage = Path(tmp)
        plan = BASE / f'plan-{stamp}-{stage.name[-8:]}'
        yield stage, plan
        stage.rename(plan)


def prepare(args):
    path = Path(args.config).resolve(strict=True)
    original = read_config(path)
    cfg = parse_config(original)
    if getattr(args, 'expected_config', cfg) != cfg:
        raise ValueError('Xray / V2Ray 配置在选择规则期间已变更，请重新运行 setup。')
    if managed_present(cfg):
        raise ValueError('检测到已有/残留的 WARP 分流，跳过重复配置；请用 status 检查，或 uninstall 恢复原配置。')
    count = len(cfg.get('routing', {}).get('rules', []))
    if args.rule_index is None and count:
        show_rules(cfg['routing']['rules'])
        raise ValueError('请用 --rule-index N 指定插入位置；API、安全拦截规则应保留在前，兜底规则应在后。')
    binary = service_context(args.service, path)
    if is_v2ray(binary) and ('router' in cfg or args.add_sniffing):
        raise ValueError('V2Ray 自动配置仅支持传统 JSON，且应保留现有嗅探设置。')
    index = args.rule_index if args.rule_index is not None else 0
    domains = domains_for(args)
    with staging_plan() as (stage, plan):
        (stage / 'original.json').write_bytes(original)
        candidate = stage / 'candidate.json'
        save(candidate, patch_config(cfg, domains, index, args.add_sniffing))
        try:
            validate(binary, candidate)
        except subprocess.CalledProcessError:
            if is_v2ray(binary):
                raise
            ui.message('info', '尝试新版 SOCKS 字段…')
            save(candidate, patch_config(cfg, domains, index, args.add_sniffing, 'current'))
            validate(binary, candidate)
        save(stage / 'manifest.json', {
            'config': str(path), 'service': args.service, 'binary': binary,
            'original_sha256': hashlib.sha256(original).hexdigest(),
            'candidate_sha256': digest(candidate), 'domains': domains, 'rule_index': index,
            'domain_source': 'custom' if args.domains else 'builtin'})
    ui.message('ok', '候选配置已生成并校验，尚未修改运行配置。')
    ui.detail('备份与候选配置目录', plan)
    ui.command('warp-xray apply --plan ' + str(plan))
    return plan


def verified_bytes(path, expected_hash, message):
    contents = read_config(path)
    if hashlib.sha256(contents).hexdigest() != expected_hash:
        raise ValueError(message)
    return contents


def validate_config_bytes(binary, plan, contents):
    # Validate the exact bytes we intend to install, even if plan files change.
    with tempfile.TemporaryDirectory(prefix='.validate-', dir=plan) as directory:
        snapshot = Path(directory) / 'config.json'
        snapshot.write_bytes(contents)
        validate(binary, snapshot)


def replace_bytes(path, contents, expected_hash):
    path = Path(path)
    stat = path.stat()
    fd, tmp = tempfile.mkstemp(prefix='.warp-xray-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.chown(tmp, stat.st_uid, stat.st_gid)
        os.chmod(tmp, stat.st_mode & 0o777)
        if path.is_symlink() or digest(path) != expected_hash:
            raise ValueError('当前 config 在写入前已变更，停止以保留其他修改。')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def restart_xray(service):
    ui.message('info', '正在重启代理服务，现有连接会短暂中断…')
    run(['systemctl', 'restart', service])
    deadline = time.monotonic() + 8
    previous_pid = stable_since = None
    while time.monotonic() < deadline:
        state = service_properties(service, 'ActiveState', 'SubState', 'MainPID')
        if state.get('ActiveState') in ('failed', 'inactive'):
            break
        pid = state.get('MainPID')
        if state.get('SubState') == 'running' and pid and pid != '0':
            if pid != previous_pid:
                previous_pid, stable_since = pid, time.monotonic()
            elif time.monotonic() - stable_since >= 2:
                return pid
        else:
            previous_pid = stable_since = None
        time.sleep(0.5)
    raise ValueError(f'{service} 未达到稳定运行状态，请查看 systemd 日志。')


def verify_restart(service, path, content):
    pid = restart_xray(service)
    service_context(service, path)
    if isinstance(pid, str) and service_properties(service, 'MainPID').get('MainPID') != pid:
        raise ValueError('服务在启动校验期间再次重启。')
    verified_bytes(path, hashlib.sha256(content).hexdigest(), '服务启动后配置发生变化。')


def switch_config(m, before, after, reason):
    path, service = m['config'], m['service']
    replace_bytes(path, after, hashlib.sha256(before).hexdigest())
    try:
        verify_restart(service, path, after)
    except (Exception, KeyboardInterrupt) as failure:
        try:
            replace_bytes(path, before, hashlib.sha256(after).hexdigest())
        except (ValueError, OSError) as rollback:
            raise ValueError(f'{reason}（{failure}）。无法写回操作前的配置：{rollback}') from rollback
        try:
            verify_restart(service, path, before)
        except (Exception, KeyboardInterrupt) as restart:
            raise ValueError(f'{reason}（{failure}）。配置文件已回滚，但代理服务未能启动：{restart}') from restart
        if isinstance(failure, KeyboardInterrupt):
            ui.message('warn', '已恢复操作前的配置，代理服务已重新启动。')
            raise
        raise ValueError(f'{reason}（{failure}）。已恢复操作前的配置，代理服务已重新启动。') from failure


def apply(args):
    plan = Path(args.plan).resolve(strict=True)
    m = load(plan / 'manifest.json')
    if 'previous_sha256' in m:
        raise ValueError('规则更新计划不能使用 apply。请使用 update-rules。')
    if (plan / 'applied').exists():
        raise ValueError('计划已经应用，不重复执行。')
    verified_bytes(m['config'], m['original_sha256'],
                   '运行配置已经变化，请重新 prepare，避免覆盖其他修改。')
    original = verified_bytes(plan / 'original.json', m['original_sha256'], '原始备份校验失败。')
    candidate = verified_bytes(plan / 'candidate.json', m['candidate_sha256'],
                               '候选配置被改动，请重新 prepare 和校验。')
    binary = service_context(m['service'], m['config'])
    validate_config_bytes(binary, plan, candidate)
    if not probe()[0]:
        raise ValueError('WARP 实际请求失败，拒绝应用。请检查 warp-xray status 或运行 warp-xray install-warp。')
    if external():
        (BASE / 'external-warp').touch()
    switch_config(m, original, candidate, '新配置启动失败')
    (plan / 'applied').write_text('applied\n')
    ui.message('ok', '新配置已应用，代理服务已启动。')
    ui.message('info', '请从客户端测试 Google 和其他网站；旧透明代理可用 cleanup-legacy 清理。')
    ui.command('warp-xray restore --plan ' + str(plan))


def restore(args):
    plan = Path(args.plan).resolve(strict=True)
    m = load(plan / 'manifest.json')
    # Roll back to the verified live bytes. The candidate file in the plan
    # may have been damaged even when the active copy is still intact.
    active = verified_bytes(m['config'], m['candidate_sha256'],
                            '运行配置与该计划不一致，请人工合并备份以保留后续修改。')
    original = verified_bytes(plan / 'original.json', m['original_sha256'], '原始备份校验失败。')
    binary = service_context(m['service'], m['config'], allow_stopped=True)
    validate_config_bytes(binary, plan, original)
    switch_config(m, active, original, '原配置未能启动')
    ui.message('ok', '代理原配置已恢复。WARP 保留，旧透明代理不会重新启用。')


def cleanup(args, restoring=False):
    # Only accept the known legacy script, never execute an unknown file as root.
    old = Path('/usr/local/bin/warp-google')
    if not old.exists():
        raise ValueError('未发现旧脚本标记，不自动清理。')
    text = old.read_text()
    if not all(s in text for s in ('WARP_GOOGLE', 'redsocks -c /etc/redsocks.conf', '--to-ports 12345')):
        raise ValueError('旧脚本与已知版本不符，请人工检查。')
    plan = Path(args.plan).resolve(strict=True)
    m = load(plan / 'manifest.json')
    expected = m['original_sha256'] if restoring else m['candidate_sha256']
    if (not restoring and not (plan / 'applied').exists()) or digest(m['config']) != expected:
        raise ValueError('请先应用并验证代理分流计划，再清理旧配置。')
    if not restoring and not probe()[0]:
        raise ValueError('WARP 不可用，暂不清理。')
    backup = plan / ('legacy-' + str(time.time_ns()))
    backup.mkdir(mode=0o700)
    files = ['/usr/local/bin/warp-google', '/usr/local/bin/warp', '/etc/redsocks.conf',
             '/etc/systemd/system/warp-google.service', '/etc/gai.conf']
    for name in files:
        if Path(name).exists():
            target = backup / name.lstrip('/')
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(name, target)
    if shutil.which('iptables-save'):
        result = run(['iptables-save'], capture=True)
        (backup / 'iptables-before.txt').write_text(result.stdout)
    unit = Path('/etc/systemd/system/warp-google.service')
    if unit.exists():
        content = unit.read_text()
        if 'ExecStop=/usr/local/bin/warp-google stop' not in content:
            raise ValueError('旧服务内容不同，请人工清理；备份已保存。')
        # systemctl stop would execute the legacy script's global pkill redsocks.
        # Remove its commands in memory via runtime drop-in before stopping.
        dropdir = Path('/run/systemd/system/warp-google.service.d')
        dropdir.mkdir(parents=True, exist_ok=True)
        drop = dropdir / '99-warp-xray-cleanup.conf'
        drop.write_text('[Service]\nExecStop=\n')
        run(['systemctl', 'daemon-reload'])
        run(['systemctl', 'disable', '--now', 'warp-google.service'])
        unit.unlink()
        drop.unlink()
        run(['systemctl', 'daemon-reload'])
    if shutil.which('iptables'):
        # Delete only exact OUTPUT jumps and the dedicated legacy chain.
        while run(['iptables', '-w', '5', '-t', 'nat', '-C', 'OUTPUT', '-j', 'WARP_GOOGLE'],
                  check=False, capture=True).returncode == 0:
            run(['iptables', '-w', '5', '-t', 'nat', '-D', 'OUTPUT', '-j', 'WARP_GOOGLE'])
        exists = run(['iptables', '-w', '5', '-t', 'nat', '-S', 'WARP_GOOGLE'], check=False, capture=True)
        if exists.returncode == 0:
            run(['iptables', '-w', '5', '-t', 'nat', '-F', 'WARP_GOOGLE'])
            run(['iptables', '-w', '5', '-t', 'nat', '-X', 'WARP_GOOGLE'])
    if shutil.which('ip'):
        run(['ip', '-6', 'route', 'del', 'blackhole', '2607:f8b0::/32'], check=False, capture=True)
    gai = Path('/etc/gai.conf')
    if gai.exists():
        # Exact line written by the supplied script. Preserve all other settings.
        lines = gai.read_text().splitlines(keepends=True)
        gai.write_text(''.join(s for s in lines if s.rstrip('\r\n') != 'precedence ::ffff:0:0/96  100'))
    old.unlink()
    manager = Path('/usr/local/bin/warp')
    if manager.exists() and 'WARP 管理工具  （VPS值得买' in manager.read_text():
        manager.unlink()
    # Leave redsocks processes/package/config intact: could be used by another service.
    ui.message('ok', '旧分流规则、开机服务和已识别的管理命令已清理。')
    ui.detail('清理前备份', backup)
    ui.message('info', 'redsocks 可能由其他服务共用，仍然保留。')
    return backup


def checked_uninstall_plan(plan):
    plan = Path(plan).resolve(strict=True)
    m = load(plan / 'manifest.json')
    original = plan / 'original.json'
    candidate = plan / 'candidate.json'
    if digest(original) != m['original_sha256'] or digest(candidate) != m['candidate_sha256']:
        raise ValueError('备份或候选配置哈希不符，拒绝卸载。')
    if managed_present(load(original)):
        raise ValueError('该备份仍含有本工具的分流标记，不是可恢复的原始配置。')
    current = digest(m['config'])
    if current not in (m['original_sha256'], m['candidate_sha256']):
        raise ValueError('当前 config 已有后续修改，拒绝覆盖。请人工合并原始备份后再卸载。')
    return plan, m


def select_uninstall_plan(explicit=None):
    if explicit:
        return checked_uninstall_plan(explicit)
    matches = []
    for directory in sorted(BASE.glob('plan-*'), reverse=True):
        try:
            plan, m = checked_uninstall_plan(directory)
            if (plan / 'applied').exists() or digest(m['config']) == m['candidate_sha256']:
                matches.append((plan, m))
        except (ValueError, OSError, KeyError):
            continue
    # Equivalent duplicate plans have identical restore content. Never choose
    # arbitrarily between different files, services, or original backups.
    choices = {(m['config'], m['service'], m['original_sha256']) for _, m in matches}
    if len(choices) != 1:
        raise ValueError('找不到唯一可恢复的已应用计划；请用 uninstall --plan /var/lib/warp-xray/plan-编号 指定原备份。')
    return matches[0]


def inspect_rules(cfg):
    """Recognize only our exact pair of outbounds and adjacent routes."""
    rules = route_rules(cfg)
    outs = [o for o in cfg.get('outbounds', []) if o.get('tag') in (TAG, BLOCK)]
    indexes = [i for i, r in enumerate(rules) if r.get('outboundTag') in (TAG, BLOCK)]
    if not outs and not indexes:
        return '未配置', [], None
    invalid = ('残缺或冲突', [], None)
    if len(indexes) != 2 or indexes[1] != indexes[0] + 1:
        return invalid
    i = indexes[0]
    match = rules[i].get('domain')
    if not isinstance(match, list) or not match or not all(
            isinstance(d, str) and d.startswith('domain:') for d in match):
        return invalid
    domains = [d[7:] for d in match]
    for style in ('legacy', 'current'):
        sample = patch_config({'outbounds': [{'protocol': 'freedom'}]}, domains, 0, socks_style=style)
        if outs == sample['outbounds'][1:] and rules[i:i+2] == sample['routing']['rules']:
            safe_position(rules, i)
            label = ('与内置清单一致' if domains == DOMAINS else
                     '旧版清单可更新' if domains in HISTORICAL_DOMAINS else '自定义清单')
            return label, domains, i
    return invalid


def verified_rule_plan(explicit):
    plan, m = select_uninstall_plan(explicit)
    before = verified_bytes(m['config'], m['candidate_sha256'], '配置已恢复或已被修改，停止更新。')
    cfg = parse_config(before)
    label, domains, index = inspect_rules(cfg)
    if index is None or domains != m.get('domains') or index != m.get('rule_index'):
        raise ValueError(f'当前规则与备份计划不一致（{label}），停止自动更新。')
    source = m.get('domain_source')
    if source != 'builtin' and not (source is None and domains in HISTORICAL_DOMAINS):
        raise ValueError('保留自定义或来源不明的清单，不自动替换。')
    return plan, m, before, cfg, domains, index


def update_rules(args):
    plan, m, before, cfg, domains, index = verified_rule_plan(args.plan)
    ui.section('更新 Google 分流规则', '仅修改两个托管路由的域名清单。')
    ui.detail('配置', m['config'])
    if set(domains) == set(DOMAINS):
        ui.message('ok', '域名已是当前版本，未写入配置或重启服务。')
        return
    if 'domain_source' not in m:
        ui.message('warn', '旧计划的清单与历史内置版本一致。若曾自定义此清单，请取消。')
    ui.detail('新增', '  '.join(sorted(set(DOMAINS) - set(domains))) or '无')
    ui.detail('删除', '  '.join(sorted(set(domains) - set(DOMAINS))) or '无')
    if not ui.confirm('确认更新并短暂重启代理服务？'):
        return
    with mutation_lock():
        if verified_rule_plan(plan)[:3] != (plan, m, before):
            raise ValueError('确认期间计划发生变化，停止更新。')
        original = verified_bytes(plan / 'original.json', m['original_sha256'], '首次备份校验失败。')
        binary = service_context(m['service'], m['config'])
        if is_v2ray(binary) and 'router' in cfg:
            raise ValueError('仅支持 V2Ray 传统 JSON。')
        for rule in cfg['routing']['rules'][index:index+2]:
            rule['domain'] = ['domain:' + domain for domain in DOMAINS]
        with staging_plan() as (stage, updated):
            (stage / 'original.json').write_bytes(original)
            (stage / 'previous.json').write_bytes(before)
            save(stage / 'candidate.json', cfg)
            after = read_config(stage / 'candidate.json')
            validate_config_bytes(binary, stage, after)
            if not probe()[0]:
                raise ValueError('WARP 出口不可用，未更新分流。')
            save(stage / 'manifest.json', dict(m, binary=binary, domains=DOMAINS,
                 domain_source='builtin', previous_plan=plan.name,
                 previous_sha256=m['candidate_sha256'], candidate_sha256=hashlib.sha256(after).hexdigest()))
        switch_config(m, before, after, '更新失败')
        (updated / 'applied').write_text('applied\n')
    ui.message('ok', '已更新分流。保留首次原配置和更新前的版本。')
    ui.detail('备份目录', updated)


def check_shared_key():
    if WARP_KEY.exists():
        for source in [Path('/etc/apt/sources.list'), *WARP_REPO.parent.iterdir()]:
            if source != WARP_REPO and source.is_file() and source.suffix in ('.list', '.sources'):
                if str(WARP_KEY) in source.read_text():
                    raise ValueError('其他 APT 源仍引用 WARP 密钥，请先人工处理：' + str(source))


def preflight_uninstall(plan, m):
    # No other tracked config may still depend on the WARP package.
    for directory in BASE.glob('plan-*'):
        manifest = directory / 'manifest.json'
        if not manifest.is_file():
            continue
        other = load(manifest)
        path = Path(other['config'])
        if path.resolve() != Path(m['config']).resolve() and path.exists() and managed_present(load(path)):
            raise ValueError('另一个配置仍在使用 WARP 分流，请先 restore：' + str(path))
    compat = boxed() or external()
    if boxed():
        box_id(optional=True)
    for path in [BASE, INSTALL_ROOT] + ([] if compat else WARP_DIRS):
        if path.exists() or path.is_symlink():
            if path.is_symlink() or path.resolve() != path.absolute():
                raise ValueError('安装/数据目录含符号链接，拒绝自动递归删除：' + str(path))
    for path in HEALTH_UNITS:
        if (path.exists() or path.is_symlink()) and not owns_health_unit(path):
            raise ValueError('健康检查单元内容不符，拒绝删除：' + str(path))
    if WRAPPER.exists() and '/warp-xray.py' not in WRAPPER.read_text():
        raise ValueError('warp-xray 命令不属于本工具，拒绝删除。')
    if not compat and WARP_REPO.exists():
        lines = [s.strip() for s in WARP_REPO.read_text().splitlines() if s.strip() and not s.lstrip().startswith('#')]
        if any('https://pkg.cloudflareclient.com/' not in s for s in lines):
            raise ValueError('Cloudflare 源文件含其他内容，拒绝自动删除。')
    if not compat:
        check_shared_key()
    old = Path('/usr/local/bin/warp-google')
    oldunit = Path('/etc/systemd/system/warp-google.service')
    chain = (run(['iptables', '-w', '5', '-t', 'nat', '-S', 'WARP_GOOGLE'],
                 check=False, capture=True).returncode == 0) if shutil.which('iptables') else False
    if old.exists():
        if not all(s in old.read_text() for s in ('WARP_GOOGLE', 'redsocks -c /etc/redsocks.conf', '--to-ports 12345')):
            raise ValueError('存在未知旧透明代理脚本，请先人工清理。')
        if oldunit.exists() and 'ExecStop=/usr/local/bin/warp-google stop' not in oldunit.read_text():
            raise ValueError('存在未知旧透明代理服务，请先人工清理。')
    elif oldunit.exists() or chain:
        raise ValueError('旧透明代理标记不完整，请先人工清理其服务/规则；本次未修改配置。')
    binary = service_context(m['service'], m['config'], allow_stopped=True)
    original = verified_bytes(plan / 'original.json', m['original_sha256'], '原始备份校验失败。')
    validate_config_bytes(binary, plan, original)


def restore_for_uninstall(plan, m):
    current = digest(m['config'])
    if current == m['candidate_sha256']:
        restore(argparse.Namespace(plan=str(plan)))
    elif current == m['original_sha256']:
        # The file may already be restored, but the live process may still have
        # old rules. Restart it before disconnecting WARP.
        verify_restart(m['service'], m['config'], read_config(plan / 'original.json'))
    else:
        raise ValueError('当前 config 已有后续修改，停止卸载以保留这些修改。')
    service_context(m['service'], m['config'])
    if digest(m['config']) != m['original_sha256']:
        raise ValueError('恢复后 config 再次变化，停止卸载 WARP。')


def stop_health():
    for path in HEALTH_UNITS:
        if path.exists():
            if path.suffix == '.timer':
                run(['systemctl', 'disable', '--now', path.name])
            else:
                run(['systemctl', 'stop', path.name])


def remove_uninstall_components():
    stop_health()
    for path in HEALTH_UNITS:
        path.unlink(missing_ok=True)
    run(['systemctl', 'daemon-reload'])
    if boxed():
        remove_box()
        return
    if external():
        return
    if shutil.which('warp-cli'):
        run(['warp-cli', '--accept-tos', 'disconnect'], check=False)
    state = run(['systemctl', 'show', 'warp-svc.service', '-p', 'LoadState', '--value'], capture=True)
    if state.stdout.strip() != 'not-found':
        run(['systemctl', 'disable', '--now', 'warp-svc.service'])
    apt(['purge', '-y', 'cloudflare-warp'])
    for path in (WARP_REPO, WARP_KEY):
        path.unlink(missing_ok=True)
    for path in WARP_DIRS:
        if path.exists():
            if path.is_symlink() or path.resolve() != path.absolute():
                raise ValueError('WARP 数据路径变化，拒绝删除：' + str(path))
            shutil.rmtree(path)
    run(['systemctl', 'daemon-reload'])


def finish_uninstall(archive):
    # Called only after a validated restore and successful package purge.
    WRAPPER.unlink(missing_ok=True)
    for path in (INSTALL_ROOT, BASE):
        if path.exists():
            if path.is_symlink() or path.resolve() != path.absolute():
                raise ValueError('工具目录路径变化，拒绝删除：' + str(path))
            shutil.rmtree(path)
    record = load(archive / 'uninstall.json')
    record['stage'] = 'complete'
    save(archive / 'uninstall.json', record)
    ui.section('卸载完成')
    ui.message('ok', '已恢复原配置并移除本工具管理的组件。')
    ui.detail('保留的原始配置及卸载前备份', archive)
    ui.message('info', '代理内核与共享依赖仍然保留，旧透明代理不会重新启用。')


def uninstall(args):
    ui.section('完整卸载 · 恢复原始配置', '先验证备份与服务，再恢复配置，最后移除组件。')
    plan, m = select_uninstall_plan(args.plan)
    ui.detail('将恢复的配置文件', m['config'])
    ui.detail('原始备份', plan / 'original.json')
    if boxed():
        ui.message('warn', '将移除专属 WARP 容器及其注册数据、本地转发、健康检查和工具。保留 Docker 和镜像缓存。')
    elif external():
        ui.message('info', '保留外部 WARP 代理、注册和软件源，仅移除本工具及健康检查。')
    else:
        ui.message('warn', '将移除 WARP（含本地注册数据）、健康检查、源/密钥和本工具。')
    ui.message('warn', '这台服务器上其他使用 WARP 的程序也会受影响。')
    if ui.ask('输入 UNINSTALL 确认完整卸载', hint='直接回车或输入其他内容取消。') != 'UNINSTALL':
        ui.message('info', '已取消，未修改配置。')
        return
    with mutation_lock():
        confirmed_plan, confirmed_manifest = checked_uninstall_plan(plan)
        if confirmed_manifest != m:
            raise ValueError('卸载计划在确认期间发生变化，请重新检查。')
        preflight_uninstall(confirmed_plan, confirmed_manifest)
        execute_uninstall(confirmed_plan, confirmed_manifest)
        return True


def execute_uninstall(plan, m):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + str(time.time_ns())[-6:]
    archive = ARCHIVES / stamp
    archive.mkdir(mode=0o700, parents=True)
    shutil.copytree(BASE, archive / 'state', symlinks=True)
    shutil.copy2(m['config'], archive / 'config-before-uninstall.json')
    extras = list(bridge_units()) if boxed() else [] if external() else [WARP_REPO, WARP_KEY]
    for path in [*HEALTH_UNITS, *extras]:
        if path.exists():
            shutil.copy2(path, archive / path.name)
    save(archive / 'uninstall.json', {'config': m['config'], 'service': m['service'],
                                    'plan': str(plan), 'stage': 'backed-up'})
    ui.section('01 · 恢复代理原配置')
    restore_for_uninstall(plan, m)
    # An offline WARP must not prevent removing legacy rules during uninstall.
    if not (boxed() or external()) and Path('/usr/local/bin/warp-google').exists():
        extra = cleanup(argparse.Namespace(plan=str(plan)), restoring=True)
        shutil.copytree(extra, archive / 'state' / plan.name / extra.name, symlinks=True)
    save(archive / 'uninstall.json', {'config': m['config'], 'service': m['service'],
                                    'plan': str(plan), 'stage': 'config-restored'})
    ui.section('02 · 移除本工具管理的组件')
    remove_uninstall_components()
    save(archive / 'uninstall.json', {'config': m['config'], 'service': m['service'],
                                    'plan': str(plan), 'stage': 'package-removed'})
    finish_uninstall(archive)


def write_health_file(path, content):
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(content)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def read_health_state(path, *, readonly=False):
    state = {'failures': 0, 'last_restart': 0}
    try:
        previous = load(path) if path.exists() else state
        failures = previous['failures']
        last_restart = previous['last_restart']
        if type(failures) is not int or failures < 0 or type(last_restart) not in (int, float) or not 0 <= last_restart < float('inf'):
            raise ValueError('无效的健康检查状态')
        state = {'failures': min(failures, 3), 'last_restart': last_restart}
        retry = previous.get('retry', 0)
        next_try = previous.get('next_try', 0)
        if type(retry) is not int or not 0 <= retry <= 3 or type(next_try) not in (int, float) or not 0 <= next_try < float('inf'):
            raise ValueError('无效的重连时间')
        if retry:
            state.update(retry=retry, next_try=next_try)
        if previous.get('action') in ('重连', '重启服务'):
            state['action'] = previous['action']
        return state
    except (ValueError, TypeError, KeyError) as exc:
        if readonly:
            raise ValueError('健康检查状态损坏，等待下次检查修复。') from exc
        ui.message('warn', f'健康检查状态损坏，将重新计数：{exc}')
        write_health_file(path, json.dumps(state) + '\n')
        return state


def wait_for_health(seconds):
    deadline = time.monotonic() + seconds
    target = None
    while (remaining := deadline - time.monotonic()) >= 1:
        if probe(timeout=min(6, remaining), url=target)[0]:
            return True
        target = HEALTH_FALLBACK_URL if target is None else None
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    return False


def recover_warp(connect_seconds=6):
    deadline = time.monotonic() + connect_seconds
    error = None
    while (remaining := deadline - time.monotonic()) >= 1:
        try:
            warp(['connect'], timeout=min(4, remaining))
        except (OSError, subprocess.SubprocessError) as exc:
            error = exc
            time.sleep(min(1, max(0, deadline - time.monotonic())))
        else:
            return wait_for_health(10)
    if error:
        report_error(error)
    return False


def recovery_enabled():
    timer = HEALTH_UNITS[0]
    return (timer.is_file() and owns_health_unit(timer) and
            run(['systemctl', 'is-active', '--quiet', timer.name],
                check=False, capture=True, timeout=3).returncode == 0)


def restart_delay(state, now):
    elapsed = now - state['last_restart']
    return RESTART_COOLDOWN - elapsed if state['last_restart'] and 0 <= elapsed < RESTART_COOLDOWN else 0


def check_warp_health(statepath):
    # The watchdog lock serializes state writes. Reserve the admin lock for recovery.
    state = read_health_state(statepath)
    previous = state.copy()

    def persist():
        if state != previous:
            write_health_file(statepath, json.dumps(state) + '\n')

    def healthy():
        state['failures'] = 0
        state.pop('retry', None)
        state.pop('next_try', None)
        if previous['failures']:
            ui.message('ok', 'WARP 代理已恢复。')
        persist()

    ok, _, diagnostic = probe(timeout=8)
    if ok:
        return healthy()
    state['failures'] = min(state['failures'] + 1, 3)
    if state['failures'] < 3:
        ui.message('warn', f'WARP 检测失败（{state["failures"]}/3）  {diagnostic}')
        return persist()
    if 0 < state.get('next_try', 0) - time.time() <= 240:
        return persist()
    fallback_ok, _, fallback_error = probe(timeout=6, url=HEALTH_FALLBACK_URL)
    if fallback_ok:
        ui.message('info', '备用地址确认 WARP 可用。')
        return healthy()
    persist()
    if external():
        ui.message('warn', '外部 WARP 代理不可用。仅监测，不接管其服务。')
        return
    with mutation_lock():
        if not recovery_enabled():
            return
        # Setup or a manual reconnect could have completed during the probes.
        if probe(timeout=4)[0]:
            return healthy()
        ui.message('warn', f'两个检测地址均不可用，尝试重连。{diagnostic} / {fallback_error}')
        state['action'] = '重连'
        if recover_warp():
            return healthy()
        now = time.time()
        retry = min(state.get('retry', 0) + 1, 3)
        state.update(retry=retry, next_try=now + (60, 120, 240)[retry - 1])
        if restart_delay(state, now):
            ui.message('warn', '重连失败，服务重启仍在冷却。将按退避时间重试连接。')
            return persist()
        ui.message('warn', '重连失败，正在重启 WARP。')
        # Even a timed-out systemctl can have dispatched a job.
        state.update(last_restart=now, action='重启服务')
        persist()
        if boxed():
            docker('restart', '--time=5', box_id(), timeout=15)
            run(['systemctl', 'start', BRIDGE.name], timeout=5)
        else:
            run(['systemctl', 'restart', 'warp-svc.service'], timeout=20)
        if recover_warp(connect_seconds=12):
            return healthy()
        ui.message('warn', '重启后代理仍不可用，将继续检测。')


def watchdog(_):
    import fcntl
    try:
        with open('/run/warp-xray-health.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            check_warp_health(BASE / 'health-state.json')
    except BlockingIOError:
        return


def owns_health_unit(path):
    if path.is_symlink():
        return False
    lines = path.read_text().splitlines()
    if path.suffix == '.timer':
        return ('Description=Periodic WARP proxy health check' in lines and
                'OnUnitActiveSec=1min' in lines)
    return LEGACY_HEALTH_EXEC in lines or HEALTH_EXEC in lines


def update_health(_):
    _, unit = HEALTH_UNITS
    if not WRAPPER.is_file() or not unit.is_file():
        return
    if not owns_health_unit(unit):
        ui.message('warn', '健康检查使用自定义单元，请检查其脚本路径。')
        return
    content = unit.read_text()
    if LEGACY_HEALTH_EXEC not in content.splitlines():
        return
    replacement = '\n'.join(HEALTH_EXEC if line == LEGACY_HEALTH_EXEC else line
                             for line in content.split('\n'))
    write_health_file(unit, replacement)
    try:
        run(['systemctl', 'daemon-reload'], timeout=10)
    except (OSError, subprocess.SubprocessError):
        write_health_file(unit, content)
        raise
    ui.message('ok', '健康检查已切换到当前安装版本。')


def enable_health(_):
    timer, service = HEALTH_UNITS
    for path in HEALTH_UNITS:
        if (path.exists() or path.is_symlink()) and not owns_health_unit(path):
            raise ValueError('健康检查单元内容不符：' + str(path))
    if external() and not probe()[0]:
        raise ValueError('启用监测前请先确认现有 WARP 代理可用。')
    command = HEALTH_EXEC
    if not WRAPPER.is_file():
        # Direct use of the standalone Python script is supported.
        target = INSTALL_ROOT / 'warp-xray.py'
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.resolve() != Path(__file__).resolve():
            write_health_file(target, Path(__file__).read_text(encoding='utf-8'))
        target.chmod(0o700)
        command = LEGACY_HEALTH_EXEC
    write_health_file(service,
        '[Unit]\nDescription=Check WARP SOCKS5 data path\nAfter=network-online.target warp-svc.service\n'
        f'[Service]\nType=oneshot\n{command}\n'
        'TimeoutStartSec=90\nUMask=0077\n')
    write_health_file(timer,
        '[Unit]\nDescription=Periodic WARP proxy health check\n[Timer]\nOnBootSec=2min\n'
        'OnUnitActiveSec=1min\nRandomizedDelaySec=10s\n[Install]\nWantedBy=timers.target\n')
    run(['systemctl', 'daemon-reload'])
    run(['systemctl', 'enable', '--now', 'warp-xray-health.timer'])
    ui.message('ok', '健康检查已启用。')
    ui.text('外部代理仅监测，不执行重连或重启。' if external() else
            '约每分钟检查，连续 3 次失败后复核并重连。服务重启至少间隔 15 分钟。', 'muted')


def local_units(timeout=4):
    names = ['warp-svc.service', 'warp-xray-health.timer', 'xray*.service', 'v2ray*.service']
    if boxed():
        names[0] = BRIDGE.name
    # Include nonstandard unit names previously configured through this tool.
    for manifest in BASE.glob('plan-*/manifest.json'):
        try:
            name = load(manifest).get('service')
            if isinstance(name, str) and re.fullmatch(SERVICE_RE, name) and name not in names:
                names.append(name)
        except (OSError, ValueError):
            continue
    try:
        result = run(['systemctl', 'show', '--all', '--no-pager',
                      '--property=Id,LoadState,ActiveState,UnitFileState,MainPID', '--', *names],
                     check=False, capture=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return {}
    units = {}
    for block in re.split(r'\n\s*\n', result.stdout.strip()):
        unit = dict(row.split('=', 1) for row in block.splitlines() if '=' in row)
        if unit.get('Id'):
            units[unit['Id']] = unit
    return units


def running_configs(units):
    configs = {}
    for name, unit in units.items():
        if name == 'warp-svc.service' or not re.fullmatch(SERVICE_RE, name):
            continue
        try:
            pid = int(unit.get('MainPID', 0))
            if pid > 0 and unit.get('ActiveState') == 'active':
                configs[name] = process_config(pid)
        except (OSError, ValueError, RuntimeError):
            continue
    return configs


def unit_text(units, name):
    unit = units.get(name, {})
    if unit.get('LoadState') == 'not-found':
        return '未安装'
    state = unit.get('ActiveState', 'unknown')
    return {'active': '运行中', 'inactive': '已停止', 'failed': '启动失败',
            'activating': '启动中', 'unknown': '未知'}.get(state, state)


def overview(units):
    names = [BRIDGE.name if boxed() else 'warp-svc.service', 'warp-xray-health.timer']
    names += [n for n in units if n not in names and units[n].get('LoadState') == 'loaded']
    lines = []
    for name in names:
        if name == 'warp-svc.service' and external():
            lines.append(ui.formatted('WARP 兼容模式    外部代理仅监测', 'muted'))
            continue
        label = {BRIDGE.name: '本机转发 ', 'warp-svc.service': 'WARP 服务', 'warp-xray-health.timer': '健康检查 ',
                 'v2ray.service': 'V2Ray    ', 'xray.service': 'Xray     '}.get(
            name, name.removesuffix('.service'))
        state = unit_text(units, name)
        extra = ''
        if name in (BRIDGE.name, 'warp-svc.service', 'warp-xray-health.timer'):
            enabled = units.get(name, {}).get('UnitFileState')
            if enabled in ('enabled', 'disabled'):
                extra = '    开机自启' + ('已开启' if enabled == 'enabled' else '已关闭')
        color = 'ok' if state == '运行中' else 'error' if state == '启动失败' else 'warn'
        if ui.width() < 40 or len(label) > 10:
            lines.append(ui.formatted(f'{label.strip()}  {state}{extra}', color))
        else:
            lines.append('  ' + label + '    ' + ui.paint(state, color) + ui.paint(extra, 'muted'))
    return '\n'.join(lines)


def show_health_summary():
    try:
        state = read_health_state(BASE / 'health-state.json', readonly=True)
    except (OSError, ValueError) as exc:
        ui.message('warn', str(exc))
        return
    now = time.time()
    items = [f'连续失败 {state["failures"]} / 3']
    if 'action' in state:
        items.append('上次操作 ' + state['action'])
    for label, delay in [('重连等待', state.get('next_try', 0) - now),
                         ('重启冷却', restart_delay(state, now))]:
        if delay > 0:
            items.append(f'{label} {int(delay + 0.99)} 秒')
    ui.text('   '.join(items), 'warn' if state['failures'] else 'muted')


def show_routing(units):
    targets = running_configs(units)
    if not targets:
        ui.message('warn', '未识别到运行中的单文件代理服务。请核对服务名和启动参数。')
        return
    for service, path in targets.items():
        try:
            cfg = load(path)
            label, domains, i = inspect_rules(cfg)
            protocols = sorted({x['protocol'] for x in cfg.get('inbounds', [])
                                if isinstance(x.get('protocol'), str)})
            ui.detail(service, ', '.join(protocols) or '未识别入站')
            ui.detail('配置文件', path)
            if i is None:
                ui.message('warn', '分流规则  ' + label)
            else:
                ui.detail('分流规则', f'{label}  ·  {len(domains)} 个域名  ·  客户端命中未验证')
        except (OSError, ValueError) as exc:
            ui.message('warn', f'{service}  {exc}')


def client_status():
    if external():
        return True, 'Debian 11 兼容模式，请以真实出口检测为准。'
    if not boxed() and not shutil.which('warp-cli'):
        return False, '找不到 warp-cli，请检查 WARP 安装。'
    try:
        result = run(warp_command() + ['status'], check=False, capture=True, timeout=5)
        return result.returncode == 0, result.stdout.strip() or result.stderr.strip() or '未返回状态'
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def status(args):
    from concurrent.futures import ThreadPoolExecutor, as_completed

    quick = getattr(args, 'quick', False)
    ui.section('运行状态', '仅查询本地服务' if quick else '本地服务与 WARP 出口分别检查')
    families = {None: '自动', 'ipv4': 'IPv4', 'ipv6': 'IPv6'}
    with ThreadPoolExecutor(max_workers=2 if quick else 5) as pool:
        units_job = pool.submit(local_units)
        client_job = pool.submit(client_status)
        checks = {} if quick else {pool.submit(probe, f): f for f in families}
        units = units_job.result()
        print(overview(units), flush=True)
        if units.get('warp-xray-health.timer', {}).get('ActiveState') == 'active':
            show_health_summary()
        show_routing(units)
        ok, detail = client_job.result()
        if not ok:
            ui.message('warn', 'WARP 客户端状态查询失败。')
        ui.detail('WARP 客户端', detail)
        if quick:
            return
        ui.section('代理出口', '通过本机 SOCKS5 并行测试，单项目标失败不代表全部掉线。')
        for job in as_completed(checks):
            label = families[checks[job]]
            try:
                passed, fields, error = job.result()
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                passed, fields, error = False, {}, str(exc)
            summary = '通过' if passed else '未通过'
            print(ui.paint(f'  {label}    {summary}', 'ok' if passed else 'warn') +
                  ('    ' + fields['ip'] if fields.get('ip') else ''), flush=True)
            if error:
                ui.text(error, 'muted')
    ui.text('IPv4 / IPv6 检查代理出口地址族，不代表 VPS 入站能力。', 'muted')


def ask_config(default='/usr/local/etc/xray/config.json'):
    while True:
        config = ui.ask('Xray / V2Ray 配置文件绝对路径', default=default,
                        hint='需要具体 JSON 文件，例如 config.json，不能只填写目录。')
        if not Path(config).is_absolute():
            ui.message('warn', '请填写以 / 开头的绝对路径。')
            continue
        try:
            cfg = load(config)
            route_rules(cfg)
            return config, cfg
        except (OSError, ValueError) as exc:
            ui.message('warn', str(exc))


def ask_service(default='xray.service'):
    while True:
        service = ui.ask('systemd 服务名', default=default, hint='填写服务名即可，不需要 /etc/systemd/system/ 路径。')
        if service.startswith('/') and service.endswith('.service'):
            service = Path(service).name
            ui.message('info', '已识别服务名：' + service)
        if re.fullmatch(SERVICE_RE, service):
            return service
        ui.message('warn', '服务名应类似 xray.service 或 v2ray.service。')


def choose_target():
    choices = running_configs(local_units(timeout=2))
    config, service = '/usr/local/etc/xray/config.json', 'xray.service'
    if len(choices) == 1:
        service, config = next(iter(choices.items()))
        ui.detail('已识别', service)
    elif choices:
        options = list(choices.items())
        for i, (name, path) in enumerate(options, 1):
            ui.detail(f'{i}  {name}', path)
        while True:
            selected = ui.ask('选择服务编号，或输入 0 手动填写')
            if selected == '0':
                break
            if selected in {str(i) for i in range(1, len(options) + 1)}:
                service, config = options[int(selected) - 1]
                break
            ui.message('warn', '请输入列表中的编号。')
    elif DEBIAN == 11:
        paths = ['/usr/local/etc/v2ray/config.json', '/etc/v2ray/config.json']
        existing = [p for p in paths if Path(p).is_file()]
        if existing or not Path(config).is_file():
            service, config = 'v2ray.service', (existing or paths)[0]
    config, cfg = ask_config(config)
    if not choices and '/v2ray/' in str(config):
        service = 'v2ray.service'
    service = ask_service(service)
    binary = service_context(service, config)
    if is_v2ray(binary) and 'router' in cfg:
        raise ValueError('仅支持 V2Ray 传统单文件 JSON。')
    return config, cfg, service, binary


def setup_warp(plan):
    m = load(plan / 'manifest.json')
    verified_bytes(m['config'], m['original_sha256'], '配置已变更，请重新运行 setup。')
    service_context(m['service'], m['config'])
    if boxed() or external():
        return install_compat(plan)
    pristine = (not package_installed('cloudflare-warp') and not shutil.which('warp-cli')
                and not any(p.exists() or p.is_symlink() for p in
                            [WARP_KEY, WARP_REPO, *WARP_DIRS, *HEALTH_UNITS]))
    receipt = {'kind': 'new' if pristine else 'existing'}
    save(plan / 'warp-setup.json', receipt)
    try:
        install_warp(None)
    finally:
        if pristine:
            for path in (WARP_REPO, WARP_KEY):
                if path.is_file() and not path.is_symlink():
                    receipt[path.name] = digest(path)
            save(plan / 'warp-setup.json', receipt)


def cleanup_setup(args):
    plan = Path(args.plan).resolve(strict=True)
    if plan.parent != BASE.resolve() or not plan.name.startswith('plan-'):
        raise ValueError('请选择本工具的安装计划。')
    if external():
        raise ValueError('外部代理由原服务管理，本工具不会卸载。')
    if boxed():
        if ui.ask('只清理中断的专属 WARP 容器和转发单元，输入 CLEANUP 确认') != 'CLEANUP':
            return
        with mutation_lock():
            plan, m = checked_uninstall_plan(plan)
            if (digest(m['config']) != m['original_sha256'] or any(BASE.glob('plan-*/applied'))
                    or any(p.exists() for p in HEALTH_UNITS) or load(BOX / 'owner.json').get('plan') != plan.name):
                raise ValueError('配置、安装计划或健康检查状态不符，停止清理。')
            remove_box()
        return
    ui.message('warn', '仅限中断的新装。将移除本次新增的 WARP 软件包和源文件。请确认没有其他程序使用。')
    if ui.ask('输入 CLEANUP 确认清理，回车取消') != 'CLEANUP':
        return
    with mutation_lock():
        plan, m = checked_uninstall_plan(plan)
        receipt = load(plan / 'warp-setup.json')
        if (receipt.get('kind') != 'new' or digest(m['config']) != m['original_sha256']
                or any(BASE.glob('plan-*/applied')) or any(p.exists() for p in HEALTH_UNITS)
                or any(p != plan and (p / 'manifest.json').exists() for p in BASE.glob('plan-*'))):
            raise ValueError('发现已有安装、健康检查、其他计划或配置变更，停止清理。')
        service_context(m['service'], m['config'])
        paths = [p for p in (WARP_REPO, WARP_KEY) if p.name in receipt]
        for path in paths:
            if path.is_symlink() or (path.exists() and digest(path) != receipt[path.name]):
                raise ValueError('源文件发生变化，停止清理。')
        check_shared_key()
        if package_installed('cloudflare-warp'):
            apt(['purge', '-y', 'cloudflare-warp'])
        for path in paths:
            path.unlink(missing_ok=True)
        (plan / 'warp-setup.json').unlink()
    ui.message('ok', '已清理中断的新装。保留管理工具、备份和共享依赖。')


def setup(_):
    ui.section('Google 分流 · 设置向导', '单文件 JSON   /   Xray 或 V2Ray 4、5')
    ui.section('01  核对配置和服务', '面板或多文件配置请使用 warp-xray export。')
    if DEBIAN == 11:
        ui.message('warn', 'Debian 11 已结束常规支持。优先复用现有 WARP，首次部署可选择 Debian 12 容器。')
    config, cfg, service, binary = choose_target()
    label, domains, position = inspect_rules(cfg)
    if managed_present(cfg):
        if position is None:
            raise ValueError('托管规则残缺或冲突，已停止。请核对出站和路由，保留原始备份。')
        ui.message('info', f'跳过重复配置，保留原始备份。{label}，共 {len(domains)} 个域名。')
        if domains != DOMAINS:
            ui.command('warp-xray update-rules')
        if not probe()[0]:
            ui.message('warn', 'WARP 代理未通过检测，请先检查出口。')
            ui.command('warp-xray status')
            if ui.confirm('安装 / 复用官方 WARP 并设置本地代理？', hint='选择 y 表示接受 Cloudflare 条款。'):
                mutate(install_warp, None)
        if ui.confirm('启用 / 更新健康检查？'):
            mutate(enable_health, None)
        return
    ui.section('02  选择路由优先级')
    index = ask_rule_index(route_rules(cfg))
    sniff = not is_v2ray(binary) and ui.confirm('为缺少嗅探配置的入站补充域名嗅探？',
                       hint='仅用于路由，保留现有嗅探设置。')
    ui.section('03  备份与校验')
    plan = mutate(prepare, argparse.Namespace(config=config, service=service, rule_index=index,
                                              add_sniffing=sniff, domains=None, expected_config=cfg))
    ui.detail('配置文件', config)
    ui.detail('服务', service)
    ui.detail('新规则插入位置', index)
    if not ui.confirm('继续设置 WARP 并应用分流？', hint='将短暂重启代理服务。启动失败时尝试恢复原配置。'):
        ui.message('info', '已保留候选配置，尚未修改 WARP 或代理配置。')
        return
    ui.section('04  准备 WARP 并应用分流')
    try:
        if external() or boxed():
            mutate(setup_warp, plan)
        elif ui.confirm('安装 / 复用官方 WARP，并设置本地代理？',
                      hint='选择 y 表示接受 Cloudflare 条款。选择 n 仅使用已就绪的本地代理。'):
            mutate(setup_warp, plan)
        mutate(apply, argparse.Namespace(plan=str(plan)))
    except (Exception, KeyboardInterrupt):
        receipt = plan / 'warp-setup.json'
        if ((receipt.is_file() and load(receipt).get('kind') == 'new')
                or (boxed() and load(BOX / 'owner.json').get('plan') == plan.name)) and not (plan / 'applied').exists():
            ui.message('warn', '若放弃本次新装，可单独清理本次新增的 WARP。')
            ui.command('warp-xray cleanup-setup --plan ' + str(plan))
        raise
    ui.section('05  可选维护功能')
    if Path('/usr/local/bin/warp-google').exists():
        if ui.confirm('备份并清理已识别的旧透明代理？', hint='适用于最初的 warp-g.sh。'):
            mutate(cleanup, argparse.Namespace(plan=str(plan)))
    question = '启用健康检查（外部代理仅监测）？' if external() else '启用健康检查与有限自动恢复？'
    if ui.confirm(question, hint='检测结果可在菜单 2 查看。'):
        mutate(enable_health, None)
    ui.section('配置完成')
    ui.message('ok', '代理分流配置已应用。请用客户端测试 Google 和其他网站。')
    ui.command('warp-xray status')


def disable_health(_):
    stop_health()
    ui.message('ok', '健康检查已暂停，当前 WARP 连接不会被断开。')


def obsolete_releases():
    releases = INSTALL_ROOT / 'releases'
    if releases.is_symlink() or releases.resolve() != releases.absolute() or not releases.is_dir():
        return []
    wrapper = WRAPPER.read_text()
    match = re.search(re.escape(str(releases)) + r'[/\\]([0-9a-f]{40})[/\\]warp-xray\.py', wrapper)
    if not match:
        raise ValueError('无法确认当前管理工具版本，停止清理。')
    keep = {match[1], Path(__file__).resolve().parent.name}
    previous = INSTALL_ROOT / 'previous-release'
    previous_id = previous.read_text().strip() if previous.is_file() else ''
    if re.fullmatch('[0-9a-f]{40}', previous_id):
        keep.add(previous_id)
    references = [wrapper]
    for unit in HEALTH_UNITS:
        if unit.is_file():
            references.append(unit.read_text())
    for cmdline in Path('/proc').glob('[0-9]*/cmdline'):
        try:
            references.append(cmdline.read_bytes().decode(errors='replace'))
        except (FileNotFoundError, ProcessLookupError):
            continue
    candidates = []
    for directory in releases.iterdir():
        if (not re.fullmatch('[0-9a-f]{40}', directory.name) or not directory.is_dir()
                or directory.is_symlink() or directory.name == match[1]):
            continue
        if (set(p.name for p in directory.iterdir()) == {'warp-xray.py', 'warp-xray.sh'}
                and all(p.is_file() and not p.is_symlink() for p in directory.iterdir())):
            candidates.append(directory)
    candidates.sort(key=lambda d: d.stat().st_mtime_ns, reverse=True)
    if candidates and (not previous_id or previous_id == match[1] or not (releases / previous_id).is_dir()):
        keep.add(candidates[0].name)
    return [d for d in candidates if d.name not in keep and not any(str(d) in r for r in references)]


def prune(_):
    candidates = obsolete_releases()
    if not candidates:
        ui.message('info', '没有可清理的旧工具版本。')
        return
    ui.section('清理旧工具版本', '保留当前和上一版，不清理备份或分流计划。')
    for directory in candidates:
        ui.detail('待移除', directory)
    if not ui.confirm('确认删除以上目录？请先确认自定义服务未引用它们。'):
        return
    with mutation_lock():
        if candidates != obsolete_releases():
            raise ValueError('版本或引用已变化，请重新预览。')
        for directory in candidates:
            for name in ('warp-xray.py', 'warp-xray.sh'):
                (directory / name).unlink()
            directory.rmdir()
    ui.message('ok', '已清理旧工具版本。')


def menu(_):
    while True:
        header = ui.section_text('WARP · Google 分流管理', 'Debian 11 / 12 / 13+    Xray / V2Ray')
        summary = overview(local_units(timeout=1))
        options = ('1   安装 / 配置分流', '2   查看状态与出口', '3   更新 Google 分流规则', '',
                   '4   开启 / 更新健康检查', '5   暂停健康检查', '',
                   '6   恢复原始配置（保留 WARP）', '7   完整卸载并恢复原配置',
                   '8   清理旧工具版本', '0   退出')
        items = '\n'.join(ui.formatted(line).replace(line[0], ui.paint(
            line[0], 'warn' if line[0] == '7' else 'info'), 1) if line else '' for line in options)
        choice = ui.ask('请选择操作', default='0', prefix=header + '\n' + summary + '\n\n' + items + '\n')
        if choice == '0':
            return
        try:
            if choice == '1':
                setup(None)
            elif choice == '2':
                while True:
                    status(None)
                    if ui.ask('回车返回菜单    R 重新测试').lower() != 'r':
                        break
                continue
            elif choice == '3':
                update_rules(argparse.Namespace(plan=None))
            elif choice == '4':
                mutate(enable_health, None)
            elif choice == '5':
                mutate(disable_health, None)
            elif choice == '6':
                directory = ui.ask('备份计划目录', hint='留空自动查找唯一匹配的已应用备份。')
                plan, m = select_uninstall_plan(directory or None)
                ui.detail('恢复目标', m['config'])
                if digest(m['config']) == m['original_sha256']:
                    ui.message('info', '文件已经是原配置。')
                elif ui.confirm('恢复原配置并重启代理服务？', hint='仅恢复配置，WARP 与健康检查保留。'):
                    mutate(restore, argparse.Namespace(plan=str(plan)))
            elif choice == '7':
                if uninstall(argparse.Namespace(plan=None)):
                    return
                continue
            elif choice == '8':
                prune(None)
            else:
                ui.message('warn', '请选择 0 到 8。')
                continue
        except (ValueError, OSError, subprocess.SubprocessError, KeyError) as exc:
            report_error(exc)
        ui.ask('按回车返回管理菜单')


def report_error(exc):
    print('', flush=True)
    ui.message('error', '另一个 WARP 管理操作正在运行，请稍后重试。'
               if isinstance(exc, BlockingIOError) else str(exc))
    if isinstance(exc, subprocess.CalledProcessError):
        diagnostic = (exc.stderr or '').strip() or (exc.stdout or '').strip()
        if diagnostic:
            ui.text('命令返回信息：', 'muted')
            ui.text(diagnostic)
    print('', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--no-color', action='store_true', help='关闭终端颜色（也支持 NO_COLOR）')
    sub = p.add_subparsers(dest='command')
    for cmd in ('install-warp', 'enable-health', 'watchdog', 'disable-health', 'update-health', 'setup', 'menu'):
        sub.add_parser(cmd)
    sub.add_parser('status').add_argument('--quick', action='store_true', help='仅显示本地状态，跳过外网探测')
    e = sub.add_parser('export', help='只导出面板/多文件配置需要合并的片段')
    e.add_argument('--output', required=True)
    e.add_argument('--domains')
    e.add_argument('--socks-style', choices=['legacy', 'current'], default='legacy')
    s = sub.add_parser('prepare', help='备份并生成候选配置，不重启服务')
    s.add_argument('--config', required=True)
    s.add_argument('--service', default='xray.service')
    s.add_argument('--rule-index', type=int)
    s.add_argument('--domains')
    s.add_argument('--add-sniffing', action='store_true')
    for cmd in ('apply', 'restore', 'cleanup-legacy'):
        q = sub.add_parser(cmd)
        q.add_argument('--plan', required=True)
    sub.add_parser('prune', help='预览并清理旧工具版本')
    sub.add_parser('cleanup-setup', help='清理中断的新装').add_argument('--plan', required=True)
    sub.add_parser('update-rules', help='预览并更新托管的 Google 分流清单').add_argument('--plan')
    u = sub.add_parser('uninstall', help='先恢复原始 Xray / V2Ray 配置，再完整卸载 WARP 和工具；保留备份')
    u.add_argument('--plan', help='指定原始计划；默认寻找唯一匹配的已应用备份')
    args = p.parse_args()
    ui.no_color = args.no_color
    args.command = args.command or 'menu'
    root()
    actions = {'update-rules': update_rules, 'prune': prune, 'cleanup-setup': cleanup_setup,
               'menu': menu, 'uninstall': uninstall, 'setup': setup, 'install-warp': install_warp, 'prepare': prepare, 'apply': apply,
               'restore': restore, 'export': export, 'cleanup-legacy': cleanup,
               'enable-health': enable_health, 'watchdog': watchdog, 'status': status,
               'disable-health': disable_health, 'update-health': update_health}
    action = actions[args.command]
    if args.command in ('status', 'menu', 'setup', 'watchdog', 'uninstall', 'update-rules', 'prune', 'cleanup-setup'):
        action(args)
    else:
        mutate(action, args)


if __name__ == '__main__':
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print('', flush=True)
        ui.message('info', '操作已中止，终端日志已保留。')
        sys.exit(130)
    except (ValueError, OSError, subprocess.SubprocessError, KeyError) as exc:
        report_error(exc)
        sys.exit(1)
