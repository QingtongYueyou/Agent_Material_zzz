import { useEffect, useRef, useState } from "react";
import * as pc from "playcanvas";
import {
  AlertCircle,
  Download,
  Expand,
  LoaderCircle,
  Pause,
  Play,
  RotateCcw,
  Sun,
  Moon,
} from "lucide-react";

type Props = {
  url: string | null;
  name: string;
  onLoaded: (count: number) => void;
};

export default function Viewer({ url, name, onLoaded }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const container = useRef<HTMLDivElement>(null);
  const rotating = useRef(false);
  const reset = useRef<() => void>(() => {});
  const [auto, setAuto] = useState(false);
  const [dark, setDark] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const onLoadedRef = useRef(onLoaded);
  onLoadedRef.current = onLoaded;

  useEffect(() => {
    if (!canvas.current || !url) return;
    let disposed = false;
    let app: pc.Application | undefined;
    let asset: pc.Asset | undefined;
    let cleanup = () => {};
    setLoading(true);
    setError("");
    const element = canvas.current;
    (async () => {
      const device = await pc.createGraphicsDevice(element, {
        deviceTypes: [pc.DEVICETYPE_WEBGL2],
        alpha: true,
        antialias: false,
      });
      if (disposed) {
        device.destroy();
        return;
      }
      device.maxPixelRatio = Math.min(window.devicePixelRatio, 2);
      app = new pc.Application(element, { graphicsDevice: device });
      app.setCanvasResolution(pc.RESOLUTION_AUTO);
      const camera = new pc.Entity("camera");
      camera.addComponent("camera", {
        clearColor: new pc.Color(0, 0, 0, 0),
        fov: 45,
        nearClip: 0.001,
        farClip: 10000,
      });
      app.root.addChild(camera);
      const target = new pc.Vec3();
      const originalCenter = new pc.Vec3();
      let yaw = 0.7,
        pitch = 0.27,
        distance = 4,
        radius = 1;
      const updateCamera = () => {
        camera.setPosition(
          target.x + Math.cos(yaw) * Math.cos(pitch) * distance,
          target.y + Math.sin(yaw) * Math.cos(pitch) * distance,
          target.z + Math.sin(pitch) * distance,
        );
        camera.lookAt(target, new pc.Vec3(0, 0, 1)); // Scientific datasets use Z up.
      };
      const doReset = () => {
        yaw = 0.7;
        pitch = 0.27;
        distance = radius * 2.6;
        target.copy(originalCenter);
        updateCamera();
      };
      reset.current = doReset;
      const resize = new ResizeObserver(() => {
        if (
          app &&
          container.current &&
          container.current.clientWidth > 0 &&
          container.current.clientHeight > 0
        )
          app.resizeCanvas(
            container.current.clientWidth,
            container.current.clientHeight,
          );
      });
      resize.observe(container.current!);
      let pointer: { x: number; y: number; pan: boolean } | null = null;
      const down = (e: PointerEvent) => {
        if (e.button > 2) return;
        element.setPointerCapture(e.pointerId);
        pointer = {
          x: e.clientX,
          y: e.clientY,
          pan: e.button === 2 || e.shiftKey,
        };
      };
      const move = (e: PointerEvent) => {
        if (!pointer) return;
        const dx = e.clientX - pointer.x,
          dy = e.clientY - pointer.y;
        if (pointer.pan) {
          const scale = distance * 0.0015;
          target.add(camera.right.clone().mulScalar(-dx * scale));
          target.add(camera.up.clone().mulScalar(dy * scale));
        } else {
          yaw -= dx * 0.006;
          pitch = Math.max(-1.5, Math.min(1.5, pitch + dy * 0.006));
        }
        pointer.x = e.clientX;
        pointer.y = e.clientY;
        updateCamera();
      };
      const up = () => {
        pointer = null;
      };
      const wheel = (e: WheelEvent) => {
        e.preventDefault();
        distance = Math.max(
          radius * 0.15,
          Math.min(radius * 30, distance * Math.exp(e.deltaY * 0.001)),
        );
        updateCamera();
      };
      const context = (e: Event) => e.preventDefault();
      element.addEventListener("pointerdown", down);
      element.addEventListener("pointermove", move);
      element.addEventListener("pointerup", up);
      element.addEventListener("pointercancel", up);
      element.addEventListener("wheel", wheel, { passive: false });
      element.addEventListener("contextmenu", context);
      cleanup = () => {
        resize.disconnect();
        element.removeEventListener("pointerdown", down);
        element.removeEventListener("pointermove", move);
        element.removeEventListener("pointerup", up);
        element.removeEventListener("pointercancel", up);
        element.removeEventListener("wheel", wheel);
        element.removeEventListener("contextmenu", context);
      };
      app.on("update", (dt: number) => {
        if (rotating.current && !pointer) {
          yaw += dt * 0.18;
          updateCamera();
        }
      });
      updateCamera();
      app.start();
      app.resizeCanvas(
        container.current!.clientWidth,
        container.current!.clientHeight,
      );
      asset = new pc.Asset(name, "gsplat", { url, filename: "model.ply" });
      asset.on("error", (err: unknown) => {
        if (!disposed) {
          setError(`模型加载失败：${String(err)}`);
          setLoading(false);
        }
      });
      asset.ready(() => {
        if (disposed || !app || !asset) return;
        const splat = new pc.Entity("reconstruction");
        splat.addComponent("gsplat", { asset });
        app.root.addChild(splat);
        const resource = asset.resource as pc.GSplatResource;
        const bounds = resource.aabb;
        target.copy(bounds.center);
        originalCenter.copy(bounds.center);
        radius = Math.max(0.01, bounds.halfExtents.length());
        camera.camera!.nearClip = Math.max(radius / 1000, 0.0001);
        camera.camera!.farClip = radius * 100;
        doReset();
        onLoadedRef.current(resource.gsplatData?.numSplats ?? 0);
        setLoading(false);
      });
      app.assets.add(asset);
      app.assets.load(asset);
    })().catch((e) => {
      if (!disposed) {
        setError(`当前浏览器无法初始化 3D 查看器：${String(e)}`);
        setLoading(false);
      }
    });
    return () => {
      disposed = true;
      cleanup();
      reset.current = () => {};
      if (asset) {
        asset.off();
      }
      app?.destroy();
    };
  }, [url, name]);

  const fullScreen = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await container.current?.requestFullscreen();
    } catch {
      setError("浏览器未允许全屏，请使用窗口模式查看。");
    }
  };
  return (
    <div className={`viewer-canvas ${dark ? "dark" : ""}`} ref={container}>
      <div className="viewer-grid" />
      <canvas
        ref={canvas}
        aria-label={`${name} 的交互式 3D Gaussian Splatting 模型`}
      />
      <div className="viewport-label">
        <span className="live-dot" /> PERSPECTIVE{" "}
        <span className="viewport-divider">/</span> 3D GAUSSIAN SPLATTING
      </div>
      {!url && (
        <div className="viewer-overlay">
          <p>上传多视角数据，开始一次重建</p>
        </div>
      )}
      {url && loading && (
        <div className="viewer-overlay">
          <LoaderCircle className="spin" size={28} />
          <p>正在加载 3DGS 模型</p>
          <span>首次加载需要几秒钟</span>
        </div>
      )}
      {error && (
        <div className="viewer-overlay error">
          <AlertCircle />
          <p>{error}</p>
          <button onClick={() => window.location.reload()}>重新加载页面</button>
        </div>
      )}
      <div className="axis">
        <span className="axis-z">Z</span>
        <span className="axis-y">Y</span>
        <span className="axis-x">X</span>
        <i />
        <i />
        <i />
      </div>
      <div className="viewer-tools">
        <button
          title="重置视角"
          aria-label="重置视角"
          onClick={() => reset.current()}
        >
          <RotateCcw size={17} />
        </button>
        <button
          className={auto ? "active" : ""}
          title={auto ? "暂停旋转" : "自动旋转"}
          aria-label={auto ? "暂停旋转" : "自动旋转"}
          onClick={() => {
            rotating.current = !auto;
            setAuto(!auto);
          }}
        >
          {auto ? <Pause size={17} /> : <Play size={17} />}
        </button>
        <button
          title="切换背景"
          aria-label="切换背景"
          onClick={() => setDark(!dark)}
        >
          {dark ? <Sun size={18} /> : <Moon size={17} />}
        </button>
        <span />
        <button title="全屏查看" aria-label="全屏查看" onClick={fullScreen}>
          <Expand size={17} />
        </button>
        {url && (
          <a
            title="下载 3DGS 模型"
            aria-label="下载 3DGS 模型"
            href={url}
            download
          >
            <Download size={17} />
          </a>
        )}
      </div>
      <div className="viewer-hint">
        左键旋转 <b>·</b> 滚轮缩放 <b>·</b> 右键平移
      </div>
    </div>
  );
}
