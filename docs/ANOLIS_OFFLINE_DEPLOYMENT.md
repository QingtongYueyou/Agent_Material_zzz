# 材料智能分析系统：Anolis 内网部署与运维操作说明

本文根据本次实际部署过程整理，适用于 Windows 本地电脑向 Anolis OS 8.8 x86_64 内网服务器部署 Agent Material。包含离线 Python 环境准备、网站和 API 开放、服务自启及排障。

## 1. 部署信息与当前状态

| 项目 | 本次使用的值 |
| --- | --- |
| 服务器系统 | Anolis OS 8.8，x86_64 |
| 服务器 IP | `172.31.67.15` |
| 项目目录 | `/opt/agent-material/deploy-package` |
| Miniconda 目录 | `/opt/miniconda3` |
| Conda 环境名 | `viz-agent` |
| Python | 本次验证为 3.11.16 |
| 网页及 API 地址 | `http://172.31.67.15` |
| API 文档 | `http://172.31.67.15/docs` |
| OpenAPI 定义 | `http://172.31.67.15/openapi.json` |

运行架构：

```text
浏览器 / 第三方调用方
          |
          v
Nginx：TCP 80
  ├── /                 React 前端静态文件
  ├── /api/、/health    主 API：127.0.0.1:8080
  ├── /docs 等          主 API 的接口文档
  ├── /static/          主 API 的静态资源
  └── /viewer/          3DGS：127.0.0.1:8090

主 API ──内部调用──> http://127.0.0.1:8090/mcp
主 API ──按需调用──> 大模型、Materials Project、外部 MCP
```

`api.main:app` 同时为项目网页和第三方应用提供 API，无需为了对外调用再启动一个同样的业务后端。

本次已验证：网页、跨机器 API 访问、两个后端健康检查、3DGS 渲染会话创建。3DGS 模型在浏览器中的显示和交互仍需人工验收。

本次尚未解决：服务器无法解析所需公网域名；绕过 DNS 连接测试中的两个 DeepSeek 公网 IP，TCP 443 仍超时。因此自然语言调用目前失败。该问题独立于开机自启配置。

systemd 配置已完成语法检查。最终是否成功托管以及是否开机启用，以第 8 节的 `is-active`、`is-enabled` 结果为准；实际整机重启后的验收按第 9 节进行。

## 2. 命令执行位置与准备事项

- **Windows PowerShell**：上传、下载、本地 Docker 操作和跨机器 API 测试。
- **Docker 容器终端**：联网准备 Linux Python 环境及依赖包。
- **服务器终端**：解压项目、安装离线环境、配置 Nginx 和 systemd。

本次使用 `root` 部署，以下服务器命令按该账号编写。所有项目 Python 命令使用 `conda run -n viz-agent ...`。

准备文件：

```text
C:\Users\wyfz\Desktop\deploy-package(2).zip
C:\Users\wyfz\Downloads\Miniconda3-latest-Linux-x86_64.sh
```

部署包必须包含主后端、3DGS 后端、运行时配置目录 `docs/server_json/`、两个前端的 `dist` 和需要展示的模型资产。不要把本地 `.env` 中的真实密钥放入可公开分发的部署包。

部署包文件名中的括号需要使用引号。更新版本时不要直接将新包覆盖解压到旧目录，以免混入旧代码或覆盖配置和用户数据。

## 3. 检查服务器和内网软件源

在服务器执行：

```bash
cat /etc/os-release
uname -m
command -v conda
cat /etc/resolv.conf
ip route
nmcli device show | grep -E 'GENERAL.DEVICE|IP4.GATEWAY|IP4.DNS'
```

本次网络连接提供的 DNS 为 `172.31.152.135`、`172.31.152.136`。原 `/etc/resolv.conf` 使用公共 DNS，导致内部软件源也无法解析。

只有确认当前服务器由网络管理员提供这两个 DNS 时，才按以下方式临时修复；其他服务器使用其实际 DNS：

```bash
cp -p /etc/resolv.conf "/etc/resolv.conf.bak.$(date +%Y%m%d-%H%M%S)"

cat > /etc/resolv.conf <<'EOF'
nameserver 172.31.152.135
nameserver 172.31.152.136
options timeout:2 attempts:2
EOF

dnf makecache --refresh
```

