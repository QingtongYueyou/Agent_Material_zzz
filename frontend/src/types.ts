export type Role = "user" | "assistant";

export type StepStatus = "running" | "success" | "failed" | "skipped" | "pending";

export interface ChatMessage {
  id: string;
  role: Role;
  content: string;
  streaming?: boolean;
}

export interface StepRow {
  id: string;
  step_name: string;
  status: StepStatus;
  latency_ms?: number;
  error_message?: string | null;
  fallback_used?: boolean;
}

export interface LatticeRecord {
  parameter: string;
  value: number | null;
  unit: string | null;
}

export interface CompositionRecord {
  element: string;
  count: number | null;
  fraction: number | null;
}

export interface XrdRecord {
  two_theta: number | null;
  intensity: number | null;
  hkl: string | null;
}

export interface VizData {
  filename: string;
  cif_path?: string;
  lattice: LatticeRecord[];
  composition: CompositionRecord[];
  xrd: XrdRecord[];
}

export interface StructureSummary {
  file_id?: string | null;
  filename?: string | null;
  mp_id?: string | null;
  formula?: string | null;
  crystal_system?: string | null;
  spacegroup_symbol?: string | null;
  spacegroup_number?: number | null;
  lattice: LatticeRecord[];
  composition: CompositionRecord[];
}

export interface UploadedFile {
  file_id: string;
  filename: string;
  extension: string;
  mime_type?: string | null;
  size_bytes: number;
  sha256?: string;
  created_at: number;
}

export interface Artifact {
  id: string;
  kind: "mcp_visualization";
  title: string;
  intent: string;
  display: "iframe";
  render_url: string;
  created_at?: number;
  expires_at?: number;
  source_file_id?: string;
  source_filename?: string;
  material_label?: string;
  warnings?: string[];
}

export type VisualizationPresentationMode = "single" | "compare" | "gallery";

export interface VisualizationPresentationItem {
  artifact_id?: string | null;
  file_id: string;
  intent: string;
  label: string;
  status: "success" | "failed";
  error?: string;
}

export interface VisualizationPresentation {
  id: string;
  mode: VisualizationPresentationMode;
  layout: "focus" | "side_by_side" | "grid";
  title: string;
  items: VisualizationPresentationItem[];
}

export interface WorkflowEvent {
  type: "step_start" | "step_end" | "final" | "error";
  step?: string;
  status?: StepStatus;
  latency_ms?: number;
  error?: string | null;
  fallback_used?: boolean;
  answer?: string;
  trace_id?: string;
  viz?: VizData | null;
  artifacts?: Artifact[];
  presentation?: VisualizationPresentation | null;
  structure_summaries?: StructureSummary[];
  detail?: string;
  error_type?: string;
}

export interface HealthResponse {
  ok: boolean;
  service?: string;
  mode?: string;
  asset_pipeline?: Record<string, unknown>;
  mcp?: {
    enabled?: boolean;
    refresh_skew_sec?: number;
  };
}

export interface McpRenderResponse {
  ok: boolean;
  render_url?: string;
  created_at?: number;
  expires_at?: number;
  ttl_sec?: number;
  source?: string;
  filename?: string;
}

export interface ThreeDgsRenderResponse {
  ok: boolean;
  source: "3dgs:mcp";
  session_id: string;
  render_url: string;
  created_at: number;
  expires_at: number;
  ttl_sec: number;
  asset: SplatAsset;
}

export interface AssetPipelineStatus {
  enabled?: boolean;
  running?: boolean;
  variant?: string;
  spark_root_exists?: boolean;
  pending_count?: number;
  active_asset?: string;
  summary?: {
    built?: number;
    errors?: number;
  };
}

export interface SplatAsset {
  asset_id: string;
  variant_name: string;
  source_kind: string;
  manifest_name: string;
  selection_note: string;
  model_url: string;
  model_name: string;
  model_format: string;
  vertex_count: number | null;
  vertex_count_label: string;
  file_size_bytes: number;
  file_mtime: number;
  is_large_model: boolean;
  enable_lod: boolean;
  enable_paged: boolean;
  lod_mode_label: string;
  view_bounds?: {
    center?: number[];
    radius?: number;
  } | null;
  recommended_quality?: "preview" | "balanced" | "full" | "source" | null;
  recommended_render_profile?: "performance" | "quality" | null;
  warnings?: string[];
}

export type ReconstructionStatus =
  | "uploading"
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface ReconstructionJob {
  id: string;
  name: string;
  iterations: number;
  iteration: number;
  white_background: boolean;
  status: ReconstructionStatus;
  stage: string;
  message: string;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  images: number;
  train_images?: number;
  total_images?: number;
  has_test?: boolean;
  initialization?: "provided" | "random";
  elapsed_seconds?: number;
  loss?: number;
  gaussians?: number;
  preview_iteration?: number;
  preview_url?: string;
  model_url?: string;
}

export interface ReconstructionHealth {
  ok: boolean;
  version: string;
  pipeline: string;
  training: {
    ready: boolean;
    checking?: boolean;
    message: string;
    python?: string;
  };
}
