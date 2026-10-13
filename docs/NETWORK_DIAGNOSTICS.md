# 材料系统网络诊断脚本

脚本位置：`tools/diagnose_network.py`。它只读取网络配置和发起测试请求，不修改 DNS、路由、服务或项目配置，不读取 `.env`，不提交 API 密钥，也不发起付费模型请求。

## 1. 上传服务器

Windows PowerShell 执行：

```powershell
scp "D:\wyfzzz\PyCharm\MyProjects\Agent_Material\mytest\Agent\tools\diagnose_network.py" root@172.31.67.15:/opt/agent-material/deploy-package/tools/
```

## 2. 基本检查

服务器执行：

```bash
cd /opt/agent-material/deploy-package
conda run --no-capture-output -n viz-agent python tools/diagnose_network.py
```

需要 Python 标准库和系统已有的 curl，无需安装额外依赖。单项 DNS/TCP/连接超时默认8秒，整体运行可能需要几分钟。

检查本机两个健康接口、已知内网软件源，以及 DeepSeek、Materials Project、Anaconda 的系统 DNS 和 HTTPS。DNS 返回真实公网 IP 时，补充对最多两个 IP 的 TCP 443 和绕过 DNS 的 HTTPS 测试。收到 HTTP 401/403/404 也证明已收到 HTTP 响应，但不代表 API 密钥或业务可用。

默认请求明确绕过代理；如果当前进程配置了代理环境变量，还会另外测试按该环境发起的请求。脚本不自动读取项目 `.env` 中的代理设置。报告只记录代理变量是否存在，不记录其值。

## 3. 绕过服务器 DNS 的检查

系统 DNS 失败时，仅凭域名请求不能证明公网 TCP 不通。需要从能联网的电脑获取最近解析得到的真实 IP。

Windows PowerShell：

```powershell
Resolve-DnsName api.deepseek.com -Type A -Server 223.5.5.5 -DnsOnly
```

若返回 `198.18.*` 或 `198.19.*`，疑似本地代理 Fake IP，暂时关闭 TUN 模式，清缓存后重查。脚本拒绝把这些地址以及私网地址作为公网直连测试输入。

将下例占位值替换成刚获取的两个真实 IPv4，在服务器执行：

```bash
conda run --no-capture-output -n viz-agent python tools/diagnose_network.py \
  --resolve api.deepseek.com=第一个真实公网IP \
  --resolve api.deepseek.com=第二个真实公网IP
```

不能原样执行含中文占位值的命令。此前会话中的 CDN IP 不保证持续有效，不要把它们当作固定配置。Materials Project 和 Anaconda 同样支持重复传入 `--resolve 域名=真实公网IPv4`。

## 4. 报告与判断

报告默认保存到当前目录的 `network-reports/`，同时生成带 UTC 时间戳的 `.txt` 和 `.json`。查看报告：

```bash
ls -lt network-reports/
```

| 证据组合 | 支持的判断 |
| --- | --- |
| 内网请求有 HTTP 响应，公网 DNS 失败 | 内网路径可达，公网域名解析失败；公网出口尚未证明 |
| 绕过 DNS 后，真实公网 IP 的 TCP 443 仍失败 | 问题不只涉及 DNS，需要检查出口、路由、防火墙或目标侧限制 |
| TCP 成功，HTTPS 失败 | 进一步检查 TLS、证书、中间设备和具体错误 |
| 直连失败，环境代理请求有 HTTP 响应 | 该代理可能提供可用访问通道，仍需真实业务验证 |
| 直连有 HTTP 响应 | 对所测路径有 HTTP 连通性，权限及模型调用另测 |

将报告提供给网络管理员即可作为定位证据。结论仅覆盖本次时间和目标；无法仅由这些请求证明所有公网均被禁止，也无法确定安全组、本机防火墙、NAT、网关或远端哪一层造成阻断。

报告包含服务器名、内网地址及 DNS/路由信息，适合发送给负责该网络的管理员。文本报告末尾包含原始检查结果。

## 5. 自检及参数

离线逻辑自检，不访问网络或写报告：

```bash
conda run -n viz-agent python tools/diagnose_network.py --self-test
```

缩短检查时间或更改报告目录：

```bash
conda run --no-capture-output -n viz-agent python tools/diagnose_network.py \
  --timeout 5 --output-dir /root/network-reports
```

正常完成诊断返回0，即使网络不可达也如此；参数或依赖错误返回非零。根据报告内容判断网络，不把脚本退出码当作连通性结果。
