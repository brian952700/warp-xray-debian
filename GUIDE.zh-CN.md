# WARP 官方客户端与 Xray / V2Ray 分流

Debian 12、13 使用官方原生软件源。Debian 11 使用下述兼容方式。后续发行版需 Cloudflare 软件源提供对应的发行版代号。

## Debian 11 兼容模式

1. 运行一键安装命令或 `sudo warp-xray setup`。确认实际服务名和配置文件。Debian 11 的 V2Ray 4.x 支持 `-config`，V2Fly v5 支持 `run -c`。均要求传统 JSON 的 outbounds 数组。不要把包含 UUID 等凭据的配置发到公开仓库。
2. 脚本会验证本机 40000 端口。已有 WARP 出口通过 HTTPS trace 校验后直接复用。外部代理只做健康监测。发现已有但不可用的 warp-cli 时先自行恢复，工具不会接管它。
3. 没有代理时可确认创建 `warp-xray-bullseye` 容器。宿主机需要 systemd、可用的 `/dev/net/tun` 和本机 Docker。确认安装 docker.io 会启动 Docker 并启用开机启动，可能改变网桥和防火墙，请先评估现有网络。已有 Docker 时请自行确认其开机启动设置。
4. 构建时拉取 debian:12-slim，仅在镜像内通过签名校验安装官方 cloudflare-warp。容器使用独立网桥、NET_ADMIN 和 TUN，不使用 host 网络或特权模式，不发布 TCP 端口。宿主机的 systemd 套接字仅监听 127.0.0.1:40000，通过私有 Unix 套接字接入容器。容器按 unless-stopped 策略启动，建议启用菜单 4 的健康检查。
5. `warp-xray status` 可查看出口。若失败，检查 `docker logs --tail 40 warp-xray-bullseye` 和 `systemctl status warp-xray-bullseye.socket`。镜像构建需要 Docker Hub、Debian 和 Cloudflare 软件源可达。容器兼容模式不属于 Cloudflare 官方对 Debian 11 的支持范围。
6. 容器注册保留在原容器内，直接删除容器会丢失注册。不要自行替换同名容器。完整卸载先恢复配置，核对容器归属后移除本工具创建的容器、转发单元和健康检查。保留 Docker、镜像和缓存，外部 WARP 服务与宿主机软件源也会保留。下文涉及宿主机 WARP 软件包和软件源的操作只适用于原生模式。

## 推荐使用设置向导

安装好管理命令后运行 `sudo warp-xray`。选 1 核对配置、生成备份并校验。选 2 查询出口。选 3 单独更新当前安装版本附带的规则。选 4 或 5 管理健康检查。选 6 恢复原始配置。选 7 完整卸载。选 8 清理旧工具版本。

向导优先识别常用的运行中服务及已有计划记录的服务。只有一个可核验实例时，默认使用实际路径和服务名。多个实例时选择目标，无法发现时可手填。以下分步命令适合需要单独操作的用户。

## 文件与适用范围

终端界面已增加步骤标题、颜色分级、独立输入行及默认值提示。输入路径或序号错误时可以重填；原始包管理日志与命令失败原因仍然保留。运行 `sudo warp-xray` 打开管理菜单；也可以继续使用原有子命令。无颜色模式使用 `sudo warp-xray --no-color status` 或设置 `NO_COLOR`。

- `warp-xray.sh`：启动入口，需和 `warp-xray.py` 放在同一目录。
- `warp-xray.py`：主体，仅使用 Python 3 标准库。
- 只处理通过本机代理内核的流量，不影响服务器其他程序的出站。
- 自动应用要求 systemd 直接运行 Xray 或 V2Ray 4 / 5，并明确指定一个传统 JSON 文件。目录、JSONC、重复字段、jsonv5、非空 routing.settings.rules 不自动覆盖。
- **有面板时，无论 Xray 进程如何启动，都应使用 export，由面板保存配置。** 不能仅因 prepare 能识别文件就绕过面板，否则面板可能覆盖修改。
- 不安装或升级代理内核，不改变客户端连接信息，不重置 WARP 注册、许可，不自动换 IP，不修改 VPS 入站监听。
- 配置备份含有现有密钥，只存放在 root 可访问的计划目录中，不要公开上传。

## 1. 上传并检查环境

将 `.sh` 和 `.py` 上传到服务器同一目录，例如 `/root/warp-xray/`，进入该目录。

```bash
sudo apt-get update
sudo apt-get install -y python3 curl ca-certificates
bash warp-xray.sh --help
systemctl cat xray.service
```

