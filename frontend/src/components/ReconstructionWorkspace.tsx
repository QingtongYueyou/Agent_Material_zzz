import { ChangeEvent, DragEvent, Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive, Camera, Check, ChevronDown, CircleStop, CloudUpload, Database, Download,
  FolderOpen, Gauge, ImagePlus, Images, Info, Maximize2, Pause, Play, RotateCcw,
  ScanLine, Settings2, Sparkles, Trash2, Upload, X, Zap,
} from "lucide-react";
import {
  absoluteApiUrl, cancelReconstructionJob, getReconstructionHealth, getReconstructionJob,
  listReconstructionJobs, reconstructionWebSocketUrl, uploadReconstructionDataset,
} from "../api";
import type { ReconstructionHealth, ReconstructionJob, SplatAsset } from "../types";

const SplatViewer = lazy(() => import("./SplatViewer").then((module) => ({ default: module.SplatViewer })));

type ReconstructionQuality = "preview" | "standard" | "high";
interface PreviewImage { file: File; url: string; }

const QUALITY_ITERATIONS: Record<ReconstructionQuality, number> = { preview: 3000, standard: 7000, high: 30000 };
const DIRECTORY_INPUT_PROPS = { webkitdirectory: "", directory: "" } as Record<string, string>;
const IMAGE_PATTERN = /\.(?:jpe?g|png|webp)$/i;
const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled", "interrupted"]);
const PIPELINE_STEPS = [
  ["上传数据", "传输图片、相机参数与可选初始点云", "upload"],
  ["数据校验", "核对 transforms_train.json 与图片引用", "validate"],
  ["GPU 排队", "等待可用显卡资源", "queue"],
  ["Gaussian 训练", "使用 FastGS 优化场景 Gaussian 参数", "training"],
  ["模型生成", "输出 PLY 并加载交互预览", "completed"],
] as const;

