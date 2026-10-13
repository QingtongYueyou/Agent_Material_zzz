# Agent Material 部署教程

Agent Material 支持通过自然语言和上传文件完成材料查询、分析与交互式可视化，使用 FastAPI + React，并提供独立的 3DGS viewer 服务。

本教程适用于 **Ubuntu / Debian 单服务器部署**。按顺序执行即可；Python 环境名称和项目目录不限。

## 开始之前

准备以下内容：

- Python **3.11** 环境，已激活且可使用 `python`、`pip`。
- Node.js **24.x** 和 npm。
- 大模型 API Key、支持工具调用的模型 ID，以及 Materials Project API Key。
- 外部 MCP 服务的访问地址与密钥。
- 如需 3DGS 展示，准备项目对应的模型资产包。

确认环境：

```bash
python --version
node --version
npm --version
```

> 下文的命令均在同一个终端执行。重新登录后，需要重新进入 Python 环境和项目目录，并重新设置 `PROJECT_ROOT`、`SITE_HOST`。本教程使用 HTTP 内网部署，无需数据库、Redis 或 CUDA。

## 1. 准备项目目录

将项目文件上传或解压到服务器，进入包含 `requirements.txt` 的项目根目录。将下面的路径替换为实际目录：

```bash
cd /实际项目路径
```

安装系统工具：

```bash
sudo apt-get update
sudo apt-get install -y curl nginx nano
```

记录项目路径，并将下面的 IP 改为服务器真实 IP；也可以填写已经解析到服务器的域名：

```bash
PROJECT_ROOT="$(pwd)"
SITE_HOST="192.168.1.20"
```

## 2. 安装项目依赖

```bash
python -m pip install -r requirements.txt
python -m pip check

npm --prefix frontend ci
npm --prefix services/three_dgs_mcp/viewer ci
```

`pip check` 应显示 `No broken requirements found.`。Python 依赖在 `requirements.txt` 中，两个前端分别使用各自的 npm 锁文件。

## 3. 配置后端

首次部署执行以下命令创建 `.env`；已有配置时直接编辑，避免覆盖密钥：

```bash
cat > .env <<EOF
APP_ENV=production
CORS_ALLOWED_ORIGINS=http://${SITE_HOST}

LLM_PROVIDER=deepseek
DEEPSEEK_API_KEY=填写大模型API密钥
DEEPSEEK_API_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL_ID=填写实际可用且支持工具调用的模型ID
MP_API_KEY=填写Materials_Project_API密钥

MCP_TOOL_GATEWAY_ENABLED=true

THREEDGS_MCP_ENABLED=true
THREEDGS_MCP_SERVER_URL=http://127.0.0.1:8090/mcp
THREEDGS_MCP_API_KEY=填写自行设置的随机服务密钥
THREEDGS_PUBLIC_BASE_URL=http://${SITE_HOST}

SPARK_AUTO_INGEST=false
EOF

chmod 600 .env
nano .env
```

替换所有“填写……”占位值，在 nano 中按 `Ctrl+O`、回车保存，按 `Ctrl+X` 退出。

两个后端读取同一份 `.env`。`127.0.0.1:8090/mcp` 用于内部通信；公开地址必须使用浏览器能访问的服务器 IP 或域名。

外部 MCP 配置位于 `docs/server_json/`，例如编辑 DOS 服务：

```bash
nano docs/server_json/dos-mcp-server.json
```

将所需服务的 `url` 和 `headers` 改为服务方提供的值，**保留原服务名称和 JSON 结构**。其他需要使用的服务同样配置。`.env` 中的密钥不会自动替换这些 JSON 内的密钥。

> 如使用旧版 `/api/mcp/render` 接口，还需在 `.env` 设置 `MCP_SERVER_URL` 和 `MCP_API_KEY`。外部 MCP 服务独立运行，不会随本项目自动安装。

## 4. 准备 3DGS 资产

需要 3DGS 功能时，将交付的资产复制到下列位置，保持原目录结构：

```text
static/splat_files/
├── source/                  # 原始 Gaussian 模型
└── derived/<asset-id>/      # manifest、RAD 和所有 RADC 分片
```

这些大文件不随 Git 提交，项目不会自动把 CIF 训练成 3DGS 模型。上面的配置使用已有资产，不进行自动转换；自行构建资产请参阅 [Spark 资产管线](SPARK_ASSET_PIPELINE.md)。

暂不使用 3DGS 可以跳过资产复制，之后也跳过该功能的验收。

## 5. 构建前端

创建主前端配置，API 地址留空表示使用同一个站点：

