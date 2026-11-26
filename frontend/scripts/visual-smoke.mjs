import fs from "node:fs/promises";
import path from "node:path";
import { chromium } from "playwright-core";

const rootDir = path.resolve(import.meta.dirname, "..");
const repoRoot = path.resolve(rootDir, "..");
const resultsDir = path.join(rootDir, "test-results");
const appUrl = process.env.APP_URL || "http://127.0.0.1:5173";
const edgePath =
  process.env.EDGE_PATH || "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";

const smokeAssetName = "mp-1661648_LiFePO4";
const smokeSplatRoot = path.join(repoRoot, "static", "splat_files");
const smokeAssetDir = path.join(smokeSplatRoot, "derived", smokeAssetName);
const smokeManifestPath = path.join(smokeAssetDir, `${smokeAssetName}.manifest.json`);
const minNonBlankCanvasRatio = 0.001;
const smokeReconstructionJobId = "smoke-reconstruction-job";
const smokeReconstructionModelUrl = `/api/reconstruction/jobs/${smokeReconstructionJobId}/model.ply`;

await fs.mkdir(resultsDir, { recursive: true });

const browser = await chromium.launch({
  executablePath: edgePath,
  headless: true,
});

try {
  await checkAppViewport("desktop", { width: 1366, height: 768 });
  await checkAppViewport("mobile", { width: 390, height: 844 });
  await checkReconstructionWorkspace();
  await checkReconstructionStageMetrics();
  await checkComparisonWorkspace("comparison-desktop", { width: 1440, height: 900 });
  await checkComparisonWorkspace("comparison-mobile", { width: 390, height: 844 });
  await checkSparkCanvas();
  console.log("visual smoke passed");
} finally {
  await browser.close();
}

async function checkReconstructionWorkspace() {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await installBackendMocks(page);
  await page.goto(appUrl, { waitUntil: "networkidle", timeout: 30_000 });
  await page.getByRole("button", { name: /三维重建/ }).click();
  await page.getByRole("heading", { name: "重建数据集" }).waitFor();

  const layout = await page.evaluate(() => ({
    width: document.documentElement.clientWidth,
    scrollWidth: document.documentElement.scrollWidth,
    hasDatasetUpload: document.body.textContent?.includes("上传带相机参数的数据集") ?? false,
    hasFastGsFlow: document.body.textContent?.includes("重建流程") ?? false,
  }));
  if (!layout.hasDatasetUpload || !layout.hasFastGsFlow) {
    throw new Error("reconstruction workspace is missing the dataset upload or FastGS pipeline UI");
  }
  if (layout.scrollWidth > layout.width + 1) {
    throw new Error(`reconstruction: horizontal overflow ${layout.scrollWidth} > ${layout.width}`);
  }
  await page.screenshot({ path: path.join(resultsDir, "reconstruction-integrated.png"), fullPage: true });
  await page.close();
}