本次 `dnf makecache --refresh` 成功，确认内网软件源可用。直接请求软件源目录出现 404，并不代表 RPM 包索引失效。

该 DNS 修改是临时配置，可能被网络管理服务覆盖。应由管理员按本机 NetworkManager/DHCP 配置持久化，并在重启后复查。不要为持久化 DNS 而直接重启远程网络连接。

安装系统工具：

```bash
dnf install -y curl ca-certificates tar gzip xz unzip nginx
```

## 4. 上传项目和安装 Miniconda

### 4.1 本地上传项目

Windows PowerShell：

```powershell
scp "$env:USERPROFILE\Desktop\deploy-package(2).zip" root@172.31.67.15:/root/
```

服务器上的文件为 `/root/deploy-package(2).zip`。

首次解压：

```bash
unzip -l "/root/deploy-package(2).zip" | head -n 25
mkdir -p /opt/agent-material
unzip "/root/deploy-package(2).zip" -d /opt/agent-material
find /opt/agent-material -maxdepth 3 -name requirements.txt
```

本次压缩包带 `deploy-package/` 顶层目录，所以项目根目录是：

```bash
cd /opt/agent-material/deploy-package
```

如果解压提示覆盖已有文件，先停止并确认版本及数据备份。

上传错版本时，只删除指定压缩包：

```bash
rm -i "/root/deploy-package(2).zip"
```

这不会删除已经解压的项目目录。

### 4.2 下载并上传 Linux Miniconda 安装包

Windows PowerShell：

```powershell
curl.exe -fL "https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-x86_64.sh" -o "$env:USERPROFILE\Downloads\Miniconda3-latest-Linux-x86_64.sh"

scp "$env:USERPROFILE\Downloads\Miniconda3-latest-Linux-x86_64.sh" root@172.31.67.15:/root/
```

安装包是 Linux x86_64 版本，不是 Windows 版本。

服务器首次安装：

```bash
bash /root/Miniconda3-latest-Linux-x86_64.sh -b -p /opt/miniconda3
export PATH="/opt/miniconda3/bin:$PATH"
conda --version

printf '%s\n' 'export PATH="/opt/miniconda3/bin:$PATH"' \
  > /etc/profile.d/agent-material-conda.sh
```

已有 `/opt/miniconda3` 时跳过首次安装，不重复覆盖。本次安装成功，并验证 `conda 26.7.1`。

## 5. 在本地 Docker 中准备离线环境

Windows 的 Conda 环境不能直接复制到 Linux。这里使用 Rocky Linux 8 x86_64 容器，以接近 Anolis 8 的系统基础环境。

### 5.1 启动 Docker

Windows PowerShell：

```powershell
docker desktop start
docker info --format '{{.OSType}}'
```

应输出 `linux`。本次使用的镜像实际为 Rocky Linux 8.10：

```powershell
docker run --rm --platform linux/amd64 rockylinux/rockylinux:8 cat /etc/os-release
```

### 5.2 准备文件并创建容器

```powershell
$offlineDir = "$env:USERPROFILE\Desktop\agent-offline"
New-Item -ItemType Directory -Force -Path $offlineDir
Copy-Item "$env:USERPROFILE\Desktop\deploy-package(2).zip" "$offlineDir\project.zip"
Copy-Item "$env:USERPROFILE\Downloads\Miniconda3-latest-Linux-x86_64.sh" "$offlineDir\miniconda.sh"

docker run -it --name agent-offline-builder --platform linux/amd64 --mount "type=bind,source=$offlineDir,target=/work" rockylinux/rockylinux:8 bash
```

`/work` 对应 Windows 桌面的 `agent-offline` 目录。容器名称已存在时不要重复创建：停止的容器使用 `docker start -ai agent-offline-builder`，运行中的容器使用 `docker exec -it agent-offline-builder bash` 进入。

### 5.3 容器内安装环境和依赖

以下在容器执行。已有工具、Miniconda 或环境时跳过对应首次安装步骤。

```bash
dnf install -y unzip ca-certificates tar gzip
bash /work/miniconda.sh -b -p /opt/miniconda3
export PATH="/opt/miniconda3/bin:$PATH"

unzip -p /work/project.zip deploy-package/requirements.txt > /work/requirements.txt
cat /work/requirements.txt
```

