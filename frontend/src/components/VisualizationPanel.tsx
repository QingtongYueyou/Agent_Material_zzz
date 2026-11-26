import React, { Suspense, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  Columns2,
  Copy,
  Cuboid,
  ExternalLink,
  LayoutGrid,
  PanelTopOpen,
  RefreshCw,
} from "lucide-react";
import { CompositionChart, LatticeChart, XrdChart } from "./DataCharts";
import { ThreeDgsMcpViewer } from "./ThreeDgsMcpViewer";
import type { Artifact, StructureSummary, VisualizationPresentation, VisualizationPresentationItem, VizData } from "../types";
import type { ComponentType } from "react";
import type { SplatViewerProps } from "./SplatViewer";
import { resolveSplatAsset } from "../api";

const SplatViewer = React.lazy(() => import("./SplatViewer").then((m) => ({ default: m.SplatViewer as ComponentType<any> })));

const qualities = ["auto", "preview", "balanced", "full", "source"];
const qualityLabels: Record<string, string> = {
  auto: "自动",
  preview: "预览",
  balanced: "均衡",
  full: "完整",
  source: "源文件",
};
type RenderProfile = "performance" | "quality";
type VisualizationTab =
  | { key: "structure"; kind: "structure"; label: string }
  | { key: "mcp-3dgs"; kind: "mcp3dgs"; label: string }
  | { key: string; kind: "presentation"; label: string; presentation: VisualizationPresentation }
  | { key: string; kind: "artifact"; label: string; artifact: Artifact };

