import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  ArrowRight,
  Box,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleHelp,
  Clock3,
  Cpu,
  FileArchive,
  FolderOpen,
  Images,
  Layers3,
  LoaderCircle,
  Plus,
  RefreshCw,
  Settings2,
  Sparkles,
  Upload,
  X,
  XCircle,
} from "lucide-react";
import Viewer from "./Viewer";
import { api, terminal, type Sample, type Runtime, type Job } from "./types";
import "./style.css";

type ImageItem = { name: string; url: string; file?: File };
const formatTime = (seconds: number) =>
  `${Math.floor(seconds / 60)
    .toString()
    .padStart(2, "0")}:${Math.floor(seconds % 60)
    .toString()
    .padStart(2, "0")}`;
const stateName: Record<string, string> = {
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
  interrupted: "已中断",
  running: "重建中",
  queued: "排队中",
  uploading: "上传中",
};

function App() {
  const [samples, setSamples] = useState<Sample[]>([]);
  const [selected, setSelected] = useState<Sample | null>(null);
  const [tab, setTab] = useState<"sample" | "upload">("sample");
  const [files, setFiles] = useState<File[]>([]);
  const [images, setImages] = useState<ImageItem[]>([]);
  const [runtime, setRuntime] = useState<Runtime | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [history, setHistory] = useState<Job[]>([]);
  const [model, setModel] = useState<{
    url: string;
    name: string;
    sample: boolean;
    images: number;
    size_mb?: number;
  } | null>(null);
  const [count, setCount] = useState(0);
  const [iterations, setIterations] = useState(7000);
  const [white, setWhite] = useState(true);
  const [busy, setBusy] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [error, setError] = useState("");
  const [modal, setModal] = useState<"help" | "settings" | null>(null);
  const [log, setLog] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [viewerMode, setViewerMode] = useState<"model" | "preview">("model");
  const [rechecking, setRechecking] = useState(false);
  const imageInput = useRef<HTMLInputElement>(null);
  const zipInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const metadataInput = useRef<HTMLInputElement>(null);
  const sampleRequest = useRef(0);
  const activeJob = job && !terminal(job);
  const locked = busy || !!activeJob;

  async function refreshHistory() {
    setHistory(await api<Job[]>("/api/jobs"));
  }
  async function selectSample(item: Sample, scrollToViewer = false) {
    if (locked) return;
    const request = ++sampleRequest.current;
    setSelected(item);
    setTab("sample");
    setJob(null);
    setError("");
    setLog(null);
    setCount(0);
    setViewerMode("model");
    if (item.model_url)
      setModel({
        url: item.model_url,
        name: item.name,
        sample: true,
        images: item.images,
        size_mb: item.size_mb,
      });
    try {
      const previews = await api<ImageItem[]>(`/api/samples/${item.id}/images`);
      if (request === sampleRequest.current) setImages(previews);
    } catch (e) {
      setError(String(e));
    }
    if (scrollToViewer)
      document.getElementById("model-viewer")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  useEffect(() => {
    Promise.all([
      api<Sample[]>("/api/samples"),
      api<{ training: Runtime }>("/api/health"),
      api<Job[]>("/api/jobs"),
    ])
      .then(([items, health, jobs]) => {
        setSamples(items);
        setRuntime(health.training);
        setHistory(jobs);
        const current = jobs.find((j) => !terminal(j));
        if (current) {
          const matchingSample = items.find((item) => item.name === current.name);
          setSelected(matchingSample || items[0] || null);
          if (matchingSample) {
            api<ImageItem[]>(`/api/samples/${matchingSample.id}/images`)
              .then(setImages).catch(() => {});
          } else {
            setTab("upload");
          }
          setJob(current);
          setViewerMode("preview");
        } else if (items[0]) void selectSample(items[0]);
      })
      .catch(() => setError("无法连接重建服务，请确认后端已经启动。"));
  }, []);

  useEffect(() => {
    if (!runtime?.checking) return;
    const timer = setInterval(() => {
      api<{ training: Runtime }>("/api/health")
        .then((data) => setRuntime(data.training))
        .catch(() => {});
    }, 2000);
    return () => clearInterval(timer);
  }, [runtime?.checking]);

  useEffect(() => {
    if (!job || terminal(job)) return;
    let stopped = false;
    let socket: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    const receive = (next: Job) => {
      if (stopped) return;
      setJob(next);
      if (next.status === "completed" && next.model_url) {
        setCount(0);
        setModel({
          url: next.model_url,
          name: next.name,
          sample: false,
          images: next.images,
        });
        setViewerMode("model");
        void refreshHistory();
      } else if (terminal(next)) {
        void refreshHistory();
      }
    };
    const connect = () => {
      if (stopped) return;
      socket = new WebSocket(
        `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/api/jobs/${job.id}/ws`,
      );
      socket.onmessage = (e) => receive(JSON.parse(e.data));
      socket.onclose = () => {
        if (!stopped)
          retry = setTimeout(() => {
            api<Job>(`/api/jobs/${job.id}`)
              .then((next) => {
                receive(next);
                if (!terminal(next)) connect();
              })
              .catch(() => {
                if (!stopped) connect();
              });
          }, 2000);
      };
      socket.onerror = () => socket?.close();
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(retry);
      socket?.close();
    };
  }, [
    job?.id,
    job?.status === "completed" ||
      job?.status === "failed" ||
      job?.status === "cancelled" ||
      job?.status === "interrupted",
  ]);

  useEffect(() => {
    if (tab !== "upload") return;
    const items = files
      .filter((f) => /\.(png|jpe?g|webp)$/i.test(f.name))
      .slice(0, 24)
      .map((file) => ({
        name: file.name,
        url: URL.createObjectURL(file),
        file,
      }));
    setImages(items);
    return () => items.forEach((item) => URL.revokeObjectURL(item.url));
  }, [files, tab]);

  function addFiles(incoming: FileList | File[] | null, replace = false) {
    if (!incoming || locked) return;
    const next = Array.from(incoming);
    setTab("upload");
    setJob(null);
    setError("");
    setLog(null);
    setFiles((old) => {
      const merged =
        replace ||
        next.some((f) => /\.zip$/i.test(f.name)) ||
        old.some((f) => /\.zip$/i.test(f.name))
          ? next
          : [...old, ...next];
      return [
        ...new Map(
          merged.map((f) => [f.webkitRelativePath || f.name, f]),
        ).values(),
      ];
    });
  }

  const uploadData = (form: FormData): Promise<Job> =>
    new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/jobs/upload");
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable)
          setUploadProgress(Math.round((e.loaded / e.total) * 100));
      };
      xhr.onerror = () => reject(new Error("上传连接中断，请重试。"));
      xhr.onload = () => {
        try {
          const data = JSON.parse(xhr.responseText);
          if (xhr.status < 200 || xhr.status >= 300)
            reject(new Error(data.detail || "上传失败"));
          else resolve(data);
        } catch {
          reject(new Error("服务返回了无效响应。"));
        }
      };
      xhr.send(form);
    });

  async function start() {
    setError("");
    setBusy(true);
    setUploadProgress(0);
    setLog(null);
    try {
      let next: Job;
      if (tab === "sample" && selected) {
        next = await api<Job>("/api/jobs/sample", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            sample_id: selected.id,
            iterations,
            white_background: white,
          }),
        });
      } else {
        if (!files.length)
          throw new Error("请先上传数据集 ZIP，或选择图片及配套相机参数。");
        if (
          !files.some((f) => /\.zip$/i.test(f.name)) &&
          !files.some((f) => f.name === "transforms_train.json")
        )
          throw new Error(
            "图片已选择。还需要添加 transforms_train.json 相机参数，或上传包含相机参数的数据集 ZIP。",
          );
        const form = new FormData();
        files.forEach((f) =>
          form.append("files", f, f.webkitRelativePath || f.name),
        );
        form.append("iterations", String(iterations));
        form.append("white_background", String(white));
        form.append(
          "name",
          files[0]?.webkitRelativePath.split("/")[0] ||
            files
              .find((f) => /\.zip$/i.test(f.name))
              ?.name.replace(/\.zip$/i, "") ||
            "上传的数据集",
        );
        next = await uploadData(form);
      }
      setJob(next);
      setViewerMode("preview");
      await refreshHistory();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      void refreshHistory();
    } finally {
      setBusy(false);
    }
  }

  async function openHistory(item: Job) {
    if (locked) return;
    setJob(item);
    setLog(null);
    setError("");
    if (item.model_url) {
      setModel({
        url: item.model_url,
        name: item.name,
        sample: false,
        images: item.images,
      });
      setViewerMode("model");
    } else setViewerMode("preview");
  }

  const imageCount =
    tab === "sample"
      ? selected?.images || 0
      : files.filter((f) => /\.(png|jpe?g|webp)$/i.test(f.name)).length;
  const archive = files.find((f) => /\.zip$/i.test(f.name));
  const hasCameras =
    tab === "sample" || files.some((f) => f.name === "transforms_train.json");
  const progress = job ? Math.round((job.iteration / job.iterations) * 100) : 0;
  const currentStage = !job
    ? -1
    : job.status === "completed"
      ? 3
      : job.stage === "training"
        ? 2
        : ["prepare", "queue"].includes(job.stage)
          ? 1
          : 0;

  return (
    <div className="app-shell">
      <header className="topbar">
        <a className="brand" href="/">
          <div className="brand-mark">
            <Box size={22} strokeWidth={1.7} />
          </div>
          <strong>
            Gaussian<span>Lab</span>
          </strong>
          <span className="brand-tag">SCIENTIFIC RECONSTRUCTION</span>
        </a>
        <nav>
          <span className="nav-current">重建工作台</span>
          <button onClick={() => setModal("help")}>
            <CircleHelp size={16} />
            使用指南
          </button>
          <button
            className="icon-button"
            aria-label="环境设置"
            onClick={() => setModal("settings")}
          >
            <Settings2 size={18} />
          </button>
        </nav>
      </header>

      <main>
        <div className="page-heading">
          <div>
            <div className="eyebrow">
              <span /> FROM VIEWS TO VOLUME
            </div>
            <h1>让多视角图像，成为三维世界。</h1>
            <p>上传图像、开始重建，以全新视角探索科学模型。</p>
          </div>
          <button
            className={`runtime-pill ${runtime?.ready ? "ready" : ""}`}
            onClick={() => setModal("settings")}
          >
            <span className={runtime?.checking ? "pulse" : ""} />
            <Cpu size={15} />
            {runtime?.checking
              ? "检查训练环境"
              : runtime?.ready
                ? "GPU 训练已就绪"
                : "模型查看已就绪"}
            <ChevronRight size={14} />
          </button>
        </div>

        <div className="workspace">
          <aside className="input-panel card">
            <div className="panel-title">
              <span className="step-num">01</span>
              <h2>输入数据</h2>
              <span className="small-label">INPUT</span>
            </div>
            <div className="segmented">
              <button
                className={tab === "sample" ? "selected" : ""}
                disabled={locked}
                onClick={() => {
                  setTab("sample");
                  if (selected) void selectSample(selected);
                }}
              >
                示例数据
              </button>
              <button
                className={tab === "upload" ? "selected" : ""}
                disabled={locked}
                onClick={() => {
                  setTab("upload");
                  setImages([]);
                  setJob(null);
                  setError("");
                }}
              >
                上传数据
              </button>
            </div>
            {tab === "sample" ? (
              <div className="sample-input">
                <label className="field-label">选择科学模型</label>
                <div className="select-wrap">
                  <select
                    aria-label="选择科学模型"
                    value={selected?.id || ""}
                    disabled={locked}
                    onChange={(e) => {
                      const item = samples.find((s) => s.id === e.target.value);
                      if (item) void selectSample(item);
                    }}
                  >
                    {samples.map((s) => (
                      <option value={s.id} key={s.id}>
                        {s.name}
                      </option>
                    ))}
                  </select>
                  <ChevronDown size={15} />
                </div>
                <div className="input-meta">
                  <span>
                    <Images size={14} />
                    {imageCount} 张训练图片
                  </span>
                  <span className="green-text">
                    <CheckCircle2 size={13} />
                    相机已标定
                  </span>
                </div>
              </div>
            ) : (
              <div
                className={`dropzone ${dragging ? "dragging" : ""}`}
                onDragOver={(e) => {
                  e.preventDefault();
                  setDragging(true);
                }}
                onDragLeave={() => setDragging(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setDragging(false);
                  addFiles(e.dataTransfer.files);
                }}
              >
                <div className="upload-symbol">
                  <Upload size={23} />
                </div>
                <strong>将数据集拖到这里</strong>
                <p>多视角图片与相机参数，或数据集 ZIP</p>
                <div className="upload-actions">
                  <button
                    disabled={locked}
                    onClick={() => imageInput.current?.click()}
                  >
                    选择图片
                  </button>
                  <button
                    disabled={locked}
                    onClick={() => zipInput.current?.click()}
                  >
                    选择 ZIP
                  </button>
                </div>
                <button
                  className="text-button"
                  disabled={locked}
                  onClick={() => folderInput.current?.click()}
                >
                  <FolderOpen size={13} />
                  上传数据集文件夹
                </button>
              </div>
            )}

            <input
              hidden
              ref={imageInput}
              type="file"
              multiple
              accept="image/png,image/jpeg,image/webp"
              onChange={(e) => {
                addFiles(e.target.files);
                e.target.value = "";
              }}
            />
            <input
              hidden
              ref={zipInput}
              type="file"
              accept=".zip"
              onChange={(e) => {
                addFiles(e.target.files, true);
                e.target.value = "";
              }}
            />
            <input
              hidden
              ref={folderInput}
              type="file"
              multiple
              {...({
                webkitdirectory: "",
              } as React.InputHTMLAttributes<HTMLInputElement>)}
              onChange={(e) => {
                addFiles(e.target.files, true);
                e.target.value = "";
              }}
            />
            <input
              hidden
              ref={metadataInput}
              type="file"
              multiple
              accept=".json,.ply"
              onChange={(e) => {
                addFiles(e.target.files);
                e.target.value = "";
              }}
            />

            {archive ? (
              <div className="archive-row">
                <FileArchive size={24} />
                <div>
                  <strong>{archive.name}</strong>
                  <span>
                    {(archive.size / 1024 ** 2).toFixed(1)} MB · 上传后检查数据
                  </span>
                </div>
                <button
                  className="icon-button"
                  disabled={locked}
                  aria-label="移除压缩包"
                  onClick={() => setFiles([])}
                >
                  <X size={15} />
                </button>
              </div>
            ) : (
              <>
                <div className="section-label">
                  <span>
                    多视角图像 <b>{imageCount}</b>
                  </span>
                  {tab === "upload" && files.length > 0 && (
                    <button
                      className="text-button"
                      disabled={locked}
                      onClick={() => setFiles([])}
                    >
                      清空
                    </button>
                  )}
                </div>
                <div className="image-grid">
                  {images.slice(0, 9).map((image, i) => (
                    <div className="image-tile" key={image.url}>
                      <img src={image.url} alt={`输入视角 ${i + 1}`} />
                      <span>{String(i + 1).padStart(2, "0")}</span>
                      {image.file && (
                        <button
                          aria-label={`删除 ${image.name}`}
                          disabled={locked}
                          onClick={() =>
                            setFiles((old) =>
                              old.filter((f) => f !== image.file),
                            )
                          }
                        >
                          <X size={11} />
                        </button>
                      )}
                    </div>
                  ))}
                  {!images.length && (
                    <div className="empty-images">
                      <Images size={23} />
                      <span>待添加多视角图像</span>
                    </div>
                  )}
                </div>
                {imageCount > 9 && (
                  <p className="grid-note">
                    多视角预览，共 {imageCount} 张图片
                  </p>
                )}
              </>
            )}

            {tab === "upload" && !archive && (
              <button
                className={`camera-attachment ${hasCameras ? "attached" : ""}`}
                disabled={locked}
                onClick={() => metadataInput.current?.click()}
              >
                {hasCameras ? <CheckCircle2 size={15} /> : <Plus size={15} />}
                <span>
                  {hasCameras ? "已添加相机参数" : "添加相机参数 / 初始点云"}
                </span>
                <ChevronRight size={14} />
              </button>
            )}
            <div className="settings-group">
              <div className="section-label">
                <span>重建设置</span>
                <Settings2 size={14} />
              </div>
              <label className="field-label" htmlFor="quality">
                训练档位
              </label>
              <div className="select-wrap">
                <select
                  id="quality"
                  value={iterations}
                  disabled={locked}
                  onChange={(e) => setIterations(Number(e.target.value))}
                >
                  <option value={3000}>快速预览 · 3,000 次迭代</option>
                  <option value={7000}>标准重建 · 7,000 次迭代</option>
                  <option value={30000}>精细重建 · 30,000 次迭代</option>
                </select>
                <ChevronDown size={15} />
              </div>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={white}
                  disabled={locked}
                  onChange={(e) => setWhite(e.target.checked)}
                />
                <span>使用白色训练背景</span>
                <span className="small-label">适合科学模型</span>
              </label>
            </div>
            {!runtime?.ready && (
              <div className="environment-note">
                <Cpu size={15} />
                <span>
                  {runtime?.checking
                    ? "正在检查 GPU 训练环境…"
                    : "重新训练需配置 FastGS 环境。"}
                  <button onClick={() => setModal("settings")}>查看配置</button>
                </span>
              </div>
            )}
            <button
              className="start-button"
              disabled={
                locked ||
                !runtime?.ready ||
                (tab === "sample" ? !selected : !files.length)
              }
              onClick={start}
            >
              {busy || activeJob ? (
                <LoaderCircle size={18} className="spin" />
              ) : (
                <Sparkles size={18} />
              )}
              <span>
                {busy
                  ? tab === "upload"
                    ? `上传与校验中 ${uploadProgress}%`
                    : "准备数据中"
                  : activeJob
                    ? "重建进行中"
                    : "开始重建"}
              </span>
              {!locked && <ArrowRight size={17} />}
            </button>
            <p className="input-footnote">数据保存在运行服务的机器上</p>
          </aside>

          <section className="output-column">
            <div className="viewer-card card" id="model-viewer">
              <div className="viewer-heading">
                <div className="panel-title">
                  <span className="step-num">02</span>
                  <h2>{viewerMode === "preview" ? "重建过程" : "三维模型"}</h2>
                  <span className="small-label">
                    {viewerMode === "preview" ? "LIVE PREVIEW" : "3D VIEWER"}
                  </span>
                </div>
                <div className="viewer-status">
                  {viewerMode === "preview" ? (
                    <><span className="status-dot" />{activeJob ? "实时训练预览" : "训练过程记录"}</>
                  ) : model?.sample ? (
                    <>
                      <span className="status-dot" />
                      已有训练结果
                    </>
                  ) : job?.status === "completed" ? (
                    <>
                      <CheckCircle2 size={13} />
                      本次重建结果
                    </>
                  ) : (
                    <>
                      <span className="status-dot" />
                      交互式视图
                    </>
                  )}
                </div>
              </div>
              <div className="viewer-subheading">
                <div>
                  <strong>
                    {viewerMode === "preview"
                      ? job?.name || "准备重建"
                      : model?.name || "等待重建"}
                  </strong>
                  <span>
                    {viewerMode === "preview"
                      ? job?.message || "等待后台任务"
                      : "多视角科学模型重建"}
                  </span>
                </div>
                {job && (
                  <div className="view-tabs">
                    <button
                      className={viewerMode === "model" ? "selected" : ""}
                      onClick={() => setViewerMode("model")}
                    >
                      3D 模型
                    </button>
                    <button
                      className={viewerMode === "preview" ? "selected" : ""}
                      onClick={() => setViewerMode("preview")}
                    >
                      训练预览
                    </button>
                  </div>
                )}
              </div>
              <div className={viewerMode !== "model" ? "hidden-view" : ""}>
                <Viewer
                  url={model?.url || null}
                  name={model?.name || ""}
                  onLoaded={setCount}
                />
              </div>
              {viewerMode === "preview" && (
                <div className="training-preview">
                  {job?.preview_url ? (
                    <>
                      <img
                        src={job.preview_url}
                        alt="当前训练迭代的固定视角渲染"
                      />
                      <span className="preview-caption">
                        固定视角渲染 · {(job.preview_iteration ?? job.iteration).toLocaleString()} 次迭代
                      </span>
                    </>
                  ) : (
                    <div className="preview-empty">
                      {activeJob ? (
                        <LoaderCircle className="spin" size={30} />
                      ) : (
                        <Layers3 size={34} />
                      )}
                      <strong>{job?.message || "等待训练开始"}</strong>
                      <p>
                        {activeJob
                          ? "首张渲染图将在模型加载后显示"
                          : "完成环境配置后，可在这里观察真实重建过程"}
                      </p>
                    </div>
                  )}
                </div>
              )}
              <div className="model-stats">
                <span>
                  <Layers3 size={15} />
                  高斯数量{" "}
                  <strong>
                    {(viewerMode === "preview"
                      ? job?.gaussians
                      : count
                    )?.toLocaleString() || "—"}
                  </strong>
                </span>
                <span>
                  <Images size={15} />
                  输入视角{" "}
                  <strong>
                    {viewerMode === "preview"
                      ? job?.images || "—"
                      : model?.images || "—"}
                  </strong>
                </span>
                <span>
                  <Box size={15} />
                  格式 <strong>3DGS / PLY</strong>
                </span>
                <span className="stats-right">
                  {model?.sample && viewerMode === "model"
                    ? `${model?.size_mb || "—"} MB`
                    : "FastGS"}
                </span>
              </div>
            </div>

            <div className="progress-card card">
              <div className="progress-title">
                <div>
                  <Activity size={17} />
                  <h2>重建进度</h2>
                </div>
                <span className={job?.status === "failed" ? "danger-text" : ""}>
                  {job ? stateName[job.status] || job.status : "等待开始"}
                </span>
              </div>
              <div className="pipeline">
                {["数据检查", "相机准备", "3DGS 训练", "重建完成"].map(
                  (label, i) => (
                    <React.Fragment key={label}>
                      <div
                        className={`pipeline-step ${i < currentStage || currentStage === 3 ? "done" : ""} ${i === currentStage && currentStage !== 3 ? "current" : ""}`}
                      >
                        <div>
                          {i < currentStage || currentStage === 3 ? (
                            <Check size={13} />
                          ) : i === currentStage && activeJob ? (
                            <LoaderCircle className="spin" size={13} />
                          ) : (
                            <span>{i + 1}</span>
                          )}
                        </div>
                        <span>{label}</span>
                      </div>
                      {i < 3 && (
                        <div
                          className={`pipeline-line ${i < currentStage ? "done" : ""}`}
                        />
                      )}
                    </React.Fragment>
                  ),
                )}
              </div>
              <div className="progress-track">
                <div style={{ width: `${progress}%` }} />
              </div>
              <div className="progress-detail">
                <span>
                  {job ? (
                    <>
                      {job.iteration.toLocaleString()} /{" "}
                      {job.iterations.toLocaleString()} 次迭代 <b>·</b>{" "}
                      {progress}%
                      {job.loss !== undefined && (
                        <>
                          {" "}
                          <b>·</b> Loss {job.loss.toFixed(5)}
                        </>
                      )}
                    </>
                  ) : (
                    "开始后显示实时迭代数与训练状态"
                  )}
                </span>
                <span>
                  <Clock3 size={13} />
                  {formatTime(job?.elapsed_seconds || 0)}
                </span>
              </div>
              {job?.initialization === "provided" && (
                <p className="initialization-note">
                  使用数据集提供的初始点云；科学模型示例包含由原始几何生成的点云。
                </p>
              )}
              {job && (
                <div className="job-actions">
                  <button
                    className="text-button"
                    onClick={async () => {
                      try {
                        const data = await api<{ text: string }>(
                          `/api/jobs/${job.id}/log`,
                        );
                        setLog(log === null ? data.text : null);
                      } catch (e) {
                        setError(String(e));
                      }
                    }}
                  >
                    {log === null ? "查看运行日志" : "收起日志"}
                    <ChevronDown size={12} />
                  </button>
                  {activeJob && (
                    <button
                      className="text-button danger-text"
                      onClick={async () => {
                        try {
                          setJob(
                            await api<Job>(`/api/jobs/${job.id}/cancel`, {
                              method: "POST",
                            }),
                          );
                          void refreshHistory();
                        } catch (e) {
                          setError(String(e));
                        }
                      }}
                    >
                      取消任务
                    </button>
                  )}
                </div>
              )}
              {log !== null && <pre className="log-output">{log}</pre>}
            </div>
          </section>
        </div>

        {error && (
          <div role="alert" className="error-banner">
            <XCircle size={18} />
            <span>{error}</span>
            <button
              className="icon-button"
              aria-label="关闭错误提示"
              onClick={() => setError("")}
            >
              <X size={16} />
            </button>
          </div>
        )}

        <section className="library">
          <div className="library-heading">
            <div>
              <h2>探索科学模型</h2>
              <span>从已有结果开始，观察微观结构的不同视角。</span>
            </div>
            <span className="small-label">{samples.length} 个示例模型</span>
          </div>
          <div className="sample-grid">
            {samples.map((item) => (
              <button
                disabled={locked}
                className={`sample-card ${selected?.id === item.id && model?.sample ? "chosen" : ""}`}
                key={item.id}
                onClick={() => void selectSample(item, true)}
              >
                <div className="sample-visual">
                  {item.thumbnail_url && (
                    <img src={item.thumbnail_url} alt={item.name} />
                  )}
                  <span>{item.category}</span>
                  {selected?.id === item.id && model?.sample && (
                    <i>
                      <Check size={12} />
                    </i>
                  )}
                </div>
                <div className="sample-description">
                  <strong>{item.name}</strong>
                  <span>
                    {item.images} 个视角 <b>·</b> {item.size_mb} MB
                    <ArrowRight size={13} />
                  </span>
                </div>
              </button>
            ))}
          </div>
        </section>

        {history.length > 0 && (
          <section className="history card">
            <div className="progress-title">
              <div>
                <Clock3 size={16} />
                <h2>最近任务</h2>
              </div>
              <button
                className="text-button"
                onClick={() => void refreshHistory()}
              >
                <RefreshCw size={13} />
                刷新
              </button>
            </div>
            {history.slice(0, 5).map((item) => (
              <button
                className="history-row"
                disabled={locked}
                onClick={() => void openHistory(item)}
                key={item.id}
              >
                <span>
                  {item.status === "completed" ? (
                    <CheckCircle2 size={16} />
                  ) : (
                    <Activity size={16} />
                  )}
                  {item.name}
                </span>
                <span>
                  {new Date(item.created_at * 1000).toLocaleString("zh-CN", {
                    month: "2-digit",
                    day: "2-digit",
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                </span>
                <span>
                  {stateName[item.status] || item.status}
                  <ChevronRight size={13} />
                </span>
              </button>
            ))}
          </section>
        )}
        <footer>
          <span className="footer-brand">
            <Box size={14} /> Gaussian Lab
          </span>
          <span>以图像为起点，探索科学的另一种维度。</span>
          <span>POWERED BY FASTGS</span>
        </footer>
      </main>

      {modal && (
        <div className="modal-backdrop" onClick={() => setModal(null)}>
          <section
            className="modal card"
            role="dialog"
            aria-modal="true"
            aria-label={modal === "help" ? "使用指南" : "环境设置"}
            onClick={(e) => e.stopPropagation()}
          >
            <button
              className="modal-close icon-button"
              aria-label="关闭弹窗"
              onClick={() => setModal(null)}
            >
              <X size={20} />
            </button>
            <div className="modal-icon">
              {modal === "help" ? <CircleHelp /> : <Cpu />}
            </div>
            <h2>{modal === "help" ? "从多视角到三维模型" : "重建环境"}</h2>
            {modal === "help" ? (
              <>
                <p>
                  选择一个示例可以立即旋转查看已有模型。点击「开始重建」会创建独立的真实训练任务。
                </p>
                <h3>上传自己的数据</h3>
                <p>
                  支持数据集 ZIP 或文件夹，包含多视角图片、
                  <code>transforms_train.json</code>，可选{" "}
                  <code>transforms_test.json</code> 和 <code>points3d.ply</code>
                  。相机位姿使用 Blender / OpenGL 约定。
                </p>
                <p>
                  也可先选择图片，再添加相机参数。参数中的图片路径必须和上传目录一致。仅上传图片时，当前版本会提示补充相机参数；普通照片的自动相机估计尚未接入。
                </p>
                <h3>查看重建过程</h3>
                <p>
                  训练时会更新真实迭代数、Loss 和固定视角渲染图。完成后自动加载
                  3DGS 模型。耗时取决于图片数量、训练档位和 GPU。
                </p>
                <h3>关于科学模型示例</h3>
                <p>
                  示例数据由原始科学模型渲染生成，包含已知相机参数和由原始几何生成的初始点云。训练过程属于已知相机与几何初始化条件下的多视角重建。
                </p>
              </>
            ) : (
              <>
                <div
                  className={`environment-status ${runtime?.ready ? "ready" : ""}`}
                >
                  <span />
                  {runtime?.ready
                    ? "训练可用"
                    : runtime?.checking
                      ? "检查中"
                      : "查看可用，训练环境未就绪"}
                </div>
                <p>{runtime?.message || "无法获取服务状态"}</p>
                <h3>连接现有 FastGS 环境</h3>
                <p>
                  将 <code>FASTGS_PYTHON</code> 设置为已安装 PyTorch、CUDA
                  和项目扩展的 Python
                  可执行文件，再重新启动后端。界面服务使用独立环境，不会替换你的训练环境。
                </p>
                <pre>$env:FASTGS_PYTHON = '你的 FastGS 环境/python.exe'</pre>
                <p>
                  也可以把整个项目放到已配置好的 GPU
                  服务器上运行，通过浏览器访问。详细步骤见项目中的
                  demo/README.md。
                </p>
                <button
                  className="secondary-button"
                  disabled={rechecking}
                  onClick={async () => {
                    setRechecking(true);
                    try {
                      setRuntime(
                        await api<Runtime>("/api/health/recheck", {
                          method: "POST",
                        }),
                      );
                    } catch (e) {
                      setError(String(e));
                    } finally {
                      setRechecking(false);
                    }
                  }}
                >
                  <RefreshCw size={15} className={rechecking ? "spin" : ""} />
                  {rechecking ? "检查中…" : "重新检查环境"}
                </button>
              </>
            )}
          </section>
        </div>
      )}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