async function checkReconstructionStageMetrics() {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const metricSink = [];
  await installBackendMocks(page, metricSink);
  await installReconstructionJobMocks(page);
  await page.goto(appUrl, { waitUntil: "networkidle", timeout: 30_000 });
  await page.getByRole("button", { name: /三维重建/ }).click();
  await page.getByRole("heading", { name: "重建数据集" }).waitFor();

  // 塞一个内存构造的 ZIP，让数据集进入就绪状态。
  await page.locator('input[accept*=".zip"]').setInputFiles({
    name: "smoke-dataset.zip",
    mimeType: "application/zip",
    buffer: Buffer.from([0x50, 0x4b, 0x03, 0x04, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
  });
  await page.getByRole("button", { name: /开始重建/ }).click();

  const resultViewer = page.locator(".reconstruction-result-viewer");
  await resultViewer.waitFor({ state: "visible", timeout: 60_000 });
  await page.getByRole("button", { name: "模型展示", pressed: true }).waitFor();
  await page.getByRole("button", { name: "自动旋转" }).waitFor();
  if (await page.locator(".reconstruction-result-viewer .perf-panel").count()) {
    throw new Error("reconstruction model view still shows the diagnostic panel");
  }

  const canvas = page.locator(".reconstruction-result-viewer .splat-canvas");
  await canvas.waitFor({ state: "visible", timeout: 60_000 });
  const canvasBox = await canvas.boundingBox();
  if (!canvasBox) {
    throw new Error("reconstruction result canvas has no bounding box");
  }
  const metricSelector = ".reconstruction-result-viewer .model-metrics";
  const metric = page.locator(metricSelector);
  await resultViewer.getByText("渲染时间", { exact: true }).waitFor();
  await page.waitForFunction(selector => Number(document.querySelector(selector)?.getAttribute("data-sample-id")) > 0, metricSelector);
  const sampleId = async () => Number(await metric.getAttribute("data-sample-id"));
  const waitForNewSample = async previous => page.waitForFunction(
    ({ selector, previous }) => Number(document.querySelector(selector)?.getAttribute("data-sample-id")) > previous,
    { selector: metricSelector, previous },
  );
  const waitForIdle = async () => {
    let previous = await sampleId();
    let stableChecks = 0;
    for (let attempt = 0; attempt < 30; attempt++) {
      await page.waitForTimeout(500);
      const current = await sampleId();
      stableChecks = current === previous ? stableChecks + 1 : 0;
      if (stableChecks >= 3) return current;
      previous = current;
    }
    throw new Error("unchanged scene keeps replacing the final render time");
  };
  const dragStart = { x: canvasBox.x + canvasBox.width * 0.3, y: canvasBox.y + canvasBox.height * 0.3 };
  const idleId = await waitForIdle();
  await page.mouse.move(dragStart.x, dragStart.y);
  await page.mouse.down();
  await page.waitForTimeout(1200);
  if (await sampleId() !== idleId) throw new Error("stationary hold changed render timing");
  await page.mouse.move(dragStart.x + 40, dragStart.y + 24, { steps: 4 });
  await waitForNewSample(idleId);
  const rotateText = await metric.locator("strong").innerText();
  const firstDragId = await waitForIdle();
  await page.waitForTimeout(1000);
  await page.mouse.move(dragStart.x + 60, dragStart.y + 32, { steps: 4 });
  await waitForNewSample(firstDragId); // A long drag continues to report independent frames.
  const laterDragMs = parseFloat(await metric.locator("strong").innerText());
  if (!(laterDragMs >= 0 && laterDragMs < 1000)) throw new Error("long hold leaked into the tiny-fixture frame time");
  await page.mouse.up();
  const beforeWheel = await waitForIdle();
  await page.mouse.move(canvasBox.x + canvasBox.width / 2, canvasBox.y + canvasBox.height / 2);
  await page.mouse.wheel(0, -120);
  await waitForNewSample(beforeWheel);
  const zoomText = await metric.locator("strong").innerText();
  await waitForIdle();
  const finalText = await metric.locator("strong").innerText();
  await page.waitForTimeout(700);
  if (await metric.locator("strong").innerText() !== finalText) throw new Error("final result was not retained");
  if (await resultViewer.locator(".fps-display, .perf-summary").count()
    || await resultViewer.getByText("交互延时", { exact: true }).count()
    || await resultViewer.getByText("平均渲染时间", { exact: true }).count()
    || await resultViewer.getByText("渲染次数", { exact: true }).count()) {
    throw new Error("extra performance metrics still visible");
  }
  if (metricSink.some(p => p?.interaction_type)) throw new Error("new rendering samples were written as old interaction latency");
  console.log("Camera-to-render timing:", JSON.stringify({ rotate: rotateText, zoom: zoomText, laterDragMs, retained: finalText }));
  // Delay actual Spark asynchronous sort readback, not the metric callbacks.
  // The measured update must include this work outside renderer.render().
  await page.evaluate(async () => {
    const url = performance.getEntriesByType("resource").find(entry => entry.name.includes("/@sparkjsdev_spark.js"))?.name;
    if (!url) throw new Error("Spark module URL not found");
    const { SparkRenderer } = await import(url);
    const original = SparkRenderer.prototype.readbackDepth;
    SparkRenderer.prototype.readbackDepth = async function (...args) {
      await new Promise(resolve => setTimeout(resolve, 120));
      return original.apply(this, args);
    };
    window.restoreSortForTest = () => { SparkRenderer.prototype.readbackDepth = original; };
  });
  try {
    const beforeDelayed = await sampleId();
    await page.mouse.down();
    await page.mouse.move(dragStart.x + 100, dragStart.y + 60);
    await waitForNewSample(beforeDelayed);
    await waitForIdle();
    const delayedMs = parseFloat(await metric.locator("strong").innerText());
    if (!(delayedMs >= 120)) throw new Error("asynchronous sorting was omitted from camera-to-render timing: " + delayedMs);
    console.log("Delayed Spark sort included:", delayedMs, "ms");
    await page.mouse.up();
  } finally {
    await page.evaluate(() => { window.restoreSortForTest(); delete window.restoreSortForTest; });
  }
  await page.screenshot({ path: path.join(resultsDir, "reconstruction-model-view.png"), fullPage: true });
  await page.close();
}

async function checkAppViewport(name, viewport) {
  const page = await browser.newPage({ viewport });
  await installBackendMocks(page);
  await page.goto(appUrl, { waitUntil: "networkidle", timeout: 30_000 });
  await page.screenshot({ path: path.join(resultsDir, `${name}.png`), fullPage: true });

  const layout = await page.evaluate(() => ({
    width: document.documentElement.clientWidth,
    scrollWidth: document.documentElement.scrollWidth,
    title: document.querySelector("h1")?.textContent?.trim() || "",
  }));

  if (!layout.title) {
    throw new Error(`${name}: app title not rendered`);
  }
  if (layout.scrollWidth > layout.width + 1) {
    throw new Error(`${name}: horizontal overflow ${layout.scrollWidth} > ${layout.width}`);
  }

  await page.close();
}

async function checkComparisonWorkspace(name, viewport) {
  const page = await browser.newPage({ viewport });
  await installBackendMocks(page);
  const artifacts = ["a", "b"].map((suffix, index) => ({
    id: `artifact-${suffix}`,
    kind: "mcp_visualization",
    title: "结构可视化",
    intent: "structure",
    display: "iframe",
    render_url: `/__comparison_view__/${suffix}`,
    source_file_id: `file-${suffix}`,
    source_filename: `material-${suffix}.cif`,
    material_label: `材料 ${index === 0 ? "A" : "B"}`,
  }));
  const comparisonAnswer = [
    "## 金刚石 vs 石墨：结构对比",
    "两者化学式均为 C，但晶体结构与宏观性质明显不同。",
    "### 基本信息对照",
    [
      "| 项目 | 金刚石 | 石墨 |",
      "| --- | --- | --- |",
      "| 晶系 | 立方 | 六方 |",
      "| 典型空间群 | Fd-3m | P6₃/mmc |",
      "| 碳原子杂化 | sp³ | sp² |",
      "| 主要结构 | 三维共价网络 | 层状六元环网络 |",
    ].join("\n"),
    "### 结构差异",
    "- **连接方式：** 金刚石中每个碳连接四个近邻，石墨中每个碳连接三个近邻。",
    "- **空间维度：** 金刚石形成连续三维骨架，石墨形成易滑移的二维层状结构。",
    "- **力学性质：** 三维网络使金刚石硬度高，层间弱作用使石墨质软。",
    "- **电子性质：** 石墨层内存在离域电子，导电能力明显高于金刚石。",
    "### 观察建议",
    "1. 旋转两侧视图，比较配位数与键角。",
    "2. 对齐相同观察方向，检查三维网络和层间间距。",
    "3. 结合下方来源信息确认结构文件与渲染状态。",
    "### 补充说明",
    "- 金刚石的四面体配位使局部键角接近 109.5°。",
    "- 石墨的平面三角配位使层内键角接近 120°。",
    "- 金刚石结构在三个空间方向均由强共价键连接。",
    "- 石墨相邻层之间主要依赖较弱的层间作用。",
    "- 两种结构的差异不能仅通过化学式判断。",
    "- 对比结论应同时结合结构视图与来源文件。",
    "### 对比结论",
    "尽管元素组成相同，成键方式和结构维度仍会主导材料的力学与电子性质。",
  ].join("\n\n");
  const finalEvent = {
    type: "final",
    answer: comparisonAnswer,
    trace_id: "comparison-smoke",
    viz: null,
    artifacts,
    presentation: {
      id: "presentation-smoke",
      mode: "compare",
      layout: "side_by_side",
      title: "材料 A 与材料 B 结构对比",
      items: artifacts.map((artifact) => ({
        artifact_id: artifact.id,
        file_id: artifact.source_file_id,
        intent: artifact.intent,
        label: artifact.material_label,
        status: "success",
      })),
    },
    structure_summaries: [
      {
        file_id: "file-a",
        filename: "material-a.cif",
        mp_id: "mp-66",
        formula: "C",
        crystal_system: "cubic",
        spacegroup_symbol: "Fd-3m",
        spacegroup_number: 227,
        lattice: ["a", "b", "c"].map((parameter) => ({ parameter, value: 3.567, unit: "Angstrom" })),
        composition: [{ element: "C", count: 2, fraction: 1 }],
      },
      {
        file_id: "file-b",
        filename: "material-b.cif",
        mp_id: "mp-48",
        formula: "C",
        crystal_system: "hexagonal",
        spacegroup_symbol: "P6₃/mmc",
        spacegroup_number: 194,
        lattice: [
          { parameter: "a", value: 2.461, unit: "Angstrom" },
          { parameter: "b", value: 2.461, unit: "Angstrom" },
          { parameter: "c", value: 6.708, unit: "Angstrom" },
        ],
        composition: [{ element: "C", count: 4, fraction: 1 }],
      },
    ],
  };
  await page.route("**/api/chat/stream", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: `data: ${JSON.stringify(finalEvent)}\n\n`,
    });
  });

  await page.goto(appUrl, { waitUntil: "networkidle", timeout: 30_000 });
  await page.locator('.input-shell input:not([type="file"])').fill("对比这两个材料的结构");
  await page.getByRole("button", { name: "发送" }).click();
  const frames = page.locator(".visual-presentation-grid.mode-compare iframe");
  await frames.first().waitFor({ state: "visible", timeout: 15_000 });
  if (await frames.count() !== 2) {
    throw new Error(`${name}: expected two comparison frames`);
  }

  const answerTable = page.locator(".answer-card .markdown-body table");
  await answerTable.waitFor({ state: "visible", timeout: 15_000 });
  if (await answerTable.count() !== 1) {
    throw new Error(`${name}: markdown comparison table was not rendered`);
  }
  await page.locator(".answer-card:not(.streaming)").waitFor({ state: "visible", timeout: 20_000 });

  const structureSummaryText = await page.locator(".comparison-table").innerText();
  if (!structureSummaryText.includes("Fd-3m") || !structureSummaryText.includes("3.567")) {
    throw new Error(`${name}: structure summary does not contain parsed structure facts`);
  }

  if (viewport.width > 860) {
    const scrollState = await page.locator(".answer-card .markdown-body").evaluate((node) => {
      const element = node;
      const before = element.scrollTop;
      element.scrollTop = element.scrollHeight;
      const after = element.scrollTop;
      element.scrollTop = before;
      return { clientHeight: element.clientHeight, scrollHeight: element.scrollHeight, after };
    });
    if (scrollState.scrollHeight <= scrollState.clientHeight || scrollState.after <= 0) {
      throw new Error(
        `${name}: long answer is not vertically scrollable (${scrollState.scrollHeight}/${scrollState.clientHeight}, scrollTop=${scrollState.after})`,
      );
    }

    const sourceScrollState = await page.locator(".data-summary-panel .summary-body").evaluate((node) => {
      const element = node;
      const originalStyle = element.getAttribute("style");
      element.style.flex = "0 0 120px";
      element.style.height = "120px";
      const overflowY = getComputedStyle(element).overflowY;
      element.scrollTop = element.scrollHeight;
      const state = {
        overflowY,
        clientHeight: element.clientHeight,
        scrollHeight: element.scrollHeight,
        scrollTop: element.scrollTop,
      };
      if (originalStyle === null) {
        element.removeAttribute("style");
      } else {
        element.setAttribute("style", originalStyle);
      }
      return state;
    });
    if (
      sourceScrollState.overflowY !== "auto"
      || sourceScrollState.scrollHeight <= sourceScrollState.clientHeight
      || sourceScrollState.scrollTop <= 0
    ) {
      throw new Error(
        `${name}: data source panel is not vertically scrollable `
        + `(${sourceScrollState.overflowY}, ${sourceScrollState.scrollHeight}/${sourceScrollState.clientHeight}, `
        + `scrollTop=${sourceScrollState.scrollTop})`,
      );
    }
  }

  const boxes = await frames.evaluateAll((nodes) => nodes.map((node) => {
    const box = node.getBoundingClientRect();
    return { x: box.x, y: box.y, width: box.width, height: box.height };
  }));
  if (viewport.width > 860) {
    if (Math.abs(boxes[0].y - boxes[1].y) > 2 || boxes[1].x <= boxes[0].x) {
      throw new Error(`${name}: comparison frames are not side by side`);
    }
  } else if (boxes[1].y <= boxes[0].y) {
    throw new Error(`${name}: comparison frames are not stacked on mobile`);
  }

  await page.screenshot({ path: path.join(resultsDir, `${name}.png`), fullPage: true });
  await page.close();
}