export function VisualizationPanel({
  viz,
  artifacts,
  presentation,
  structureSummaries,
}: {
  viz: VizData | null;
  artifacts: Artifact[];
  presentation: VisualizationPresentation | null;
  structureSummaries: StructureSummary[];
}) {
  const [quality, setQuality] = useState("auto");
  const [renderProfile, setRenderProfile] = useState<RenderProfile>("performance");
  const [mcpRefreshKey, setMcpRefreshKey] = useState(0);
  const [localRefreshKey, setLocalRefreshKey] = useState(0);
  const [collectionRefreshKey, setCollectionRefreshKey] = useState(0);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [recommendedQuality, setRecommendedQuality] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState("");

  const tabs = useMemo<VisualizationTab[]>(() => {
    const next: VisualizationTab[] = [];
    if (viz) {
      next.push({ key: "structure", kind: "structure", label: "结构视图" });
      next.push({ key: "mcp-3dgs", kind: "mcp3dgs", label: "MCP 3DGS" });
    }
    if (presentation && presentation.mode !== "single" && presentation.items.length >= 2) {
      next.push({
        key: `presentation:${presentation.id}`,
        kind: "presentation",
        label: presentation.mode === "compare" ? "对比视图" : "组合视图",
        presentation,
      });
    }
    artifacts.forEach((artifact, index) => {
      next.push({
        key: artifactTabKey(artifact),
        kind: "artifact",
        label: artifact.material_label || artifact.source_filename || artifact.title || `Artifact ${index + 1}`,
        artifact,
      });
    });
    return next;
  }, [artifacts, presentation, viz]);

  useEffect(() => {
    setWarnings([]);
    setRecommendedQuality(null);
  }, [viz?.filename]);

  useEffect(() => {
    setActiveTab((current) => {
      const keys = new Set(tabs.map((tab) => tab.key));
      if (current && keys.has(current)) {
        return current;
      }

      const presentationTab = tabs.find((tab) => tab.kind === "presentation");
      if (presentationTab) {
        return presentationTab.key;
      }

      const latestArtifact = getLatestArtifact(artifacts);
      if (latestArtifact) {
        return artifactTabKey(latestArtifact);
      }

      return viz ? "structure" : "";
    });
  }, [artifacts, tabs, viz]);

  // When the structure changes, ask the backend for the recommended render profile.
  useEffect(() => {
    if (!viz?.filename) {
      return;
    }
    let cancelled = false;
    resolveSplatAsset(viz.filename, quality)
      .then((asset) => {
        if (cancelled) {
          return;
        }
        const recommended = asset?.recommended_render_profile;
        setRenderProfile(recommended === "quality" ? "quality" : "performance");
        setWarnings(asset?.warnings ?? []);
        setRecommendedQuality(asset?.recommended_quality ?? null);
      })
      .catch(() => {
        if (cancelled) {
          return;
        }
        setRenderProfile("performance");
        setWarnings([]);
        setRecommendedQuality(null);
      });
    return () => {
      cancelled = true;
    };
  }, [viz?.filename]);

  function handleQualityChange(next: string) {
    if (next === "source") {
      // Resolve source explicitly so the large-file guard uses the exact asset
      // the user is about to load, not the currently selected built variant.
      if (!viz?.filename) {
        return;
      }
      resolveSplatAsset(viz.filename, "source")
        .then((sourceAsset) => {
          const sourceSize = Number(sourceAsset?.file_size_bytes ?? 0);
          const oneGb = 1024 * 1024 * 1024;
          const threeHundredMb = 300 * 1024 * 1024;
          if (!sourceAsset || sourceSize <= 0) {
            window.alert("Unable to resolve the source asset variant. Please confirm it exists in the manifest.");
            return;
          }
          if (sourceSize >= oneGb) {
            window.alert(
              `Source file is ${(sourceSize / 1024 / 1024 / 1024).toFixed(2)} GB. Use full, balanced, or preview instead.`,
            );
            return;
          }
          if (sourceSize >= threeHundredMb) {
            const ok = window.confirm(
              `Source file is ${(sourceSize / 1024 / 1024).toFixed(0)} MB and may freeze the viewer. Continue?`,
            );
            if (!ok) return;
          }
          setQuality(next);
        })
        .catch(() => {
          window.alert("Unable to resolve the source asset variant. Try again later.");
        });
      return;
    }
    setQuality(next);
  }

  const active = tabs.find((tab) => tab.key === activeTab) ?? null;
  const activeArtifact = active?.kind === "artifact" ? active.artifact : null;
  const activePresentation = active?.kind === "presentation" ? active.presentation : null;
  const isStructureActive = active?.kind === "structure";
  const isMcp3dgsActive = active?.kind === "mcp3dgs";
  const isStructureDataActive = isStructureActive || isMcp3dgsActive;
  const hasVisualization = Boolean(viz || artifacts.length > 0);
  const panelClassName = [
    "panel",
    "visual-workspace",
    hasVisualization ? "has-result" : "is-empty",
    activeArtifact ? "active-artifact" : "",
    activePresentation ? "active-presentation" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <section className={panelClassName} aria-label="Visualization explorer">
      <div className="panel-head visual-head">
        <div className="section-title">
          <span className="section-icon outline">
            <Cuboid size={18} />
          </span>
          <h2>可视化工作台</h2>
        </div>
      </div>

      <div className="visual-tools">
        <div className="visual-control-row">
          {tabs.length > 0 ? (
            <div className="segmented visual-tabs workspace-tabs" aria-label="Visualization tabs">
              {tabs.map((tab) => (
                <button
                  type="button"
                  className={activeTab === tab.key ? "active" : ""}
                  aria-pressed={activeTab === tab.key}
                  key={tab.key}
                  onClick={() => setActiveTab(tab.key)}
                  title={tab.label}
                >
                  {tab.kind === "structure" || tab.kind === "mcp3dgs" ? (
                    <Cuboid size={18} />
                  ) : tab.kind === "presentation" ? (
                    tab.presentation.mode === "compare" ? <Columns2 size={18} /> : <LayoutGrid size={18} />
                  ) : (
                    <PanelTopOpen size={18} />
                  )}
                  <span>{tab.label}</span>
                </button>
              ))}
            </div>
          ) : null}
          {isStructureDataActive ? (
            <select
              className="quality-select"
              aria-label="3D asset quality"
              title="选择三维资源质量"
              value={quality}
              onChange={(event) => handleQualityChange(event.target.value)}
            >
              {qualities.map((item) => (
                <option key={item} value={item}>
                  {qualityLabels[item]}
                </option>
              ))}
            </select>
          ) : null}
        </div>
        {isMcp3dgsActive ? (
          <button
            type="button"
            className="viewer-action"
            onClick={() => setMcpRefreshKey((current) => current + 1)}
            title="重新加载 MCP 3DGS 视图"
          >
            <RefreshCw size={16} />
            刷新视图
          </button>
        ) : null}
        {isStructureActive ? (
          <button
            type="button"
            className="viewer-action"
            onClick={() => setLocalRefreshKey((current) => current + 1)}
            title="重新加载结构视图"
          >
            <RefreshCw size={16} />
            刷新视图
          </button>
        ) : null}
        {activePresentation ? (
          <button
            type="button"
            className="viewer-action"
            onClick={() => setCollectionRefreshKey((current) => current + 1)}
            title="重新加载全部对比视图"
          >
            <RefreshCw size={16} />
            刷新视图
          </button>
        ) : null}
      </div>

      <div className="viewer-frame">
        {isStructureDataActive && warnings.length > 0 ? (
          <div className="visual-warnings" role="alert">
            {warnings.map((w) => (
              <span key={w}>Warning: {w}</span>
            ))}
          </div>
        ) : null}
        {!active ? (
          <EmptyVisualization />
        ) : activePresentation ? (
          <VisualizationCollection
            presentation={activePresentation}
            artifacts={artifacts}
            refreshKey={collectionRefreshKey}
            structureSummaries={structureSummaries}
          />
        ) : activeArtifact ? (
          <VisualizationArtifactFrame artifact={activeArtifact} />
        ) : isMcp3dgsActive && viz ? (
          <ThreeDgsMcpViewer viz={viz} quality={quality} renderProfile={renderProfile} refreshKey={mcpRefreshKey} />
        ) : isStructureActive && viz ? (
          <Suspense fallback={<div className="viewer-empty"><RefreshCw size={24} className="spin" /><span>正在加载结构视图...</span></div>}>
            {React.createElement(SplatViewer as ComponentType<SplatViewerProps>, { viz, quality, renderProfile, refreshKey: localRefreshKey })}
          </Suspense>
        ) : (
          <EmptyVisualization />
        )}
      </div>

      {isStructureDataActive && viz ? (
        <div className="analysis-cards" aria-label="Structure data summary">
          <LatticeChart data={viz.lattice} />
          <CompositionChart data={viz.composition} />
          <XrdChart data={viz.xrd} />
        </div>
      ) : null}
    </section>
  );
}