```bash
cat > frontend/.env.production <<'EOF'
VITE_API_BASE_URL=
VITE_3DGS_RENDER_MODE=mcp
EOF

npm --prefix frontend run build
npm --prefix services/three_dgs_mcp/viewer run build
```

检查两份构建产物：

```bash
ls frontend/dist/index.html
ls services/three_dgs_mcp/viewer/dist/index.html
```

两份文件都应存在；修改前端配置后需要重新构建。

## 6. 启动后端

在项目根目录启动两个后台进程：

```bash
mkdir -p logs

nohup python -m uvicorn services.three_dgs_mcp.server:app \
  --host 127.0.0.1 --port 8090 --workers 1 > logs/3dgs.log 2>&1 &

nohup python -m uvicorn api.main:app \
  --host 127.0.0.1 --port 8080 --workers 1 > logs/api.log 2>&1 &
```

等待几秒后检查：

```bash
curl -f http://127.0.0.1:8090/health
curl -f http://127.0.0.1:8080/health
```

两个接口都应返回包含 `"ok": true` 的 JSON。启动失败时查看日志：

```bash
tail -n 50 logs/3dgs.log logs/api.log
```

> 运行账号需有权限写入 `cif_files/`、`static/`、`metrics/raw/`。上述方式支持后台运行，不提供开机自启；长期运行可使用现有进程管理工具托管两个入口。不要重复启动已在运行的服务。

## 7. 配置 Nginx

下面的命令会将前面设置的项目路径和服务器地址写入站点配置。首次部署直接执行；已有同名配置时先备份。

```bash
sudo tee /etc/nginx/conf.d/agent-material.conf > /dev/null <<EOF
server {
    listen 80;
    server_name ${SITE_HOST};
    root "${PROJECT_ROOT}/frontend/dist";
    index index.html;
    client_max_body_size 110m;
    proxy_read_timeout 300s;

    location /api/ {
        proxy_pass http://127.0.0.1:8080;
        proxy_buffering off;
    }
    location = /health {
        proxy_pass http://127.0.0.1:8080;
    }
    location ^~ /static/uploads/ { return 404; }
    location ^~ /static/file_introspection_cache/ { return 404; }
    location ^~ /static/splat_files/_pipeline/ { return 404; }
    location /static/ {
        proxy_pass http://127.0.0.1:8080;
    }
    location /viewer/ {
        proxy_pass http://127.0.0.1:8090;
    }
    location / {
        try_files \$uri \$uri/ /index.html;
    }
}
EOF

sudo nginx -t
```

检查显示成功后启动并重新加载：

```bash
sudo systemctl enable --now nginx
sudo systemctl reload nginx
curl -f "http://${SITE_HOST}/health"
```

确保 Nginx 能读取 `frontend/dist` 及遍历上级目录，服务器防火墙和云安全组允许 **TCP 80**。8080、8090 只在本机监听，无需对外开放。

## 8. 打开页面并验证

浏览器访问 `http://服务器IP`，依次检查：

- [ ] 页面、样式正常显示。
- [ ] 输入“查询 mp-149 的晶体结构”，能返回材料信息。
- [ ] 上传 `demo/agent-material-mcp-samples/dos.txt` 并要求可视化，能展示结果。
- [ ] 已准备 3DGS 资产时，查询对应材料并请求 3DGS 展示，模型可正常旋转且匹配目标材料。

健康检查成功只表示进程可访问，仍需通过上述操作验证模型密钥、外部服务和资产。

## 常见问题

| 问题 | 处理方式 |
| --- | --- |
| 后端启动失败 | 检查日志、Python 环境，以及 `.env` 中的 CORS 和公开地址 |
| 页面出现 403 或默认欢迎页 | 检查 Nginx 目录访问权限，以及站点 IP/域名是否与 `server_name` 一致 |
| API 返回 502 | 检查 8080、8090 服务是否启动，以及 Nginx 转发配置 |
| 外部可视化鉴权失败 | 检查对应 MCP JSON 的 `headers`，不是只修改 `.env` |
| 3DGS 页面空白 | 检查 viewer 是否构建、模型与分片是否完整、公开地址是否可访问 |
| 修改配置后未生效 | 后端配置需重启服务；前端配置需重新构建 |

公网使用应接入认证网关，或将访问限制在受控内网。使用 HTTPS 时，同步修改 `.env` 的 CORS 与 viewer 公开地址，并确保外部 iframe 地址也支持 HTTPS。

接口详情见 [API 接入说明](API_INTEGRATION.md)。本文命令根据代码核对，仍需在目标服务器实际执行验收。
