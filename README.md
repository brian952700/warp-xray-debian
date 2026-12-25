# WARP · Xray / V2Ray Google 分流

由现有 Xray 或 V2Ray 4 / 5 按域名分流，支持 VMess 入站。Debian 12、13 使用官方原生客户端。Debian 11 提供实验性兼容模式。更新的系统需要 Cloudflare 提供对应的软件源。

```text
客户端 → Xray / V2Ray ┬─ 命中 Google TCP → 本机 WARP SOCKS5
                      ├─ 命中 Google UDP → 拒绝
                      └─ 其他流量 → 原有路由
```

## Debian 11 + V2Ray

使用下方一键安装命令。向导先核对服务、单文件 JSON 和候选配置，验证 WARP 出口通过后才切换配置。

- 已有本机 `127.0.0.1:40000` WARP SOCKS5 时直接复用。健康检查仅监测，卸载时保留外部代理。
- 没有可用出口时，可在向导中同意构建 Debian 12 容器。容器使用 Cloudflare 官方软件包，需要本机 Docker、systemd、TUN、AMD64 或 ARM64。缺少 Docker 时会另行询问是否安装 Debian 的 docker.io。Docker 会管理宿主机网桥和防火墙，并带来额外资源开销。
- V2Ray 保持在宿主机。支持经典 `v2ray -config /etc/v2ray/config.json` 和新版 `v2ray run -c /usr/local/etc/v2ray/config.json`，以实际进程为准。
- [Cloudflare 原生支持列表](https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/cloudflare-one-client/download/linux-package-repository/)未列出 Debian 11。[Debian 11 LTS 已结束](https://www.debian.org/releases/bullseye/)，建议安排系统升级。兼容模式不会将 Bookworm 源加入宿主机。

## 已安装的服务器

先更新管理工具，再按需预览本机分流清单的变化。第一条命令不会重写代理配置。第二条仅在域名有变化并得到确认后修改配置和重启代理服务。

```bash
curl -fsSL https://raw.githubusercontent.com/brian952700/warp-xray-debian/main/install.sh | sudo bash -s -- --download-only
sudo warp-xray update-rules
```

已是 root 时可省略 sudo。工具更新与规则更新相互独立。仅更新工具后，已启用且使用管理入口的健康检查会在下一次执行时使用新逻辑。

## 一键安装

以 root 身份运行以下命令，普通用户将末尾的 `bash` 改为 `sudo bash`。

```bash
curl -fsSL https://raw.githubusercontent.com/brian952700/warp-xray-debian/main/install.sh | bash
```

极简系统先安装 curl 和根证书。

```bash
sudo apt-get update && sudo apt-get install -y curl ca-certificates
```

如需先审阅脚本再运行：

```bash
curl -fsSL https://raw.githubusercontent.com/brian952700/warp-xray-debian/main/install.sh -o install-warp-xray.sh
less install-warp-xray.sh
sudo bash install-warp-xray.sh
```

安装器解析 main 的当前提交，从同一提交下载程序并核对 SHA256，安装到 `/usr/local/lib/warp-xray/releases/`，创建 `warp-xray` 命令。校验用于检查文件一致性，不是独立的发布签名。GitHub API 限流或网络错误会停止安装；不会自动切到不可信镜像。

## 终端交互

安装过程按步骤显示；成功、注意和错误分别用绿色、黄色和红色区分。输入项单独换行，提供默认值与示例，错误路径或序号可以重填。原始包管理输出保留，WARP 重复的裸 `Success` 输出合并为明确提示；命令失败仍显示诊断信息。

直接输入命令打开管理菜单：

```bash
sudo warp-xray
```

支持纯文本终端和日志重定向：检测不到终端、`TERM=dumb`、设置了 `NO_COLOR` 或传入 `--no-color` 时不输出 ANSI 颜色。

```bash
sudo warp-xray --no-color status
sudo env NO_COLOR=1 warp-xray
```

以下预览使用真实菜单输出和模拟服务状态。

![新版终端界面](terminal-preview.png)

## 设置向导

1. 识别运行中的服务和配置路径。多个实例时手动选择，未识别时默认使用 `/usr/local/etc/xray/config.json` 和 `xray.service`，可修改。
2. 核对路由顺序。API 和拦截规则留在前面，兜底规则放在分流之后。遇到旧式 `routing.settings.rules` 请先迁移。Xray 可选择补充缺失的嗅探配置。
3. 先备份并用实际代理内核校验。确认后再选择安装或复用官方 WARP。应用时短暂重启代理服务，持续观察主进程约 2 秒，复核路径与文件哈希。启动失败时尝试回滚。
4. 可选择清理已识别的旧透明代理、启用健康检查。

面板和多文件配置请使用 `warp-xray export`。首次安装中断时，如有清理提示，请参考[维护说明](GUIDE.zh-CN.md#维护已安装的分流)。

**V2Ray + VMess** 可使用设置向导。填写实际的传统单文件 JSON 路径和服务名，通常是 `v2ray.service`。工具根据启动方式选择新版或经典校验命令，保留已有嗅探设置。域名分流需要客户端传递域名，或入站已有嗅探可识别域名。显式 jsonv5 及多文件目录请使用手动配置。

## 管理菜单

| 按键 | 操作 |
| --- | --- |
| 1 | 安装或检查单文件分流 |
| 2 | 查看本地服务和真实出口，按 R 重测 |
| 3 | 预览并更新 Google 域名清单 |
| 4 / 5 | 开启或暂停健康检查 |
| 6 | 仅恢复首次原配置，保留 WARP |
| 7 | 完整卸载并恢复原配置，需要输入 UNINSTALL |
| 8 | 预览旧工具版本，确认后清理，保留当前与上一版 |
| 0 | 退出 |

## 管理命令

### 旧版本安装出现 90 秒超时

旧版本对 APT 也使用了 90 秒超时，生成 initramfs 等耗时操作可能被中断。
已修复：APT 不设执行超时，等待包管理锁最多 300 秒；网络探测仍有短超时。

先查看是否还有包管理进程在工作：

```bash
ps -eo pid,ppid,etime,args | grep -E '[a]pt-get|[d]pkg|[u]pdate-initramfs|[m]kinitramfs'
```

若仍在工作，等待结束；不要删除锁文件或强行结束进程。确认结束后，逐条运行，前一条成功再执行下一条：

```bash
sudo dpkg --configure -a
sudo apt-get -f install
```

完成后重新执行本页的一键安装命令，下载新版工具并继续。只运行旧的 `warp-xray setup` 不会更新本地脚本。

### 日常操作

```bash
sudo warp-xray status
sudo warp-xray status --quick
sudo warp-xray
sudo warp-xray setup
sudo warp-xray enable-health
sudo warp-xray disable-health
sudo warp-xray restore --plan /var/lib/warp-xray/plan-实际编号
sudo warp-xray uninstall
```

`status` 通过 WARP 代理并行探测自动、IPv4、IPv6 三种目标。`status --quick` 仅查询本地服务和计时器。
IPv4、IPv6 项分别使用 Cloudflare 的固定 HTTPS 地址，并校验返回的出口 IP 地址族。自动项成功表示该次 WARP 代理请求可用，单个固定目标失败时应结合自动项及业务请求判断。

健康检查约每分钟执行一次。连续三次失败后用备用地址确认，复核定时器和代理状态，再尝试重连。重连失败时按 1、2、4 分钟退避，后续维持 4 分钟。服务重启至少间隔 15 分钟，期间仍允许重连。正常检查不改写健康状态文件。菜单仅查询本地状态，完整出口测试可用菜单 2 或 `warp-xray status`。

```bash
sudo journalctl -u warp-xray-health.service -n 60 --no-pager
```

配置准备从同一份原始内容生成备份、候选和校验值。脚本在替换前再次校验实时配置，启动失败时使用已核验的内容回滚。若 Xray 已停止，`restore` 可通过有效的 systemd 启动参数核对单个配置文件后恢复。

## 重复安装与完整卸载

重复设置会核验服务和分流结构。清单更新要求原始备份、候选配置、当前配置与托管规则一致。旧计划若与历史内置清单完全相同，会明确提示后再由用户确认。自定义清单、残缺规则和后续手改的配置不会自动覆盖。更新后仍可恢复首次原始配置。旧版回滚副本保存在新计划的 `previous.json`。

完整卸载前请确认没有其他程序依赖该出口。Debian 11 容器模式仅移除专属容器、容器内注册、本机转发、健康检查和管理工具，保留 Docker 和镜像缓存。外部代理模式保留原代理。以下软件包移除步骤仅适用于原生安装模式，原生模式会移除复用的官方客户端。

```bash
sudo warp-xray uninstall
```

脚本会自动查找唯一匹配的已应用备份；也可指定：

```bash
sudo warp-xray uninstall --plan /var/lib/warp-xray/plan-实际编号
```

显示原配置和备份位置后，需要输入 `UNINSTALL` 确认。顺序为：

1. 检查原备份及候选配置哈希、当前 config、实际代理服务和原配置语法。
2. 将卸载前 config、原计划、相关服务与源文件备份到 `/var/backups/warp-xray/时间编号/`。
3. 恢复原始 config 并重启代理服务；原配置无法启动时换回分流配置，停止卸载，不删除 WARP。
4. 原生模式清理能识别的旧透明代理规则（可离线进行，不要求 WARP 此时连通）。
5. 停用并移除健康检查，断开并停用 WARP，用 APT purge 移除 `cloudflare-warp`。
6. 删除固定的 WARP 源/密钥、本地 WARP 注册/配置/日志目录、工具命令、工具版本及活动状态目录。

**保留 Xray / V2Ray、共享依赖、卸载归档和系统 journal。** 不执行 autoremove，不重启服务器。旧 redsocks 可能被其他服务使用，不会全局结束或卸载；这也不是清除一切历史痕迹的功能。

没有可验证的备份、备份损坏、当前 config 有后续修改、另一个已跟踪配置仍依赖 WARP、遇到未知旧规则或共享密钥等情况，会停止并给出提示，不盲目覆盖或卸载。面板/多文件导出模式没有可自动恢复的单文件计划，需先在面板恢复配置，不能用此功能绕过面板。

APT purge 等后续步骤失败时，原始 config 可能已恢复，但管理工具和计划仍保留，可修复错误后重试；卸载归档中的 `uninstall.json` 记录已完成阶段。完整卸载会影响这台服务器其他使用 WARP 的程序，执行前确认用途。

## 使用边界

- 仅处理通过 Xray / V2Ray 的流量，客户端原有连接参数通常不用改。
- 默认覆盖常见 Google/YouTube 域名，不保证全部产品和地区域名；可自定义清单。
- 匹配到的 UDP 会拒绝，不假设 WARP 本地 SOCKS 支持 UDP。浏览器通常可回退 TCP，需要 UDP 的应用可能失败。
- 不关闭 IPv6，不添加黑洞路由；完整双栈能力需实际检测。
- 纯 IP、ECH 或无法嗅探的请求可能漏匹配。Google 出口地区、验证码与可用性不作保证。
- 不擅自清空共享防火墙，不卸载可能被其他应用使用的 redsocks；持久化旧规则需另行检查。
- 有面板时必须通过面板保存出站/路由，避免面板覆盖文件。
- 仓库的自动化测试不等于真实 VPS 验证；首次部署请保留 SSH，并从客户端测试业务。

[完整操作与迁移说明](GUIDE.zh-CN.md) · [验证范围](VALIDATION.txt)