async function checkSparkCanvas() {
  const url = `${appUrl}?demoViz=${encodeURIComponent(`${smokeAssetName}.cif`)}&smokePixelCheck=1`;
  const page = await browser.newPage({ viewport: { width: 1280, height: 820 } });
  await installBackendMocks(page);

  page.on("pageerror", (error) => {
    console.error(error);
  });

  await page.goto(url, { waitUntil: "networkidle", timeout: 90_000 });
  await page.getByRole("button", { name: "结构视图", pressed: true }).waitFor();
  await page.waitForSelector(".quality-select", { state: "visible", timeout: 30_000 });
  await page.waitForSelector(".splat-stage canvas", { state: "attached", timeout: 90_000 });
  await page.waitForFunction(
    () => !document.querySelector(".viewer-loading") && !document.querySelector(".viewer-error"),
    null,
    { timeout: 90_000 },
  );
  await page.waitForFunction(
    () => /\d+(\.\d+)? ms/.test(document.querySelector(".model-metrics strong")?.textContent || ""),
    null,
    { timeout: 30_000 },
  );
  await page.waitForFunction(
    (minRatio) => {
      const canvas = document.querySelector(".splat-stage canvas");
      const gl = canvas?.getContext("webgl2") || canvas?.getContext("webgl");
      if (!canvas || !gl || canvas.width === 0 || canvas.height === 0) {
        return false;
      }

      const data = new Uint8Array(canvas.width * canvas.height * 4);
      gl.readPixels(0, 0, canvas.width, canvas.height, gl.RGBA, gl.UNSIGNED_BYTE, data);
      let nonBlank = 0;
      for (let index = 0; index < data.length; index += 4) {
        const brightness = data[index] + data[index + 1] + data[index + 2];
        if (brightness > 32) {
          nonBlank += 1;
        }
      }
      return nonBlank > canvas.width * canvas.height * minRatio;
    },
    minNonBlankCanvasRatio,
    { timeout: 30_000 },
  );

  const sparkUi = await page.evaluate(() => ({
    renderTime: document.querySelector(".model-metrics strong")?.textContent || "",
    extraMetrics: Boolean(document.querySelector(".fps-display, .perf-summary, .perf-toggle")),
    retestPresent: Boolean(document.querySelector(".perf-button")),
    qualityValue: document.querySelector(".quality-select")?.value || "",
  }));

  if (sparkUi.extraMetrics || !sparkUi.retestPresent || !sparkUi.renderTime.endsWith(" ms")) {
    throw new Error("spark viewer must show only render time and retain its reload control");
  }
  if (sparkUi.qualityValue !== "auto") {
    throw new Error(`spark quality selector is not restored: ${sparkUi.qualityValue}`);
  }
  await page.screenshot({ path: path.join(resultsDir, "spark-desktop.png"), fullPage: true });

  const pixels = await page.evaluate(() => {
    const canvas = document.querySelector(".splat-stage canvas");
    const gl = canvas.getContext("webgl2") || canvas.getContext("webgl");
    const width = canvas.width;
    const height = canvas.height;
    const data = new Uint8Array(width * height * 4);
    gl.readPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, data);

    let nonBlank = 0;
    for (let index = 0; index < data.length; index += 4) {
      const brightness = data[index] + data[index + 1] + data[index + 2];
      if (brightness > 32) {
        nonBlank += 1;
      }
    }
    return { nonBlank, total: width * height };
  });

  if (pixels.nonBlank < pixels.total * minNonBlankCanvasRatio) {
    throw new Error(`spark canvas appears blank: ${pixels.nonBlank}/${pixels.total}`);
  }

  const columns = await page.evaluate(() => {
    const chat = document.querySelector(".chat-panel")?.getBoundingClientRect();
    const visual = document.querySelector(".visual-stack")?.getBoundingClientRect();
    const right = document.querySelector(".right-stack")?.getBoundingClientRect();
    if (!chat || !visual || !right) {
      return null;
    }
    return {
      chat: { x: chat.x, y: chat.y },
      visual: { x: visual.x, y: visual.y },
      right: { x: right.x, y: right.y },
    };
  });
  if (
    !columns
    || Math.abs(columns.chat.y - columns.visual.y) > 2
    || Math.abs(columns.visual.y - columns.right.y) > 2
    || !(columns.chat.x < columns.visual.x && columns.visual.x < columns.right.x)
  ) {
    throw new Error("single visualization changed the original three-column component layout");
  }

  await page.close();
}

