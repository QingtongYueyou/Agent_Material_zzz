import type {
  AssetPipelineStatus,
  HealthResponse,
  McpRenderResponse,
  ReconstructionHealth,
  ReconstructionJob,
  SplatAsset,
  ThreeDgsRenderResponse,
  UploadedFile,
  VizData,
  WorkflowEvent,
} from "./types";

const configuredBase = import.meta.env.VITE_API_BASE_URL?.replace(/\/$/, "") ?? "";

export function apiUrl(path: string): string {
  return `${configuredBase}${path}`;
}

export function absoluteApiUrl(path: string): string {
  if (configuredBase) {
    return new URL(path, configuredBase).toString();
  }
  return new URL(path, window.location.origin).toString();
}

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch(apiUrl("/health"));
  if (!response.ok) {
    throw new Error(`Backend health check failed: ${response.status}`);
  }
  return response.json();
}

export async function getReconstructionHealth(): Promise<ReconstructionHealth> {
  const response = await fetch(apiUrl("/api/reconstruction/health"));
  if (!response.ok) {
    throw new Error(`重建服务状态检查失败：${response.status}`);
  }
  return response.json();
}

export function uploadReconstructionDataset(
  files: File[],
  options: { name: string; iterations: number; whiteBackground: boolean },
  onProgress: (progress: number) => void,
): Promise<ReconstructionJob> {
  return new Promise((resolve, reject) => {
    const body = new FormData();
    for (const file of files) {
      const relativePath = (file as File & { webkitRelativePath?: string }).webkitRelativePath;
      body.append("files", file, relativePath || file.name);
    }
    body.append("name", options.name);
    body.append("iterations", String(options.iterations));
    body.append("white_background", String(options.whiteBackground));

    const request = new XMLHttpRequest();
    request.open("POST", apiUrl("/api/reconstruction/jobs/upload"));
    request.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable && event.total > 0) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    });
    request.addEventListener("load", () => {
      let payload: unknown = null;
      try {
        payload = JSON.parse(request.responseText);
      } catch {
        payload = null;
      }
      if (request.status >= 200 && request.status < 300) {
        resolve(payload as ReconstructionJob);
        return;
      }
      const detail = typeof payload === "object" && payload && "detail" in payload
        ? String((payload as { detail: unknown }).detail)
        : request.responseText;
      reject(new Error(detail || `数据集上传失败：${request.status}`));
    });
    request.addEventListener("error", () => reject(new Error("无法连接重建服务。")));
    request.send(body);
  });
}

export async function listReconstructionJobs(): Promise<ReconstructionJob[]> {
  const response = await fetch(apiUrl("/api/reconstruction/jobs"));
  if (!response.ok) {
    throw new Error(`读取重建任务列表失败：${response.status}`);
  }
  return response.json();
}

export async function getReconstructionJob(jobId: string): Promise<ReconstructionJob> {
  const response = await fetch(apiUrl(`/api/reconstruction/jobs/${encodeURIComponent(jobId)}`));
  if (!response.ok) {
    throw new Error(`读取重建任务失败：${response.status}`);
  }
  return response.json();
}

export async function cancelReconstructionJob(jobId: string): Promise<ReconstructionJob> {
  const response = await fetch(apiUrl(`/api/reconstruction/jobs/${encodeURIComponent(jobId)}/cancel`), {
    method: "POST",
  });
  if (!response.ok) {
    throw new Error(`取消重建任务失败：${response.status}`);
  }
  return response.json();
}

export function reconstructionWebSocketUrl(jobId: string): string {
  const url = new URL(
    apiUrl(`/api/reconstruction/jobs/${encodeURIComponent(jobId)}/ws`),
    window.location.origin,
  );
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  return url.toString();
}

export async function streamChat(
  query: string,
  fileIds: string[],
  onEvent: (event: WorkflowEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const response = await fetch(apiUrl("/api/chat/stream"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, file_ids: fileIds }),
    signal,
  });

  if (!response.ok || !response.body) {
    throw new Error(`Chat stream failed: ${response.status}`);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      break;
    }

    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const block = buffer.slice(0, boundary).trim();
      buffer = buffer.slice(boundary + 2);
      parseSseBlock(block, onEvent);
      boundary = buffer.indexOf("\n\n");
    }
  }

  if (buffer.trim()) {
    parseSseBlock(buffer.trim(), onEvent);
  }
}

export async function uploadFile(file: File): Promise<UploadedFile> {
  const body = new FormData();
  body.append("file", file);

  const response = await fetch(apiUrl("/api/files/upload"), {
    method: "POST",
    body,
  });

  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json();
      detail = String(payload.detail ?? "");
    } catch {
      detail = await response.text();
    }
    throw new Error(detail || `File upload failed: ${response.status}`);
  }

  return response.json();
}

function parseSseBlock(block: string, onEvent: (event: WorkflowEvent) => void): void {
  const data = block
    .split(/\r?\n/)
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(5).trim())
    .join("\n");

  if (!data) {
    return;
  }
  try {
    onEvent(JSON.parse(data) as WorkflowEvent);
  } catch (err) {
    console.error("Failed to parse SSE event", err, data);
  }
}

export async function resolveSplatAsset(filename: string, quality: string): Promise<SplatAsset> {
  const response = await fetch(
    apiUrl(`/api/assets/splat/${encodeURIComponent(filename)}?quality=${quality}`)
  );
  if (!response.ok) {
    throw new Error(`Splat asset not found: ${response.status}`);
  }
  return response.json();
}

export async function getAssetPipeline(): Promise<AssetPipelineStatus> {
  const response = await fetch(apiUrl("/api/assets/pipeline"));
  if (!response.ok) {
    throw new Error(`Asset pipeline status failed: ${response.status}`);
  }
  return response.json();
}

export function cifDownloadUrl(viz: VizData): string {
  const path = viz.cif_path || viz.filename;
  return apiUrl(`/api/cif?path=${encodeURIComponent(path)}`);
}

export async function renderMcp(cifPath: string): Promise<McpRenderResponse> {
  const response = await fetch(apiUrl("/api/mcp/render"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ cif_path: cifPath })
  });
  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json();
      detail = String(payload.detail ?? "");
    } catch {
      detail = await response.text();
    }
    throw new Error(detail || `MCP render failed: ${response.status}`);
  }
  return response.json();
}

export async function renderThreeDgs(
  filename: string,
  quality?: string,
  renderProfile?: string,
  signal?: AbortSignal,
): Promise<ThreeDgsRenderResponse> {
  const response = await fetch(apiUrl("/api/3dgs/render"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      filename,
      quality,
      render_profile: renderProfile || "performance",
    }),
    signal,
  });
  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json();
      detail = String(payload.detail ?? "");
    } catch {
      detail = await response.text();
    }
    throw new Error(detail || `3DGS render failed: ${response.status}`);
  }
  return response.json();
}