export function ReconstructionWorkspace({ hidden = false }: { hidden?: boolean }) {
  const [files, setFiles] = useState<File[]>([]);
  const [previewImages, setPreviewImages] = useState<PreviewImage[]>([]);
  const [activePreview, setActivePreview] = useState(0);
  const [quality, setQuality] = useState<ReconstructionQuality>("standard");
  const [projectName, setProjectName] = useState("未命名重建项目");
  const [whiteBackground, setWhiteBackground] = useState(true);
  const [dragging, setDragging] = useState(false);
  const [notice, setNotice] = useState("");
  const [showGuide, setShowGuide] = useState(false);
  const [health, setHealth] = useState<ReconstructionHealth | null>(null);
  const [job, setJob] = useState<ReconstructionJob | null>(null);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [stageView, setStageView] = useState<"preview" | "model">("preview");
  const [autoRotate, setAutoRotate] = useState(false);
  const [resetViewKey, setResetViewKey] = useState(0);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const zipInputRef = useRef<HTMLInputElement | null>(null);
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const previewUrlsRef = useRef<string[]>([]);
  const datasetLoadRef = useRef(0);

  useEffect(() => {
    let disposed = false;
    listReconstructionJobs().then((jobs) => {
      if (!disposed && jobs.length) setJob((current) => current ?? jobs.find((item) => !TERMINAL_STATUSES.has(item.status)) ?? jobs[0]);
    }).catch(() => undefined);
    return () => { disposed = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer = 0;
    const check = () => {
      getReconstructionHealth().then((next) => {
        if (cancelled) return;
        setHealth(next);
        if (next.training.checking) timer = window.setTimeout(check, 1200);
      }).catch((error: unknown) => {
        if (!cancelled) setNotice(error instanceof Error ? error.message : "无法读取重建服务状态。");
      });
    };
    check();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, []);

  useEffect(() => {
    if (!job || TERMINAL_STATUSES.has(job.status)) return;
    let disposed = false;
    const socket = new WebSocket(reconstructionWebSocketUrl(job.id));
    const refresh = () => {
      getReconstructionJob(job.id).then((next) => {
        if (!disposed) setJob(next);
      }).catch(() => undefined);
    };
    socket.onmessage = (event) => { if (!disposed) setJob(JSON.parse(event.data) as ReconstructionJob); };
    const polling = window.setInterval(refresh, 1800);
    const handleVisibility = () => { if (document.visibilityState === "visible") refresh(); };
    document.addEventListener("visibilitychange", handleVisibility);
    refresh();
    return () => {
      disposed = true;
      socket.close();
      window.clearInterval(polling);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [job?.id, job?.status]);

  useEffect(() => () => clearPreviewUrls(), []);

  useEffect(() => {
    if (job?.status === "completed" && job.model_url) setStageView("model");
  }, [job?.status, job?.model_url]);

  const imageCount = previewImages.length;
  const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
  const isZip = files.length === 1 && files[0].name.toLowerCase().endsWith(".zip");
  const hasCameraFile = files.some((file) => relativeName(file).toLowerCase().endsWith("transforms_train.json"));
  const datasetReady = isZip || (hasCameraFile && imageCount >= 3);
  const activeImage = previewImages[activePreview] ?? null;
  const running = uploading || Boolean(job && !TERMINAL_STATUSES.has(job.status));
  const trainingReady = Boolean(health?.training.ready);
  const iterationProgress = job?.iterations ? Math.min(100, Math.round(((job.iteration || 0) / job.iterations) * 100)) : 0;
  const progress = uploading ? uploadProgress : iterationProgress;
  const resultAsset = useMemo(() => buildResultAsset(job), [job]);
  const showModel = stageView === "model" && Boolean(resultAsset);
  const statusLabel = uploading ? `上传中 ${uploadProgress}%` : job?.message || (datasetReady ? "数据集已就绪" : "等待数据集");

  function clearPreviewUrls() {
    previewUrlsRef.current.forEach((url) => URL.revokeObjectURL(url));
    previewUrlsRef.current = [];
  }

  async function loadDataset(nextFiles: File[]) {
    const loadId = ++datasetLoadRef.current;
    clearPreviewUrls();
    const trainingFiles = await findTrainingImages(nextFiles);
    if (loadId !== datasetLoadRef.current) return;
    const nextPreviews = trainingFiles.map((file) => {
      const url = URL.createObjectURL(file);
      previewUrlsRef.current.push(url);
      return { file, url };
    });
    const nextIsZip = nextFiles.length === 1 && nextFiles[0].name.toLowerCase().endsWith(".zip");
    const nextHasCamera = nextFiles.some((file) => relativeName(file).toLowerCase().endsWith("transforms_train.json"));
    setFiles(nextFiles);
    setPreviewImages(nextPreviews);
    setActivePreview(0);
    setJob(null);
    setStageView("preview");
    setAutoRotate(false);
    setUploadProgress(0);
    if (nextFiles.length) {
      const rootName = nextIsZip ? nextFiles[0].name.replace(/\.zip$/i, "") : relativeName(nextFiles[0]).split("/")[0];
      setProjectName(rootName || "未命名重建项目");
    }
    if (!nextIsZip && !nextHasCamera) setNotice("文件夹中未找到 transforms_train.json，请保留采集数据的完整目录结构。");
    else if (!nextIsZip && nextPreviews.length < 3) setNotice("数据集至少需要 3 张由相机参数引用的图片。");
    else setNotice("");
  }

  function handleFilesSelected(event: ChangeEvent<HTMLInputElement>) {
    if (event.target.files?.length) void loadDataset(Array.from(event.target.files));
    event.target.value = "";
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (event.dataTransfer.files.length) void loadDataset(Array.from(event.dataTransfer.files));
  }

  function resetDataset() {
    datasetLoadRef.current += 1;
    clearPreviewUrls(); setFiles([]); setPreviewImages([]); setActivePreview(0); setJob(null); setStageView("preview"); setAutoRotate(false); setUploadProgress(0); setNotice("");
  }

  async function startReconstruction() {
    if (!datasetReady) { setNotice("请选择包含 transforms_train.json 的完整数据集文件夹，或上传数据集 ZIP。"); return; }
    if (!trainingReady) { setNotice(health?.training.message || "FastGS 训练环境尚未就绪。"); return; }
    setNotice(""); setUploading(true); setUploadProgress(0); setJob(null); setStageView("preview");
    try {
      const created = await uploadReconstructionDataset(files, {
        name: projectName.trim() || "未命名重建项目",
        iterations: QUALITY_ITERATIONS[quality],
        whiteBackground,
      }, setUploadProgress);
      setUploadProgress(100);
      setJob(created);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "提交重建任务失败。");
    } finally { setUploading(false); }
  }

  async function cancelJob() {
    if (!job) return;
    try { setJob(await cancelReconstructionJob(job.id)); }
    catch (error) { setNotice(error instanceof Error ? error.message : "取消任务失败。"); }
  }

  return (
    <div className="reconstruction-grid" style={hidden ? { display: "none" } : undefined}>
      <section className="panel reconstruction-panel reconstruction-assets" aria-label="重建数据集">
        <PanelHeading icon={<Images size={19} />} title="重建数据集" aside={files.length ? `${imageCount || "—"} 张图片 · ${formatFileSize(totalBytes)}` : "等待上传"} />
        <div className="reconstruction-assets-body">
          <input ref={zipInputRef} type="file" className="file-input" accept=".zip,application/zip" onChange={handleFilesSelected} />
          <input ref={folderInputRef} type="file" className="file-input" multiple onChange={handleFilesSelected} {...DIRECTORY_INPUT_PROPS} />
          <div className={dragging ? "reconstruction-dropzone dragging" : "reconstruction-dropzone"}
            onDragEnter={(event) => { event.preventDefault(); setDragging(true); }} onDragOver={(event) => event.preventDefault()}
            onDragLeave={() => setDragging(false)} onDrop={handleDrop}>
            <span className="dropzone-icon" aria-hidden="true"><CloudUpload size={34} /></span>
            <strong>上传带相机参数的数据集</strong>
            <div className="dropzone-actions">
              <button type="button" className="reconstruction-button primary" onClick={() => zipInputRef.current?.click()}><Archive size={16} />选择 ZIP</button>
              <button type="button" className="reconstruction-button secondary" onClick={() => folderInputRef.current?.click()}><FolderOpen size={16} />选择文件夹</button>
            </div>
            <button type="button" className="capture-guide" onClick={() => setShowGuide(true)}><Info size={14} />查看数据格式</button>
          </div>

          {files.length ? <>
            <div className="dataset-summary">
              <span className={hasCameraFile || isZip ? "dataset-check ok" : "dataset-check"}>{hasCameraFile || isZip ? <Check size={14} /> : <X size={14} />}相机参数</span>
              <span className="dataset-check ok"><Database size={14} />{isZip ? "ZIP 数据集" : `${files.length} 个文件`}</span>
              <button type="button" onClick={resetDataset}><Trash2 size={14} />清空</button>
            </div>
            {previewImages.length ? <div className="reconstruction-thumbnails" aria-label="数据集图片预览">
              {previewImages.map((image, index) => <button type="button"
                className={index === activePreview ? "reconstruction-thumbnail selected" : "reconstruction-thumbnail"}
                key={`${relativeName(image.file)}-${image.file.lastModified}`} title={relativeName(image.file)} onClick={() => setActivePreview(index)}>
                <img src={image.url} alt={`训练视角 ${index + 1}`} loading="lazy" /><span className="thumbnail-index">{String(index + 1).padStart(2, "0")}</span>
              </button>)}
            </div> : <div className="zip-dataset-card"><Archive size={25} /><span><strong>{files[0].name}</strong><small>上传后将自动解析图片与相机参数</small></span></div>}
          </> : <div className="asset-empty-hint"><ImagePlus size={18} /><span>数据集只在开始重建后上传</span></div>}
        </div>
      </section>

      <section className="panel reconstruction-panel reconstruction-stage-panel" aria-label="重建预览">
        <header className="reconstruction-view-head"><div className="reconstruction-view-tabs" role="group" aria-label="预览类型">
          <button type="button" className={stageView === "preview" ? "active" : ""} aria-pressed={stageView === "preview"} onClick={() => setStageView("preview")}>重建预览</button>
          <button type="button" className={showModel ? "active" : ""} aria-pressed={showModel} disabled={!resultAsset} onClick={() => setStageView("model")}>模型展示</button>
        </div>{resultAsset ? <span className="readiness-pill ready"><i className="readiness-status-icon"><Check size={15} strokeWidth={2.6} /></i><strong>重建完成</strong><i className="readiness-divider" /><span className="readiness-secondary">可交互查看</span></span> : <span className="readiness-pill">{datasetReady ? <Check size={14} /> : <Sparkles size={14} />}{statusLabel}</span>}</header>
        <div ref={stageRef} className={showModel ? "reconstruction-stage model-display" : job?.preview_url && (job.preview_iteration ?? 0) > 1 ? "reconstruction-stage has-preview" : "reconstruction-stage show-grid"}>
          {!showModel ? <div className="stage-metrics">
            <span><i><Images size={13} /></i><span className="stage-metric-copy"><small>训练图片</small><strong>{job?.train_images || imageCount || "—"}</strong></span></span>
            <span><i><Gauge size={13} /></i><span className="stage-metric-copy"><small>训练进度</small><strong>{progress ? `${progress}%` : "—"}</strong></span></span>
            <span><i><Sparkles size={13} /></i><span className="stage-metric-copy"><small>Gaussian</small><strong>{formatCount(job?.gaussians)}</strong></span></span>
          </div> : null}
          {!showModel && job?.preview_url && (job.preview_iteration ?? 0) > 1 ? <span className="stage-preview-note"><strong>固定视角</strong><i />实时更新</span> : null}
          {showModel && resultAsset ? <>
            <div className="reconstruction-result-viewer"><Suspense fallback={<div className="reconstruction-stage-empty"><ScanLine size={54} /><strong>正在加载 3D 查看器</strong></div>}><SplatViewer viz={null} quality="source" renderProfile="quality" assetOverride={resultAsset} autoRotate={autoRotate} resetViewKey={resetViewKey} showDiagnostics={false} showCompactMetrics /></Suspense></div>
            <span className="model-display-badge"><i />3D Gaussian 模型</span>
            <span className="model-display-hint">拖动旋转　·　滚轮缩放</span>
            <div className="model-display-toolbar" aria-label="模型操作">
              <button type="button" onClick={() => setResetViewKey((key) => key + 1)}><RotateCcw size={16} />重置视角</button>
              <button type="button" aria-pressed={autoRotate} onClick={() => setAutoRotate((value) => !value)}>{autoRotate ? <Pause size={16} /> : <Play size={16} />}自动旋转</button>
              <button type="button" onClick={() => { if (document.fullscreenElement) void document.exitFullscreen(); else void stageRef.current?.requestFullscreen(); }}><Maximize2 size={16} />全屏</button>
              <a href={absoluteApiUrl(resultAsset.model_url)} download={`${job?.name || "model"}.ply`}><Download size={16} />下载模型</a>
            </div>
            <span className="model-display-info">{job?.train_images || imageCount || "—"} 张图片　·　{job?.iterations?.toLocaleString() || "—"} 次迭代</span>
          </> : job?.preview_url && (job.preview_iteration ?? 0) > 1 ? <div className="training-preview"><div className="training-preview-frame"><img src={absoluteApiUrl(job.preview_url)} alt="FastGS 固定视角训练渲染" /></div><span>迭代 {job.preview_iteration?.toLocaleString()} / {job.iterations?.toLocaleString()}</span></div>
            : activeImage ? <div className="gaussian-preview dataset-preview"><img className="gaussian-source" src={activeImage.url} alt="当前数据集图片" /><span className="camera-parameter-badge"><Camera size={15} />已检测相机参数</span></div>
            : <div className="reconstruction-stage-empty">{isZip ? <Archive size={70} /> : <ScanLine size={70} />}<strong>{job ? job.message : isZip ? "ZIP 数据集已选择" : "等待重建数据集"}</strong><span>{job && !TERMINAL_STATUSES.has(job.status) ? "正在生成首张有效的固定视角渲染图" : isZip ? "开始后解析图片、相机参数与初始点云" : "上传后会在这里显示训练预览与最终模型"}</span></div>}
          {running && !showModel ? <div className="training-progress-bar" aria-label={`重建进度 ${progress}%`}><i style={{ width: `${Math.max(2, progress)}%` }} /></div> : null}
        </div>
      </section>

      <section className="panel reconstruction-panel reconstruction-settings" aria-label="重建设置">
        <header className="reconstruction-settings-hero">
          <div className="settings-hero-top"><span><Settings2 size={20} />重建设置</span><span className={trainingReady ? "runtime-state ready" : "runtime-state"}><i />{health?.training.checking ? "环境检查中" : trainingReady ? "GPU 就绪" : "训练环境未就绪"}</span></div>
          <h2>把图像变成空间</h2>
          <p>{job || uploading ? statusLabel : "选择质量，开始生成可交互的三维模型"}</p>
          <span className="settings-hero-shape" aria-hidden="true" />
        </header>
        <div className="reconstruction-settings-body">
          <label className="reconstruction-field"><span>项目名称</span><span className="project-name-input"><input value={projectName} maxLength={50} onChange={(event) => setProjectName(event.target.value)} disabled={running} /></span></label>
          <fieldset className="quality-fieldset" disabled={running}><legend>训练质量</legend><div className="quality-options">
            <QualityOption active={quality === "preview"} icon={<Zap size={21} />} title="快速预览" duration="3,000 次" onClick={() => setQuality("preview")} />
            <QualityOption active={quality === "standard"} icon={<Sparkles size={21} />} title="标准重建" duration="7,000 次" onClick={() => setQuality("standard")} />
            <QualityOption active={quality === "high"} icon={<Gauge size={21} />} title="精细重建" duration="30,000 次" onClick={() => setQuality("high")} />
          </div></fieldset>
          <details className="advanced-settings"><summary><span><Settings2 size={16} />高级设置</span><ChevronDown size={17} /></summary>
            <label className="background-option"><input type="checkbox" checked={whiteBackground} onChange={(event) => setWhiteBackground(event.target.checked)} disabled={running} /><span><strong>白色背景</strong><small>与数据生成时的背景设置保持一致</small></span></label>
          </details>
          <div className="reconstruction-pipeline"><h3>重建流程</h3><ol>
            {PIPELINE_STEPS.map(([title, description, stage], index) => {
              const state = pipelineStepState(stage, job, uploading);
              return <li key={stage} className={state} title={`${title}：${description}`} aria-label={`${title}，${state === "active" ? "进行中" : state === "done" ? "已完成" : "等待"}`}><span className="pipeline-index">{state === "done" ? <Check size={12} /> : null}</span><span className="pipeline-copy"><strong>{["上传", "校验", "排队", "训练", "模型"][index]}</strong></span></li>;
            })}
          </ol></div>
          <div className="reconstruction-submit">
            {notice ? <p className="reconstruction-notice" role="status">{notice}</p> : null}
            {job && !TERMINAL_STATUSES.has(job.status) ? <button type="button" className="start-reconstruction cancel" onClick={cancelJob}><CircleStop size={19} />取消重建</button>
              : job?.status === "completed" && job.model_url ? <a className="start-reconstruction download" href={absoluteApiUrl(job.model_url)} download={`${job.name}.ply`}><Download size={19} />下载 PLY 模型</a>
              : <button type="button" className="start-reconstruction" onClick={startReconstruction} disabled={!datasetReady || running}>{uploading ? <Upload size={19} /> : <Play size={19} fill="currentColor" />}{uploading ? `正在上传 ${uploadProgress}%` : "开始重建"}</button>}
            {!datasetReady ? <small>上传数据集后可开始</small> : null}
          </div>
        </div>
      </section>
      {showGuide ? <DatasetGuide onClose={() => setShowGuide(false)} /> : null}
    </div>
  );
}

function PanelHeading({ icon, title, aside }: { icon: React.ReactNode; title: string; aside?: React.ReactNode }) {
  return <header className="reconstruction-panel-head"><div className="section-title"><span className="section-icon reconstruction-section-icon">{icon}</span><h2>{title}</h2></div>{aside ? <div className="reconstruction-panel-aside">{aside}</div> : null}</header>;
}

function QualityOption({ active, icon, title, duration, onClick }: { active: boolean; icon: React.ReactNode; title: string; duration: string; onClick: () => void }) {
  return <button type="button" className={active ? "quality-option active" : "quality-option"} aria-pressed={active} onClick={onClick}><span>{icon}</span><strong>{title}</strong><small>{duration}</small></button>;
}

function DatasetGuide({ onClose }: { onClose: () => void }) {
  return <div className="capture-guide-backdrop" role="presentation" onMouseDown={onClose}><section className="capture-guide-dialog dataset-guide-dialog" role="dialog" aria-modal="true" aria-labelledby="dataset-guide-title" onMouseDown={(event) => event.stopPropagation()}>
    <header><div><span><Database size={18} /></span><div><h2 id="dataset-guide-title">已知相机参数数据格式</h2><p>选择完整文件夹或将整个目录压缩成 ZIP。</p></div></div><button type="button" aria-label="关闭数据格式说明" onClick={onClose}><X size={18} /></button></header>
    <pre>{`my_dataset/\n  transforms_train.json   # 必需\n  transforms_test.json    # 可选\n  points3d.ply             # 可选初始点云\n  train/\n    r_000.png\n    r_001.png\n    ...`}</pre>
    <div className="capture-guide-steps"><article><strong>01</strong><span><b>相机参数</b><small>位姿为 Blender/OpenGL camera-to-world 4×4 矩阵。</small></span></article><article><strong>02</strong><span><b>路径对应</b><small>JSON 中的 file_path 必须与数据集内的图片相对路径一致。</small></span></article><article><strong>03</strong><span><b>训练要求</b><small>至少 3 个不同相机位置；支持 PNG、JPG、JPEG 与 WebP。</small></span></article></div>
    <button type="button" className="guide-confirm" onClick={onClose}>我知道了</button>
  </section></div>;
}

function relativeName(file: File): string { return (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name; }

async function findTrainingImages(files: File[]): Promise<File[]> {
  const images = files.filter((file) => IMAGE_PATTERN.test(file.name));
  const transforms = files.find((file) => relativeName(file).toLowerCase().endsWith("transforms_train.json"));
  if (!transforms) return images.slice(0, 200);
  try {
    const data = JSON.parse(await transforms.text()) as { frames?: Array<{ file_path?: string }> };
    const paths = (data.frames ?? []).map((frame) => normalizeImagePath(frame.file_path ?? "")).filter(Boolean);
    if (!paths.length) return images.slice(0, 200);
    const selected: File[] = [];
    const used = new Set<File>();
    for (const path of paths) {
      const match = images.find((file) => {
        if (used.has(file)) return false;
        const candidate = normalizeImagePath(relativeName(file));
        return candidate === path || candidate.endsWith(`/${path}`);
      });
      if (match) {
        used.add(match);
        selected.push(match);
      }
    }
    return selected.length ? selected : images.slice(0, 200);
  } catch {
    return images.slice(0, 200);
  }
}

function normalizeImagePath(path: string): string {
  return path.replace(/\\/g, "/").replace(/^\.\//, "").replace(/\.(?:jpe?g|png|webp)$/i, "").toLowerCase();
}

function pipelineStepState(stage: string, job: ReconstructionJob | null, uploading: boolean): "waiting" | "active" | "done" {
  const order = ["upload", "validate", "queue", "training", "completed"];
  if (uploading) return stage === "upload" ? "active" : "waiting";
  if (!job) return "waiting";
  const current = job.stage === "prepare" ? "training" : job.stage;
  const currentIndex = order.indexOf(current);
  const stepIndex = order.indexOf(stage);
  if (job.status === "completed") return "done";
  if (["failed", "cancelled", "interrupted"].includes(job.status)) return stepIndex < Math.max(0, currentIndex) ? "done" : "waiting";
  if (stepIndex < currentIndex) return "done";
  return stepIndex === currentIndex ? "active" : "waiting";
}

function buildResultAsset(job: ReconstructionJob | null): SplatAsset | null {
  if (!job?.model_url || job.status !== "completed") return null;
  return {
    asset_id: job.id, variant_name: `${job.iterations.toLocaleString()} iterations`, source_kind: "reconstruction",
    manifest_name: "FastGS reconstruction", selection_note: "当前任务输出", model_url: job.model_url,
    model_name: job.name, model_format: "ply", vertex_count: job.gaussians ?? null,
    vertex_count_label: job.gaussians ? job.gaussians.toLocaleString() : "—", file_size_bytes: 0,
    file_mtime: job.finished_at || Date.now() / 1000, is_large_model: false, enable_lod: false,
    enable_paged: false, lod_mode_label: "Source PLY", recommended_render_profile: "quality", warnings: [],
  };
}

function formatFileSize(bytes: number): string {
  if (bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const unitIndex = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  const value = bytes / 1024 ** unitIndex;
  return `${value >= 10 ? value.toFixed(0) : value.toFixed(1)} ${units[unitIndex]}`;
}

function formatCount(value: number | undefined): string {
  if (!value) return "—";
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1000) return `${(value / 1000).toFixed(1)}K`;
  return String(value);
}