最后一条用于确认启动方式和配置路径，服务名可能不同。`export` 的配置输出目录权限受系统已有目录权限影响，建议指定新目录。

## 2. 安装/复用并设置官方 WARP 代理

```bash
sudo bash warp-xray.sh install-warp
sudo bash warp-xray.sh status
```

以下说明针对原生安装。执行本命令代表接受 WARP 条款并允许切换到 proxy 模式、设置端口 40000；会影响原先使用 WARP 全局模式的其他服务。如果已安装客户端，则复用现有版本，不自动升级。首次安装使用 Cloudflare 官方 APT 源和签名校验。不能在官方源不支持当前代号时继续安装。

`status` 分别使用自动、IPv4 目标、IPv6 目标进行真实 SOCKS 请求。`warp=on`/`plus` 才视为健康。IPv4、IPv6 都请求 `https://one.one.one.one/cdn-cgi/trace`，使用 curl 的 `--connect-to` 分别固定目标地址为 `1.1.1.1`、`2606:4700:4700::1111`，保留原域名的 TLS/SNI 和证书校验。两项均校验出口 IP 地址族。固定地址可以避免专用探测域名解析失败。自动项成功表示该次代理请求可用，固定目标失败时应结合其他测试结果判断。VPS 入站双栈能力需单独测试。

## 3A. 生成单文件候选配置

经典 V2Ray 使用 `v2ray -config 配置文件`。V2Fly v5 需以 `v2ray run -c 配置文件` 启动，保留已有嗅探设置。VMess 入站应能识别域名。若有现有路由，按提示补充插入位置。先保留 API 和拦截规则，再插入 Google 分流。脚本会拦住明显的无条件网络兜底，复杂规则仍需人工核对。

```bash
sudo bash warp-xray.sh prepare \
  --config /usr/local/etc/v2ray/config.json \
  --service v2ray.service
```

### Xray 示例

下面路径只是例子，请替换成实际配置路径和服务名：

```bash
sudo bash warp-xray.sh prepare \
  --config /usr/local/etc/xray/config.json \
  --service xray.service
```

如果已有路由规则，脚本会显示各规则序号和出站标签，然后要求明确插入位置。规则从 0 编号；`--rule-index N` 表示在原第 N 条规则前插入。例如：

```bash
sudo bash warp-xray.sh prepare \
  --config /usr/local/etc/xray/config.json \
  --service xray.service \
  --rule-index 2 \
  --add-sniffing
```

**2 仅是示例，不是通用正确值。** 必须让 API 路由、安全拦截等需要优先的规则留在前面，让原有兜底规则留在 Google 分流后面。插入位置决定哪些原有规则会被 Google 分流优先匹配；不要不看原规则就填 0。

默认出站和其他规则顺序均保留。新增 SOCKS 出站追加到列表末尾，避免意外成为默认出站。不改变已有 DNS 配置和 domainStrategy。

`--add-sniffing` 仅对尚无 sniffing 字段的常见代理入站补充 HTTP/TLS/QUIC 嗅探，并设 routeOnly；已有嗅探设置不覆盖。客户端传递域名时通常能直接匹配；纯 IP、ECH、无法嗅探或未列入清单的 Google 流量仍可能不匹配。已有禁用嗅探的配置需人工检查，脚本不会偷偷启用它。旧内核若不支持所加字段，Xray 自检将阻止应用。

成功后输出一个 `/var/lib/warp-xray/plan-...` 目录。里面包含原始备份、候选配置和哈希清单。候选配置必须通过当前 Xray 二进制自检；旧 SOCKS 格式不通过时会尝试新版格式。

```bash
# 本地查看候选文件；不要将含密钥的配置公开发送
sudo less /var/lib/warp-xray/plan-实际编号/candidate.json

# 应用会短暂重启 Xray，中断现有连接
sudo bash warp-xray.sh apply --plan /var/lib/warp-xray/plan-实际编号
```

应用前再次检查配置是否被其他程序改动、候选哈希、Xray 自检和 WARP 实际连通。通过后原子替换配置，保留权限与所有者。新服务启动失败时恢复原 Xray 配置并重启。服务启动成功不等于业务端到端成功，仍需客户端测试。

## 3B. 面板或多文件配置：导出配置片段

```bash
sudo bash warp-xray.sh export --output /root/warp-xray-fragments
```