务必确认依赖清单非空，包含 `fastapi`、`agno`、`pymatgen` 等，再继续：

```bash
conda create -n viz-agent \
  --override-channels -c conda-forge \
  python=3.11 pip conda-pack -y

conda run --no-capture-output -n viz-agent \
  python -m pip install -r /work/requirements.txt

conda run -n viz-agent python -m pip check

conda run -n viz-agent python -c "import fastapi, uvicorn, agno, pandas; from pymatgen.core import Structure; from mp_api.client import MPRester; print('依赖导入成功')"
```

依赖安装需要容器联网。预期检查结果为 `No broken requirements found.` 和 `依赖导入成功`。

只有基础环境时，`pip check` 也可能通过，因此必须确认安装命令成功并完成导入检查。项目依赖未完全锁定，重新打包可能得到不同版本；可保存本次解析后的版本供追溯：

```bash
conda run -n viz-agent python -m pip freeze > /work/requirements-resolved.txt
```

### 5.4 打包并上传

容器中执行：

```bash
conda run --no-capture-output -n viz-agent \
  conda-pack -n viz-agent -o /work/viz-agent-linux.tar.gz

ls -lh /work/viz-agent-linux.tar.gz
exit
```

重新生成同名包时，确认之前的包可以替换，再在 `conda-pack` 命令末尾添加 `--force`。

Windows PowerShell 上传：

```powershell
scp "$env:USERPROFILE\Desktop\agent-offline\viz-agent-linux.tar.gz" root@172.31.67.15:/root/
```

## 6. 安装服务器离线环境并配置项目

### 6.1 解压环境

服务器先检查目标目录：

```bash
ls -ld /opt/miniconda3/envs/viz-agent
```

只有目录不存在时，进行首次安装：

```bash
mkdir -p /opt/miniconda3/envs/viz-agent
tar -xzf /root/viz-agent-linux.tar.gz -C /opt/miniconda3/envs/viz-agent
export PATH="/opt/miniconda3/bin:$PATH"

conda run -n viz-agent conda-unpack
conda run -n viz-agent python --version
conda run -n viz-agent python -m pip check
conda run -n viz-agent python -c "import fastapi, uvicorn, agno, pandas; from pymatgen.core import Structure; from mp_api.client import MPRester; print('服务器依赖导入成功')"
```

目录已存在时不要覆盖解压。解压后执行 `conda-unpack` 修复环境路径，并通过目标服务器上的检查确认兼容性。

### 6.2 编辑 `.env`

```bash
cd /opt/agent-material/deploy-package
touch .env
chmod 600 .env
vi .env
```

也可通过 VS Code Remote-SSH 编辑该文件。`vi` 中按 `i` 输入，完成后按 `Esc`，输入 `:wq` 并回车。

配置示例中的占位值必须替换；已有文件合并修改，不覆盖现有密钥：

```dotenv
APP_ENV=production
CORS_ALLOWED_ORIGINS=http://172.31.67.15

LLM_PROVIDER=deepseek
DEEPSEEK_API_KEY=填写新的实际密钥
DEEPSEEK_API_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL_ID=填写已验证可用的模型ID
MP_API_KEY=填写实际Materials_Project密钥

MCP_ENABLED=true
MCP_SERVER_URL=http://219.232.220.140/view_mcp/mcp
MCP_API_KEY=填写该外部服务实际要求的密钥
MCP_TOOL_GATEWAY_ENABLED=true

THREEDGS_MCP_ENABLED=true
THREEDGS_MCP_SERVER_URL=http://127.0.0.1:8090/mcp
THREEDGS_PUBLIC_BASE_URL=http://172.31.67.15
THREEDGS_MCP_API_KEY=填写随机生成的服务密钥

SPARK_AUTO_INGEST=false
```

`MCP_SERVER_URL` 是项目已有旧版渲染接口的配置，实际部署按服务方地址调整；不使用该接口时不必为它准备额外服务。各可视化工具的外部服务配置还需在 `docs/server_json/*.json` 中核对，这些 JSON 不会自动从 `.env` 替换密钥。

生成 3DGS 服务密钥：

```bash
openssl rand -hex 32
```

