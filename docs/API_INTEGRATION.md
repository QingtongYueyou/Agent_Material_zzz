# 材料可视化Agent API 接入说明

## 1. 接入地址

- 服务地址：`http://172.31.67.15`
- 在线文档：[Swagger](http://172.31.67.15/docs)
- 请求格式：JSON，`Content-Type: application/json; charset=utf-8`
- 调用方需能访问该内网地址。目前无需调用方 API Key，建议超时设为 180 秒。

## 2. 接口列表

所有路径都接在服务地址后面。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/visualizations/capabilities` | 查询支持的能力 |
| POST | `/api/files/upload` | 上传文件，获得 `file_id` |
| POST | `/api/chat` | 自然语言调用材料系统 |
| POST | `/api/chat/stream` | 实时接收执行进度和结果 |
| POST | `/api/visualizations/render` | 指定能力生成可视化 |

## 3. 自然语言调用

向 `POST /api/chat` 提交：

```json
{
  "query": "查询 mp-149 的晶体结构",
  "file_ids": []
}
```

有文件时，将上传返回的 `file_id` 放入 `file_ids`，并在 `query` 中说明需求。

响应主要读取：

| 字段 | 用途 |
| --- | --- |
| `final.answer` | 展示文字回答 |
| `final.artifacts[].render_url` | 展示可视化 |
| `final.trace_id` | 排查问题 |
| `events`、`final.step_results` | 判断执行是否失败 |

需要流式结果时，改用 `POST /api/chat/stream`，请求体相同。响应为 SSE，每条消息是 `data: JSON`，以空行分隔；最终结果是 `type: final` 事件。

## 4. 上传文件

使用 `multipart/form-data`，字段名为 `file`：

```bash
curl -X POST "http://172.31.67.15/api/files/upload" -F "file=@sample.dat"
```

Windows PowerShell 使用 `curl.exe`。响应中的 `file_id` 用于后续请求，不传服务器文件路径。默认单文件不超过 100 MiB，每次 chat 最多携带 10 个文件。

## 5. 指定能力调用

向 `POST /api/visualizations/render` 提交，无需经过大模型。

**已有 3DGS 模型：**

```json
{
  "intent": "3dgs",
  "input_type": "asset",
  "filename": "mp-3442_CaTiO3.ply",
  "quality": "balanced",
  "render_profile": "performance"
}
```

**上传后的 DOS 文件：**

```json
{
  "intent": "dos",
  "input_type": "file",
  "file_id": "替换为上传返回的file_id"
}
```

其他 `intent` 和支持格式通过 capabilities 接口查询。模型文件必须已部署在服务器上；文件类渲染依赖对应 MCP 服务。

该接口直接返回 `ok` 和 `render_url` 等字段，没有 `final` 包装。将 `render_url` 返回给自己的前端，作为 iframe 的 `src` 展示即可。

## 6. 接入注意

- HTTP 200 不一定表示业务成功：检查 `type: error`、`step_end.status: failed` 和 `final.step_results` 中的失败状态。
- 浏览器也需能访问 `render_url`；相对路径按服务地址补全。3DGS 链接默认有效期 600 秒，过期后重新生成。
- 第三方后端可直接调用；网页直接调用时，由管理员将网页来源加入 `CORS_ALLOWED_ORIGINS`。
- 当前 3DGS 渲染请求已验证；自然语言调用仍受服务器访问大模型的网络问题影响。能力 `enabled: true` 仅表示已启用，不代表下游调用已验证。