将导出的两个出站合并到面板的出站设置，将两条路由合并到面板路由中，并正确安排优先级。**这些文件是片段，不是完整配置，不要覆盖原 config。** 如当前 Xray 要求新版 SOCKS 字段，用：

```bash
sudo bash warp-xray.sh export \
  --output /root/warp-xray-fragments-new \
  --socks-style current
```

由面板保存、执行完整配置检查和重启。不要同时再用 prepare/apply。面板场景的旧脚本清理需要按下方清理边界人工操作，因为本工具不会伪造一个自动应用计划。

## 4. 清理原 warp-g.sh 的透明代理

普通单文件模式下，确认新配置已应用，再执行：

```bash
sudo bash warp-xray.sh cleanup-legacy --plan /var/lib/warp-xray/plan-实际编号
```

只识别本次提供的旧脚本特征。清理前备份旧文件与 iptables 状态，不执行未知的旧脚本：

- 停用并移除旧 `warp-google.service`，避免开机重建透明代理。
- 删除精确的 OUTPUT → WARP_GOOGLE 跳转及该专用链，不清空整个防火墙。
- 删除旧脚本添加的 `2607:f8b0::/32` IPv6 黑洞路由。
- 删除 `/etc/gai.conf` 中旧脚本写入的精确行 `precedence ::ffff:0:0/96  100`，其他行保留。若这个相同行原本就是你手动设置的，需要事后根据需要恢复。
- 移除识别到的旧 `/usr/local/bin/warp-google` 和旧管理命令 `warp`，防止误操作重新接管网络。
- 不全局 pkill、不卸载 redsocks、不覆盖或删除其配置，因为可能有其他服务使用。

如果你曾使用 netfilter-persistent 等工具保存旧规则，还需检查其持久化文件，避免重启后恢复旧链；本工具不擅自重写共享持久化防火墙文件。清理结果需重启后复核。

面板用户可按上述边界人工清理，保留原文件备份，尤其先停用旧服务。**直接运行旧脚本的 stop 或 systemctl stop 旧服务，会执行其全局 pkill redsocks，可能影响其他 redsocks 用途。** 不清楚用途时先不要运行旧 stop，检查服务并清除 ExecStop 后再停用。也可以先把当前面板类型和相关配置发来，针对该环境补充迁移流程。

## 5. 启用健康检查

```bash
sudo bash warp-xray.sh enable-health
systemctl list-timers warp-xray-health.timer
journalctl -u warp-xray-health.service -n 60 --no-pager
```

使用已安装的管理命令或独立脚本启动健康检查。定时器约每分钟通过 SOCKS5 请求 Cloudflare HTTPS trace，连续三次失败后再用备用地址复核。重连前重新核对定时器和代理状态。恢复失败后按 1、2、4 分钟退避，之后维持 4 分钟。仅服务重启受 15 分钟冷却限制。正常时不改写状态文件。计时器调度和实际请求耗时会影响间隔。

此功能不会重启服务器或代理内核，不重置注册。两个检测域名都依赖 Cloudflare，外部故障可能影响结果。

暂停自动恢复后再手动断开 WARP，否则健康检查会重新连接：

```bash
sudo bash warp-xray.sh disable-health
```

## 维护已安装的分流

```bash
sudo warp-xray update-rules
sudo warp-xray prune
```

更新域名时，工具核对当前文件哈希、原始备份和托管规则，并列出增删项。首次原始备份持续保留，上一版在新计划的 `previous.json`。启动失败时尝试恢复上一版。没有差异时跳过写入和重启。多份计划无法区分时使用 `update-rules --plan /var/lib/warp-xray/plan-实际编号`。若清单是自定义的，继续通过原自定义方式管理。

`prune` 仅预览可清理的旧工具版本。确认后保留当前和上一版本、健康检查或进程仍在引用的版本以及带额外文件的目录。请先检查自定义服务是否固定引用旧路径。计划和卸载归档不在清理范围。

若设置向导首次安装 WARP 中途失败，在工具提示下使用 `cleanup-setup --plan 计划目录`。输入 `CLEANUP` 前确认没有其他程序依赖 WARP。复用已有安装、已经应用配置或存在其他计划时会停止操作。该命令保留管理工具、备份与共享依赖。

## 域名、UDP、IPv6 和测试范围

默认域名清单覆盖常见 Google 搜索/API/静态资源、YouTube、部分广告域名及几个地区域名，不代表所有 Google 产品、国家后缀或所有 Google Cloud 用户。它不是 Google ASN 全量路由，也不会自动更新远端规则集。