两个后端共用 `.env`。`THREEDGS_MCP_SERVER_URL` 是内部通信地址，`THREEDGS_PUBLIC_BASE_URL` 是调用方浏览器访问的地址，不要混淆。

模型配置使用本地已验证可用的 provider、模型 ID 和密钥。若使用 MiniMax，切换 `LLM_PROVIDER=minimax` 并填写对应 `MINIMAX_API_KEY`、`MINIMAX_API_BASE_URL`、`MINIMAX_MODEL_ID`。公网不可达时，合法密钥也不能解决网络错误。曾经发送到聊天或公开位置的真实密钥应轮换。

检查有效配置，命令不输出密钥：

```bash
conda run -n viz-agent python -c "from config import settings as s; print('APP_ENV:', s.APP_ENV); print('CORS:', s.CORS_ALLOWED_ORIGINS); print('内部地址:', s.THREEDGS_MCP_SERVER_URL); print('公开地址:', s.THREEDGS_PUBLIC_BASE_URL); print('3DGS密钥已配置:', bool(s.THREEDGS_MCP_API_KEY)); print('自动资产转换:', s.SPARK_AUTO_INGEST)"
```

应为 production、正确的站点来源、内部 8090 地址、公开站点地址、密钥已配置 True、自动转换 False。

### 6.3 前端和模型资产

本次部署包已经包含两个构建产物：

```bash
ls -l frontend/dist/index.html services/three_dgs_mcp/viewer/dist/index.html
```

因此服务器不需要 Node.js 进程。当前静态包的 API 地址仍需通过浏览器实际请求验证；如需重建，在本地使用项目要求的 Node.js 24.x。

主前端的 `frontend/.env.production`：

```dotenv
VITE_API_BASE_URL=
VITE_3DGS_RENDER_MODE=mcp
```

在本地项目根目录构建：

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
npm --prefix services/three_dgs_mcp/viewer ci
npm --prefix services/three_dgs_mcp/viewer run build
```

上传两份新 `dist` 后再验收。修改前端环境变量需要重新构建；修改后端 `.env` 需要重启服务。

本次部署包中实际包含 `mp-3442_CaTiO3` 的 source、manifest、RAD 和 RADC 分片。旧 `_pipeline` 状态可能记录其他本地历史模型；不能仅凭历史统计认定那些资产已部署。

## 7. 配置网页和 API 入口

### 7.1 静态目录权限

服务器执行，仅调整前端静态目录和上级目录：

```bash
chmod a+x /opt /opt/agent-material /opt/agent-material/deploy-package
chmod a+x /opt/agent-material/deploy-package/frontend
chmod -R a+rX /opt/agent-material/deploy-package/frontend/dist
```

不要对整个项目执行放宽权限的递归命令，`.env` 继续保持 600。3DGS viewer 文件由其后端进程读取。

### 7.2 Nginx 配置

备份现有同名配置：

```bash
if [ -f /etc/nginx/conf.d/agent-material.conf ]; then
    cp -p /etc/nginx/conf.d/agent-material.conf \
      "/etc/nginx/conf.d/agent-material.conf.bak.$(date +%Y%m%d-%H%M%S)"