function VisualizationCollection({
  presentation,
  artifacts,
  refreshKey,
  structureSummaries,
}: {
  presentation: VisualizationPresentation;
  artifacts: Artifact[];
  refreshKey: number;
  structureSummaries: StructureSummary[];
}) {
  const artifactsById = new Map(artifacts.map((artifact) => [artifact.id, artifact]));
  const comparisonItems = presentation.items.slice(0, 2).map((item) => ({
    item,
    artifact: item.artifact_id ? artifactsById.get(item.artifact_id) : undefined,
  })).map(({ item, artifact }, index) => ({
    item,
    artifact,
    summary: findStructureSummary(item, artifact, index, structureSummaries),
  }));
  const structureRows = [
    { label: "化学式", value: (summary: StructureSummary | null) => summary?.formula || "暂无数据" },
    { label: "Materials Project ID", value: (summary: StructureSummary | null) => summary?.mp_id || "暂无数据" },
    { label: "晶系", value: (summary: StructureSummary | null) => formatCrystalSystem(summary?.crystal_system) },
    { label: "空间群", value: (summary: StructureSummary | null) => formatSpaceGroup(summary) },
    { label: "晶格常数", value: (summary: StructureSummary | null) => formatLattice(summary) },
    { label: "CIF 原子数", value: (summary: StructureSummary | null) => formatAtomCount(summary) },
  ];
  const hasStructureSummaries = comparisonItems.some(({ summary }) => summary !== null);

  return (
    <div className="visual-presentation-shell" aria-label={presentation.title || "多图可视化"}>
      <div className={`visual-presentation-grid mode-${presentation.mode}`}>
        {presentation.items.map((item, index) => {
          const artifact = item.artifact_id ? artifactsById.get(item.artifact_id) : undefined;
          return (
            <div className="visual-presentation-tile" key={`${item.file_id}-${item.intent}-${index}-${refreshKey}`}>
              {artifact ? (
                <VisualizationArtifactFrame artifact={artifact} displayLabel={item.label} />
              ) : (
                <div className="visual-presentation-error" role="alert">
                  <AlertTriangle size={24} />
                  <strong>{item.label || `视图 ${index + 1}`}</strong>
                  <span>{item.error || "该视图未能生成，请重试。"}</span>
                </div>
              )}
            </div>
          );
        })}
      </div>
      {presentation.mode === "compare" ? (
        <div className="comparison-context" aria-label="对比上下文">
          <div className="comparison-context-head">
            <strong>结构对比摘要</strong>
            <span>结构差异由 Agent 结合两侧视图给出</span>
          </div>
          {hasStructureSummaries ? <div className="comparison-table" role="table" aria-label="结构对比摘要">
            <div className="comparison-table-row comparison-table-head" role="row">
              <span role="columnheader">指标</span>
              {comparisonItems.map(({ item }, index) => (
                <strong role="columnheader" key={`${item.file_id}-head`}>{item.label || `材料 ${index + 1}`}</strong>
              ))}
            </div>
            {structureRows.map((row) => (
              <div className="comparison-table-row" role="row" key={row.label}>
                <span role="rowheader">{row.label}</span>
                {comparisonItems.map(({ item, summary }) => (
                  <strong role="cell" key={`${item.file_id}-${row.label}`}>{row.value(summary)}</strong>
                ))}
              </div>
            ))}
          </div> : (
            <div className="comparison-summary-empty" role="status">
              当前任务未返回结构摘要。请重启服务后重新执行本次对比。
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}

function findStructureSummary(
  item: VisualizationPresentationItem,
  artifact: Artifact | undefined,
  index: number,
  summaries: StructureSummary[],
): StructureSummary | null {
  return summaries.find((summary) => summary.file_id === item.file_id)
    ?? summaries.find((summary) => Boolean(artifact?.source_filename) && summary.filename === artifact?.source_filename)
    ?? summaries[index]
    ?? null;
}

function formatCrystalSystem(value?: string | null): string {
  if (!value) {
    return "暂无数据";
  }
  const labels: Record<string, string> = {
    cubic: "立方",
    hexagonal: "六方",
    tetragonal: "四方",
    orthorhombic: "正交",
    trigonal: "三方",
    monoclinic: "单斜",
    triclinic: "三斜",
  };
  const normalized = value.toLowerCase();
  return labels[normalized] ? `${labels[normalized]}（${value}）` : value;
}

function formatSpaceGroup(summary: StructureSummary | null): string {
  if (!summary?.spacegroup_symbol) {
    return "暂无数据";
  }
  return summary.spacegroup_number
    ? `${summary.spacegroup_symbol}（No. ${summary.spacegroup_number}）`
    : summary.spacegroup_symbol;
}

function formatLattice(summary: StructureSummary | null): string {
  const lattice = summary?.lattice
    ?.filter((item) => ["a", "b", "c"].includes(item.parameter.toLowerCase()) && typeof item.value === "number")
    .map((item) => `${item.parameter} ${Number(item.value).toFixed(3)}`);
  return lattice?.length ? `${lattice.join(" · ")} Å` : "暂无数据";
}

function formatAtomCount(summary: StructureSummary | null): string {
  const counts = summary?.composition?.map((item) => item.count).filter((value): value is number => typeof value === "number");
  if (!counts?.length) {
    return "暂无数据";
  }
  const total = counts.reduce((sum, value) => sum + value, 0);
  return Number.isInteger(total) ? String(total) : total.toFixed(2);
}

function VisualizationArtifactFrame({
  artifact,
  displayLabel,
}: {
  artifact: Artifact;
  displayLabel?: string;
}) {
  const [refreshKey, setRefreshKey] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [timedOut, setTimedOut] = useState(false);
  const [errored, setErrored] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setLoaded(false);
    setTimedOut(false);
    setErrored(false);
  }, [artifact.render_url, refreshKey]);

  useEffect(() => {
    if (loaded) {
      return;
    }
    const timer = window.setTimeout(() => {
      setTimedOut(true);
    }, 12000);

    return () => window.clearTimeout(timer);
  }, [artifact.render_url, loaded, refreshKey]);

  const status = useMemo(() => {
    if (errored || timedOut) {
      return "Embedding may be blocked. Open in a new window.";
    }
    if (!loaded) {
      return "Loading MCP view...";
    }
    return formatExpiry(artifact.expires_at);
  }, [artifact.expires_at, errored, loaded, timedOut]);

  async function copyLink() {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard unavailable");
      }
      await navigator.clipboard.writeText(artifact.render_url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1400);
    } catch {
      setCopied(false);
      window.prompt("Copy link", artifact.render_url);
    }
  }

  return (
    <div className="artifact-workspace">
      <header className="artifact-workspace-head">
        <div className="artifact-title-block">
          <h3>{displayLabel || artifact.material_label || artifact.source_filename || artifact.title || "MCP Visualization"}</h3>
          <p>
            {artifact.intent ? <span>{artifact.intent}</span> : null}
            {artifact.source_filename ? <span>{artifact.source_filename}</span> : null}
          </p>
        </div>
        <div className="artifact-actions">
          <a
            href={artifact.render_url}
            target="_blank"
            rel="noreferrer"
            className="artifact-icon-button"
            aria-label="Open in new window"
            title="Open in new window"
          >
            <ExternalLink size={16} />
          </a>
          <button
            type="button"
            className="artifact-icon-button"
            onClick={() => void copyLink()}
            aria-label="Copy link"
            title="Copy link"
          >
            {copied ? <Check size={16} /> : <Copy size={16} />}
          </button>
          <button
            type="button"
            className="artifact-icon-button"
            onClick={() => setRefreshKey((current) => current + 1)}
            aria-label="Refresh iframe"
            title="Refresh iframe"
          >
            <RefreshCw size={16} />
          </button>
        </div>
      </header>

      <div className="artifact-workspace-frame">
        {!loaded ? <div className="artifact-loading">Loading...</div> : null}
        {errored || timedOut ? (
          <div className="artifact-fallback" role="alert">
            <AlertTriangle size={18} />
            <span>Embedding may be blocked. Open in a new window.</span>
          </div>
        ) : null}
        <iframe
          key={`${artifact.id}-${refreshKey}`}
          title={artifact.title || artifact.id}
          src={artifact.render_url}
          onLoad={() => setLoaded(true)}
          onError={() => setErrored(true)}
          sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-downloads"
        />
      </div>

      <footer className="artifact-workspace-footer">
        <span className={errored || timedOut ? "artifact-status warning" : "artifact-status"}>{status}</span>
        {artifact.warnings?.length ? (
          <div className="artifact-warnings">
            {artifact.warnings.map((warning) => (
              <span key={warning}>{warning}</span>
            ))}
          </div>
        ) : null}
      </footer>
    </div>
  );
}

function artifactTabKey(artifact: Artifact): string {
  return `artifact:${artifact.id}`;
}

function getLatestArtifact(artifacts: Artifact[]): Artifact | null {
  if (artifacts.length === 0) {
    return null;
  }

  return artifacts.reduce((latest, artifact) => {
    const latestCreatedAt = latest.created_at ?? Number.NEGATIVE_INFINITY;
    const artifactCreatedAt = artifact.created_at ?? Number.NEGATIVE_INFINITY;
    if (artifactCreatedAt === latestCreatedAt) {
      return artifact;
    }
    return artifactCreatedAt > latestCreatedAt ? artifact : latest;
  }, artifacts[0]);
}

function formatExpiry(expiresAt?: number): string {
  if (typeof expiresAt !== "number") {
    return "MCP URL loaded";
  }

  const remaining = Math.max(0, Math.floor(expiresAt - Date.now() / 1000));
  if (remaining <= 0) {
    return "MCP URL has expired. Refresh or regenerate it.";
  }

  const minutes = Math.floor(remaining / 60);
  const seconds = remaining % 60;
  return minutes > 0 ? `Expires in ${minutes}m ${seconds}s` : `Expires in ${seconds}s`;
}

function EmptyVisualization() {
  return (
    <div className="empty-visual-scene">
      <div className="empty-cube" aria-hidden="true">
        <span className="cube-top" />
        <span className="cube-back" />
        <span className="cube-floor" />
        <span className="data-cloud cloud-one" />
        <span className="data-cloud cloud-two" />
        <span className="data-cloud cloud-three" />
        <span className="neural-chip" />
        {Array.from({ length: 26 }, (_, index) => (
          <i key={index} className={`dot dot-${index + 1}`} />
        ))}
      </div>
      <div className="viewer-empty-copy">
        <strong>Select a structure to open the 3DGS viewer</strong>
        <span>The MCP viewer will load an isolated render session by default.</span>
      </div>
    </div>
  );
}