可提供自定义纯域名清单，每行一个，不带 `domain:`、协议或通配符；`#` 开头为注释。`--domains 文件` 同时适用于 prepare 和 export，**替换整个默认清单**。脚本主体的 DOMAINS 常量是完整默认列表。

```bash
sudo bash warp-xray.sh prepare \
  --config /usr/local/etc/xray/config.json \
  --rule-index 2 --domains /root/google-domains.txt
```

匹配的 TCP 进入 WARP；匹配的所有 UDP 被拒绝，避免未经验证就依赖官方本地代理转发 UDP。支持回退的浏览器通常会改用 TCP HTTPS；需要 UDP 的应用可能失败。没有匹配到域名的 QUIC 不保证被拦截，必须在实际客户端测试，而不是声称全部 UDP 已受控。

不强制关闭 IPv6、不改变 VPS 监听地址、不更改系统 DNS。IPv4/IPv6 的 IP 目标只要能匹配相应路由并且 WARP 代理支持该目标，都可以通过该出站。双栈能力应实测，不承诺单凭配置实现完整双栈。

迁移后至少检查：

1. 客户端能连接 VPS；Google 搜索和实际使用的 Google 产品正常。
2. 非 Google 网站沿用原路由；必要时查看 Xray 路由日志确认出站标签。
3. 开启 QUIC 的浏览器能够回退、纯 IP 请求行为符合预期。
4. `status` 各项结果及客户端 IPv4/IPv6 目标测试。
5. 重启后旧 WARP_GOOGLE 链没有重建，WARP 代理与计时器正常。

服务器 `curl https://google.com` 是服务器直连测试，不是 Xray 入站分流测试；`status` 则仅测试 WARP SOCKS 数据路径，也不能证明 Xray 规则匹配正确。

## 恢复与故障收集

### 新增：重复安装检测和完整卸载

新版会在询问插入位置前识别已有/残留的 WARP 分流并跳过重复安装。配置路径必须指向 JSON 文件，填写目录时会给出明确提示。

更新已安装的管理工具（不重新配置 Xray）：

```bash
curl -fsSL https://raw.githubusercontent.com/brian952700/warp-xray-debian/main/install.sh | sudo bash -s -- --download-only
```

完整卸载并恢复原 config：

```bash
sudo warp-xray uninstall
# 若有多个备份而无法唯一确定，指定原始计划：
sudo warp-xray uninstall --plan /var/lib/warp-xray/plan-实际编号
```

输入 UNINSTALL 确认后，先校验备份与实际服务、恢复原 config 并重启代理内核，再按安装模式移除组件。原生模式会清理健康检查、WARP 软件包、本地注册数据、软件源/密钥及工具。归档保留在 `/var/backups/warp-xray/时间编号/`，包括原始计划、卸载前 config 和阶段记录。原配置无法启动时尝试换回当前分流配置，不继续卸载。

config 已有后续修改或缺少有效备份时拒绝覆盖；不会卸载 Xray，不自动清理共享依赖/redsocks，不删除系统 journal，不自动恢复旧透明代理。未知旧规则或其他依赖 WARP 的跟踪配置会阻止完整卸载。面板/多文件模式需在面板中自行恢复，不支持自动恢复导出的片段。

### 只恢复配置、不卸载 WARP

```bash
sudo bash warp-xray.sh restore --plan /var/lib/warp-xray/plan-实际编号
```

只恢复该计划的 Xray 原始配置。如果当前配置已被面板/其他操作修改，或备份哈希不符，会拒绝覆盖，需人工合并。不会自动恢复旧透明代理、全局 WARP 模式、系统包或源，也不会卸载 WARP。清理前文件位于计划内 legacy 子目录，必要时人工审阅恢复。

```bash
warp-cli --accept-tos status
sudo journalctl -u warp-svc -n 100 --no-pager
sudo journalctl -u xray.service -n 100 --no-pager
sudo journalctl -u warp-xray-health.service -n 100 --no-pager
sudo warp-diag
```

日志和诊断包可能含公网 IP、域名等信息，分享前脱敏。

## 依据

- Cloudflare 官方软件源（Debian 12/bookworm、13/trixie）：https://pkg.cloudflareclient.com/
- WARP Linux：https://developers.cloudflare.com/warp-client/get-started/linux/
- Xray 路由：https://xtls.github.io/en/config/routing.html
- Xray SOCKS 出站：https://xtls.github.io/en/config/outbounds/socks.html