fi
```

写入配置：

```bash
cat > /etc/nginx/conf.d/agent-material.conf <<'EOF'
server {
    listen 80;
    server_name 172.31.67.15;
    root /opt/agent-material/deploy-package/frontend/dist;
    index index.html;
    client_max_body_size 110m;
    proxy_read_timeout 300s;

    location /api/ {
        proxy_pass http://127.0.0.1:8080;
        proxy_buffering off;
    }
    location = /health { proxy_pass http://127.0.0.1:8080; }
    location = /docs { proxy_pass http://127.0.0.1:8080; }
    location = /openapi.json { proxy_pass http://127.0.0.1:8080; }
    location = /redoc { proxy_pass http://127.0.0.1:8080; }

    location ^~ /static/uploads/ { return 404; }
    location ^~ /static/file_introspection_cache/ { return 404; }
    location ^~ /static/splat_files/_pipeline/ { return 404; }
    location /static/ { proxy_pass http://127.0.0.1:8080; }
    location /viewer/ { proxy_pass http://127.0.0.1:8090; }
    location / { try_files $uri $uri/ /index.html; }
}
EOF

nginx -t
```

检查成功后：

```bash
systemctl enable --now nginx
systemctl reload nginx
```

服务器防火墙和云安全组需允许调用方所在网络访问 TCP 80。8080、8090 只监听回环地址，通过 Nginx 转发。

### 7.3 CORS 和调用方地址

第三方后端通过 HTTP 调用不受浏览器 CORS 限制。如果第三方网页直接请求 API，将它的实际来源加入 `CORS_ALLOWED_ORIGINS`，逗号分隔，例如：

```dotenv
CORS_ALLOWED_ORIGINS=http://172.31.67.15,http://第三方站点地址:端口
```

修改后重启后端。CORS 是浏览器访问规则，不是调用方鉴权。当前主 API 没有统一 API Key 校验，3DGS 密钥保护的是内部 3DGS 接口；需要调用方身份管理时应另行配置 API 网关或主 API 鉴权。

## 8. 配置后端开机启动和自动重启

首次创建以下服务文件；已有同名文件时先备份，再合并或替换配置。后端自己读取项目 `.env`，不需要把真实密钥写进 service 文件。

### 8.1 主 API

```bash
cat > /etc/systemd/system/agent-material-api.service <<'EOF'
[Unit]
Description=Agent Material API
Wants=network-online.target agent-material-3dgs.service
After=network-online.target agent-material-3dgs.service
StartLimitIntervalSec=0

[Service]
Type=simple
User=root
WorkingDirectory=/opt/agent-material/deploy-package
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/miniconda3/bin/conda run --no-capture-output -n viz-agent python -m uvicorn api.main:app --host 127.0.0.1 --port 8080 --workers 1
Restart=always
RestartSec=5
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
EOF
```

### 8.2 3DGS

```bash
cat > /etc/systemd/system/agent-material-3dgs.service <<'EOF'
[Unit]
Description=Agent Material 3DGS
Wants=network-online.target
After=network-online.target
StartLimitIntervalSec=0

[Service]
Type=simple
User=root
WorkingDirectory=/opt/agent-material/deploy-package
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/miniconda3/bin/conda run --no-capture-output -n viz-agent python -m uvicorn services.three_dgs_mcp.server:app --host 127.0.0.1 --port 8090 --workers 1
Restart=always
RestartSec=5
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
EOF
```

### 8.3 Nginx 异常重启

```bash
mkdir -p /etc/systemd/system/nginx.service.d
cat > /etc/systemd/system/nginx.service.d/agent-material-restart.conf <<'EOF'
[Service]
Restart=on-failure
RestartSec=5
EOF
```

两个后端退出后等待 5 秒自动重启，Nginx 异常退出后自动重启。主动 `systemctl stop` 会保持停止。`After` 仅控制启动顺序，不代表 3DGS 健康接口已经就绪；启动后仍需检查健康状态。

### 8.4 从旧 nohup 进程切换

```bash
systemd-analyze verify \
  /etc/systemd/system/agent-material-api.service \
  /etc/systemd/system/agent-material-3dgs.service
systemctl daemon-reload
ss -lntp | grep -E ':(8080|8090)\b'
```

仅首次切换时，检查占用端口的进程，确认是之前 nohup 启动的两个项目后端，然后用当前输出中的 PID 停止它们。以下占位值必须替换，不能复用历史 PID：

```bash
ps -p API进程编号,3DGS进程编号 -o pid,args
kill -TERM API进程编号 3DGS进程编号
```

等待几秒，再检查端口。端口释放后启用服务：

```bash
ss -lntp | grep -E ':(8080|8090)\b'

systemctl enable --now agent-material-3dgs.service
systemctl enable --now agent-material-api.service
systemctl enable --now nginx.service
```

已经由 systemd 托管时，使用第 11 节的管理命令，不再手动 kill 或运行 nohup。

### 8.5 检查托管状态

```bash
systemctl is-enabled agent-material-api agent-material-3dgs nginx
systemctl is-active agent-material-api agent-material-3dgs nginx
```

预期分别为三个 `enabled`、三个 `active`。再检查：

```bash
curl -f --max-time 10 http://127.0.0.1:8090/health
curl -f --max-time 10 http://172.31.67.15/health
```

3DGS 应返回 `ok: true`、公开站点地址和 `auth_required: true`；主 API 应返回 `ok: true`、自动转换 disabled 和内部 8090 MCP 地址。

精简查看主 API 状态：

```bash
conda run -n viz-agent python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=10)); print('健康状态:', d['ok']); print('3DGS内部地址:', d['3dgs_mcp']['server_url'])"
```

不要用 `curl | conda run ... json.load(sys.stdin)` 检查；本次该方式出现 Python 收到空输入的问题。

## 9. 验收与重启后的确认

### 9.1 网页及 API 入口

服务器：

```bash
curl -I --max-time 10 http://172.31.67.15/
curl -f --max-time 10 http://172.31.67.15/api/visualizations/capabilities
curl -I --max-time 10 http://172.31.67.15/openapi.json
```

Windows PowerShell：

```powershell
Invoke-RestMethod "http://172.31.67.15/api/visualizations/capabilities"
```

本次以上检查通过。能力列表中的 `enabled: true` 仅表示配置启用，不证明对应下游服务调用成功。

### 9.2 3DGS 实际请求

Windows PowerShell：

```powershell
$body = @{
    intent = "3dgs"
    input_type = "asset"
    filename = "mp-3442_CaTiO3.ply"
    quality = "balanced"
    render_profile = "performance"
} | ConvertTo-Json

$renderResult = Invoke-RestMethod `
    -Uri "http://172.31.67.15/api/visualizations/render" `
    -Method Post `
    -ContentType "application/json" `
    -Body $body `
    -TimeoutSec 180

$renderResult | ConvertTo-Json -Depth 10
Start-Process $renderResult.render_url
```

预期 `ok: true`，返回站点下的 `render_url`。本次会话创建成功；打开页面后还需确认模型显示、旋转、缩放和分片加载。URL 默认有效期 600 秒，过期后重新生成，不保留本文或日志中的旧临时链接。

### 9.3 自然语言实际请求

```powershell
$body = @{
    query = "查询 mp-149 的晶体结构"
    file_ids = @()
} | ConvertTo-Json

$chatResult = Invoke-RestMethod `
    -Uri "http://172.31.67.15/api/chat" `
    -Method Post `
    -ContentType "application/json; charset=utf-8" `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) `
    -TimeoutSec 180

$chatResult | ConvertTo-Json -Depth 20
```

本次请求失败于大模型域名解析，属于已知网络阻塞。HTTP 200 不代表任务完成；检查 `events` 中的错误事件、失败的 `step_end`，以及 `final.step_results` 的 failed 状态。Windows PowerShell 中文乱码可能是响应解码问题，应结合服务器日志查看；它与服务器网络错误分别处理。

### 9.4 计划内整机重启验收

开机启动的最终验收应安排在允许中断服务时进行。确认没有其他任务受影响后，手动执行服务器重启：

```bash
systemctl reboot
```

SSH 将断开。服务器恢复后重新连接，执行第 8.5 节状态检查、第 9.1 节入口检查，并复查 `/etc/resolv.conf`。本文不将一次健康检查成功视为已完成整机重启验收。

## 10. 第三方 API 接入

调用方应能访问服务器所在内网或 VPN。接口以 `http://172.31.67.15` 为基础地址：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/health` | 服务健康检查 |
| GET | `/api/visualizations/capabilities` | 能力列表 |
| POST | `/api/files/upload` | multipart/form-data 上传，字段为 file |
| POST | `/api/chat` | 自然语言同步执行 |
| POST | `/api/chat/stream` | SSE 流式执行 |
| POST | `/api/visualizations/render` | 指定能力执行 |

有文件时：上传得到 `file_id`，再将其传入 chat 的 `file_ids`。无文件时直接传问题。

上传示例，调用方有 curl 时执行，并替换实际文件路径：

```bash
curl -f -X POST http://172.31.67.15/api/files/upload -F "file=@sample.dat"
```

同步请求体：

```json
{
  "query": "这是 DOS 态密度数据，请生成交互式 DOS 图。",
  "file_ids": ["填写上传返回的file_id"]
}
```

重点读取 `final.answer`、`final.artifacts` 和其中的 `render_url`。指定渲染接口直接返回渲染结果，不使用 chat 的 `final` 包装。返回的相对可视化路径应相对于服务基础地址解析，临时链接过期后重新请求。

完整协议见 [API 接入说明](API_INTEGRATION.md)。在线 Swagger 页面使用的外部前端资源也可能受调用方网络限制；页面打不开但 `/openapi.json` 正常时，可以用 OpenAPI 文件在其他工具中调试。

## 11. 日常运维

| 操作 | 命令 |
| --- | --- |
| 查看服务状态 | `systemctl status agent-material-api agent-material-3dgs nginx --no-pager` |
| 重启两个后端 | `systemctl restart agent-material-3dgs agent-material-api` |
| 仅重启主 API | `systemctl restart agent-material-api` |
| 停止两个后端 | `systemctl stop agent-material-api agent-material-3dgs` |
| 启动两个后端 | `systemctl start agent-material-3dgs agent-material-api` |
| 后端最近日志 | `journalctl -u agent-material-api -u agent-material-3dgs -n 100 --no-pager` |
| 后端实时日志 | `journalctl -u agent-material-api -u agent-material-3dgs -f` |
| 本次开机日志 | `journalctl -b -u agent-material-api -u agent-material-3dgs --no-pager` |
| Nginx 错误日志 | `tail -n 50 /var/log/nginx/error.log` |
| 查看服务配置 | `systemctl cat agent-material-api agent-material-3dgs nginx` |

修改 `.env` 后重启两个后端；修改 service 文件后先 `systemctl daemon-reload` 再重启相关服务；修改 Nginx 配置后先 `nginx -t`，通过后 `systemctl reload nginx`。

关闭 VS Code 或 SSH 不会停止 systemd 托管的服务。systemd 后端日志在 journal 中；旧 `logs/api.log`、`logs/3dgs.log` 属于之前的 nohup 运行记录，不再作为当前服务日志依据。

服务反复重启时查看日志和端口，不重复手动启动进程。本文禁用了两个后端的启动频率限制，所以持续失败会每 5 秒重试；修复期间可用 `systemctl stop` 停止重试。

## 12. 常见问题与网络测试

### 12.1 端口占用

出现 `address already in use`：

```bash
ss -lntp | grep -E ':(8080|8090)\b'
systemctl status agent-material-api agent-material-3dgs --no-pager
```

确认占用者是否是旧 nohup 进程。只停止确认属于本项目的旧进程，不使用范围宽泛的 Python 进程终止命令。

### 12.2 403、502 或访问超时

```bash
nginx -t
tail -n 50 /var/log/nginx/error.log
getenforce
systemctl is-active agent-material-api agent-material-3dgs nginx
```

- 403：检查前端文件权限、上级目录遍历权限和 SELinux 文件上下文。
- 502：检查后端是否运行、端口是否正确及 SELinux 对代理连接的限制。
- 服务器 curl 成功，Windows 超时：检查 TCP 80 防火墙、云安全组、VPN 和客户端路由。

如 SELinux 为 Enforcing，结合审计日志确认阻止原因，再设置所需文件上下文或网络访问策略；不通过全局关闭 SELinux 来掩盖问题。

### 12.3 公网域名解析失败

服务器测试：

```bash
getent ahostsv4 api.deepseek.com
getent ahostsv4 api.materialsproject.org
curl -Iv --connect-timeout 10 --max-time 20 https://api.deepseek.com
```

`Could not resolve host` 表示未完成 DNS 解析。内网软件源可用不代表具有公网出口。

Windows 获取公网 IP：

```powershell
Resolve-DnsName api.deepseek.com -Type A -Server 223.5.5.5 -DnsOnly
```

本次曾返回 `198.18.1.36`，该地址不是可用于服务器直连测试的公网地址，疑似代理 Fake IP。暂时关闭本地代理 TUN 模式并清缓存后重新查：

```powershell
Clear-DnsClientCache
Resolve-DnsName api.deepseek.com -Type A -Server 223.5.5.5 -DnsOnly
```

取得当时有效的公网 IPv4 后，在服务器替换下面的占位值：

```bash
curl -Iv --connect-timeout 10 --max-time 20 \
  --noproxy '*' \
  --resolve "api.deepseek.com:443:实际公网IPv4" \
  https://api.deepseek.com
```

该方式保留 HTTPS 域名及证书校验，只绕过 DNS，不需要 API 密钥。

| 结果 | 判断 |
| --- | --- |
| 收到 HTTP 状态码，包括 401/403/404 | 收到对端或网络中间设备的响应，进一步检查权限和响应内容 |
| TCP 连接超时 | 可能存在公网出口、路由或防火墙限制 |
| 证书验证错误 | 检查证书、系统时间和网络代理 |

本次两个公网 IP 的 TCP 443 测试都超时，确认问题不只涉及 DNS；不能据此推断所有公网地址均被禁止。不要把 CDN IP 固定写入 hosts 或业务配置，它们可能变化。

### 12.4 有管理员提供的 HTTP 出网代理时

在 `.env` 添加实际代理地址：

```dotenv
HTTP_PROXY=http://代理地址:端口
HTTPS_PROXY=http://代理地址:端口
NO_PROXY=localhost,127.0.0.1,172.31.67.15
```

`HTTPS_PROXY` 指代理用于 HTTPS 请求，常见 HTTP CONNECT 代理仍使用 `http://` 协议，按管理员实际信息填写。其他需直连的内网 MCP 地址也加入 NO_PROXY，并分别验证所用客户端的代理行为。

重启后端并重测真实材料查询。其他可选方案是管理员开通所需 DNS/NAT/出站访问，或提供兼容的内网大模型接口。仅替换密钥不能解决网络超时。

## 13. 更新、备份与回退

更新前保存现有代码版本、两个前端构建产物及 Python 环境包，并备份 `.env`、运行时 MCP JSON、模型资产、用户上传文件和需要保留的会话/指标数据。含密钥的备份保持受限权限。

建议将新包解压到独立暂存目录，比较改动后安排短时维护窗口：

1. 检查新依赖和前端是否需要重建，必要时准备新的 Linux 离线环境包。
2. 停止两个后端，替换已确认的代码和静态构建文件，保留实际配置与用户数据。
3. 如果环境依赖更新，不在运行中的环境上直接覆盖解压；先准备并验证新环境，再切换服务。
4. 调整了部署路径或启动环境时修改 service，执行 daemon-reload。
5. 启动并检查服务状态、健康接口、跨机器请求、3DGS 和材料查询。
6. 若失败，恢复备份代码、环境和匹配的配置，再启动服务验收。

## 14. 完成检查清单

- [ ] 项目路径正确，部署版本已确认。
- [ ] viz-agent 的 Python 版本、依赖一致性和导入检查通过。
- [ ] `.env` 已配置，权限为 600，服务密钥使用随机值。
- [ ] 内部 3DGS 地址为回环地址，公开地址为调用方可达站点。
- [ ] 两个前端构建产物和目标模型资产完整。
- [ ] Nginx 配置检查通过，网页及 OpenAPI 返回正常。
- [ ] 两个后端及 Nginx 为 enabled、active。
- [ ] 两个后端健康接口正常，Windows 能调用能力接口。
- [ ] 3DGS 会话创建成功，浏览器模型交互正常。
- [ ] 大模型、Materials Project、实际所需外部 MCP 通路及业务调用通过。
- [ ] 计划内整机重启后，服务、DNS、网页和 API 再次验证通过。

## 15. 参考资料

- [项目 API 接入说明](API_INTEGRATION.md)
- [项目通用部署说明](SERVER_DEPLOYMENT.md)
- [Spark 资产管线说明](SPARK_ASSET_PIPELINE.md)
- [Conda-pack 官方说明](https://conda.github.io/conda-pack/)
- [Rocky Linux 官方容器镜像](https://hub.docker.com/r/rockylinux/rockylinux)
- [Nginx 官方入门说明](https://nginx.org/en/docs/beginners_guide.html)
- [systemd 服务配置说明](https://github.com/systemd/systemd/blob/main/man/systemd.service.xml)
- [RHEL 8 DNS 配置说明](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/8/html/configuring_and_managing_networking/manually-configuring-the-etc-resolv-conf-file_configuring-and-managing-networking)

整理日期：2026-09-28。本文记录已验证事实，并将网络限制和未完成的实际重启验收单独列出。