async function installBackendMocks(page, metricSink = null) {
  const manifest = JSON.parse(await fs.readFile(smokeManifestPath, "utf8"));
  const variants = manifest.variants ?? {};
  const asset = variants.balanced ?? variants.preview ?? Object.values(variants)[0];
  if (!asset?.path) {
    throw new Error(`smoke asset manifest does not include a usable variant: ${smokeManifestPath}`);
  }

  await page.route("**/health", async (route) => {
    if (new URL(route.request().url()).pathname === "/api/reconstruction/health") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          ok: true,
          version: "1.0.0",
          pipeline: "known-camera-fastgs",
          training: { ready: true, message: "NVIDIA test GPU" },
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        ok: true,
        service: "visual-smoke",
        mcp: { enabled: true, refresh_skew_sec: 30 },
      }),
    });
  });

  await page.route("**/api/assets/splat/**", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        asset_id: `${smokeAssetName}:balanced`,
        variant_name: "balanced",
        source_kind: "derived",
        manifest_name: smokeAssetName,
        selection_note: "visual smoke fixture",
        model_url: `/__visual_smoke_asset__/${asset.path.replaceAll("\\", "/")}`,
        model_name: path.basename(asset.path),
        model_format: asset.format ?? "rad",
        vertex_count: asset.vertex_count ?? null,
        vertex_count_label: "smoke",
        file_size_bytes: asset.file_size_bytes ?? 0,
        file_mtime: Date.now() / 1000,
        is_large_model: false,
        enable_lod: true,
        enable_paged: true,
        lod_mode_label: "paged LOD",
        view_bounds: asset.view_bounds ?? null,
        recommended_quality: "balanced",
        recommended_render_profile: "performance",
        warnings: [],
      }),
    });
  });

  await page.route("**/api/metrics/**", async (route) => {
    if (metricSink && route.request().method() === "POST") {
      const body = route.request().postData();
      if (body) {
        try {
          // 指标接口统一用 { payload: {...} } 信封。
          const parsed = JSON.parse(body);
          metricSink.push(parsed?.payload ?? parsed);
        } catch {
          // 非 JSON 的上报忽略即可，冒烟测试只关心指标内容。
        }
      }
    }
    await route.fulfill({
      status: 204,
      body: "",
    });
  });

  await page.route("**/__comparison_view__/**", async (route) => {
    const label = new URL(route.request().url()).pathname.endsWith("/a") ? "材料 A" : "材料 B";
    await route.fulfill({
      status: 200,
      contentType: "text/html; charset=utf-8",
      body: `<main style="height:100vh;display:grid;place-items:center;margin:0;background:#eef3ff;color:#183a8f;font:700 24px sans-serif">${label} 结构视图</main>`,
    });
  });

  await page.route("**/__visual_smoke_asset__/**", async (route) => {
    const requestUrl = new URL(route.request().url());
    const relativePath = decodeURIComponent(requestUrl.pathname.replace("/__visual_smoke_asset__/", ""));
    const assetPath = path.resolve(smokeSplatRoot, relativePath);
    if (!assetPath.startsWith(smokeSplatRoot)) {
      await route.fulfill({ status: 403, body: "forbidden" });
      return;
    }

    try {
      const body = await fs.readFile(assetPath);
      await route.fulfill({
        status: 200,
        contentType: assetPath.endsWith(".json") ? "application/json" : "application/octet-stream",
        body,
      });
    } catch {
      await route.fulfill({ status: 404, body: "not found" });
    }
  });
}

