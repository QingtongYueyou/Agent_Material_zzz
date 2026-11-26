from __future__ import annotations

import asyncio
import shutil
import threading
import time
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from config.settings import FASTGS_PYTHON, RECONSTRUCTION_FASTGS_DIR, RECONSTRUCTION_RUNTIME_DIR
from core.reconstruction.datasets import (
    MAX_BYTES,
    MAX_FILES,
    DatasetError,
    dataset_root,
    extract_archive,
    safe_path,
    validate_dataset,
)
from core.reconstruction.jobs import JobManager, check_training_runtime


router = APIRouter(prefix="/api/reconstruction", tags=["3dgs-reconstruction"])
_manager: JobManager | None = None
_service_lock = threading.RLock()
_training: dict = {"ready": False, "checking": True, "message": "正在检查训练环境"}


def start_reconstruction_service() -> None:
    global _manager
    with _service_lock:
        if _manager is not None:
            return
        _manager = JobManager(RECONSTRUCTION_RUNTIME_DIR, RECONSTRUCTION_FASTGS_DIR, FASTGS_PYTHON)

    def probe() -> None:
        global _training
        _training = check_training_runtime(RECONSTRUCTION_FASTGS_DIR, FASTGS_PYTHON)

    threading.Thread(target=probe, daemon=True, name="3dgs-runtime-probe").start()


def stop_reconstruction_service() -> None:
    global _manager
    with _service_lock:
        manager = _manager
        _manager = None
    if manager is not None:
        manager.close()


def manager() -> JobManager:
    start_reconstruction_service()
    assert _manager is not None
    return _manager


def get_job(job_id: str) -> dict:
    try:
        return manager().snapshot(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


def ensure_training_ready() -> None:
    if not _training.get("ready"):
        message = str(_training.get("message") or "训练环境尚未就绪")
        raise HTTPException(status_code=503, detail=f"{message} 请配置 FASTGS_PYTHON 后重启服务。")


@router.get("/health")
def reconstruction_health() -> dict:
    start_reconstruction_service()
    return {"ok": True, "training": _training, "version": "1.0.0", "pipeline": "known-camera-fastgs"}


@router.post("/health/recheck")
async def recheck_training_runtime() -> dict:
    global _training
    _training = await asyncio.to_thread(check_training_runtime, RECONSTRUCTION_FASTGS_DIR, FASTGS_PYTHON)
    return _training


@router.post("/jobs/upload", status_code=201)
async def upload_dataset(
    files: list[UploadFile] = File(...),
    iterations: int = Form(7000),
    white_background: bool = Form(True),
    name: str = Form("未命名重建项目"),
) -> dict:
    ensure_training_ready()
    if not 1000 <= iterations <= 30000:
        raise HTTPException(status_code=422, detail="迭代数范围为 1000–30000")
    if not files:
        raise HTTPException(status_code=422, detail="请选择数据集 ZIP 或文件夹。")
    if len(files) > MAX_FILES:
        raise HTTPException(status_code=413, detail="最多上传 6000 个文件")

    job = manager().create(name.strip() or "未命名重建项目", iterations, white_background)
    folder = manager().runtime / job["id"]
    destination = folder / "input"
    destination.mkdir()
    total = 0
    try:
        archive_upload = len(files) == 1 and (files[0].filename or "").lower().endswith(".zip")
        for upload in files:
            path = folder / "upload.zip" if archive_upload else safe_path(destination, upload.filename or "unnamed")
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                raise DatasetError("上传文件包含重复路径。")
            with path.open("wb") as output:
                while chunk := await upload.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise DatasetError("上传文件总大小不得超过 2 GB。")
                    output.write(chunk)
        manager().update(job["id"], stage="validate", message="正在检查图片和相机参数")
        if archive_upload:
            await asyncio.to_thread(extract_archive, folder / "upload.zip", destination)
            (folder / "upload.zip").unlink()
        source = dataset_root(destination)
        info = await asyncio.to_thread(validate_dataset, source)
        manager().submit(job["id"], source, info)
    except (DatasetError, OSError) as exc:
        manager().update(
            job["id"],
            status="failed",
            stage="failed",
            message=str(exc),
            finished_at=time.time(),
        )
        shutil.rmtree(destination, ignore_errors=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        for upload in files:
            await upload.close()
    return get_job(job["id"])


@router.get("/jobs")
def list_jobs() -> list[dict]:
    with manager().lock:
        job_ids = list(manager().jobs)
    return sorted((get_job(job_id) for job_id in job_ids), key=lambda job: job["created_at"], reverse=True)[:30]


@router.get("/jobs/{job_id}")
def job_status(job_id: str) -> dict:
    return get_job(job_id)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    get_job(job_id)
    manager().cancel(job_id)
    return get_job(job_id)


@router.get("/jobs/{job_id}/model.ply")
def job_model(job_id: str) -> FileResponse:
    data = get_job(job_id)
    if data["status"] != "completed":
        raise HTTPException(status_code=409, detail="模型尚未生成")
    return FileResponse(manager().model_path(job_id), media_type="application/octet-stream", filename=f"{job_id}.ply")


@router.get("/jobs/{job_id}/preview.jpg")
def job_preview(job_id: str) -> FileResponse:
    get_job(job_id)
    path = manager().runtime / job_id / "output" / "demo_preview.jpg"
    if not path.exists():
        raise HTTPException(status_code=404, detail="训练预览尚未生成")
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@router.get("/jobs/{job_id}/log")
def job_log(job_id: str) -> dict[str, str]:
    get_job(job_id)
    path = manager().runtime / job_id / "train.log"
    if not path.exists():
        return {"text": "尚无训练日志。"}
    with path.open("rb") as log:
        log.seek(max(0, path.stat().st_size - 24000))
        return {"text": log.read().decode("utf-8", errors="replace")}


@router.websocket("/jobs/{job_id}/ws")
async def job_progress(socket: WebSocket, job_id: str) -> None:
    await socket.accept()
    try:
        while True:
            try:
                state = get_job(job_id)
            except HTTPException:
                await socket.close(code=1008)
                return
            await socket.send_json(state)
            if state["status"] in {"completed", "failed", "cancelled", "interrupted"}:
                await socket.close()
                return
            await asyncio.sleep(1)
    except (WebSocketDisconnect, RuntimeError):
        pass