/**
 * 让重建工作台直接进入「已完成」状态：上传接口返回一个已完成的作业，
 * 作业的模型指向一个由本脚本现造的最小 PLY，Spark 按魔数识别格式。
 */
async function installReconstructionJobMocks(page) {
  const completedJob = {
    id: smokeReconstructionJobId,
    name: "冒烟重建",
    iterations: 3000,
    iteration: 3000,
    white_background: true,
    status: "completed",
    stage: "completed",
    message: "重建完成，可以交互查看模型",
    created_at: 1_700_000_000,
    started_at: 1_700_000_000,
    finished_at: 1_700_000_060,
    images: 3,
    train_images: 3,
    total_images: 3,
    gaussians: 2000,
    elapsed_seconds: 60,
    model_url: smokeReconstructionModelUrl,
  };

  await page.route("**/api/reconstruction/jobs/upload", async (route) => {
    await route.fulfill({
      status: 201,
      contentType: "application/json",
      body: JSON.stringify(completedJob),
    });
  });

  await page.route(`**${smokeReconstructionModelUrl}`, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/octet-stream",
      body: buildSmokePly(),
    });
  });
}

/** 造一个 2000 点的球面 PLY，够 Spark 渲染出可交互的模型。 */
function buildSmokePly() {
  const count = 2000;
  const properties = [
    "x", "y", "z",
    "nx", "ny", "nz",
    "f_dc_0", "f_dc_1", "f_dc_2",
    "opacity",
    "scale_0", "scale_1", "scale_2",
    "rot_0", "rot_1", "rot_2", "rot_3",
  ];
  const header = [
    "ply",
    "format binary_little_endian 1.0",
    `element vertex ${count}`,
    ...properties.map((name) => `property float ${name}`),
    "end_header",
    "",
  ].join("\n");

  const headerBytes = Buffer.from(header, "ascii");
  const stride = properties.length * 4;
  const body = Buffer.alloc(count * stride);
  const data = new DataView(body.buffer, body.byteOffset, body.byteLength);
  for (let index = 0; index < count; index += 1) {
    // Fibonacci 球面分布。
    const y = 1 - (index / (count - 1)) * 2;
    const radius = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = Math.PI * (3 - Math.sqrt(5)) * index;
    const values = [
      Math.cos(theta) * radius,
      y,
      Math.sin(theta) * radius,
      0, 0, 0,
      0.6, 0.2, 0.9,
      1,
      -4.5, -4.5, -4.5,
      1, 0, 0, 0,
    ];
    values.forEach((value, offset) => {
      data.setFloat32(index * stride + offset * 4, value, true);
    });
  }
  return Buffer.concat([headerBytes, body]);
}
