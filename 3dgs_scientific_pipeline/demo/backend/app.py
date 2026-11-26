from __future__ import annotations

import asyncio
import json
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .datasets import MAX_BYTES, MAX_FILES, DatasetError, dataset_root, extract_archive, safe_path, validate_dataset
from .jobs import PROJECT, JobManager, check_training_runtime

NAMES = {'ballstick_FPx': ('FPx 晶体结构', '球棍模型'), 'ballstick_Mg32Zn49': ('Mg₃₂Zn₄₉ 合金', '球棍模型'),
         'ballstick_Al_984': ('Al₉₈₄ 原子团簇', '球棍模型'), 'phase_1': ('相场结构 01', '相场模型'),
         'phase_2': ('相场结构 02', '相场模型'), 'phase_5': ('相场结构 05', '相场模型')}


def catalog() -> dict[str, dict]:
    items = {}
    for key, (name, category) in NAMES.items():
        source = next((PROJECT / folder / key for folder in ('datasets_3dgs_full3', 'datasets_3dgs_full2', 'datasets_3dgs')
                       if (PROJECT / folder / key / 'transforms_train.json').exists()), None)
        models = list((PROJECT / 'output' / key / 'point_cloud').glob('iteration_*/point_cloud.ply'))
        model = max(models, key=lambda p: int(p.parent.name.split('_')[-1]), default=None)
        if not source and not model:
            continue
        count = 0
        if source:
            count = len(json.loads((source / 'transforms_train.json').read_text('utf-8'))['frames'])
        thumbnail = next(iter((source / 'train').glob('*.png')), None) if source else None
        items[key] = {'id': key, 'name': name, 'category': category, 'images': count,
                      'model_url': f'/api/samples/{key}/model.ply' if model else None,
                      'thumbnail_url': f'/api/samples/{key}/thumbnail' if thumbnail else None,
                      'size_mb': round(model.stat().st_size / 1024**2, 1) if model else 0,
                      'source': source, 'model': model, 'thumbnail': thumbnail}
    return items


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.jobs = JobManager()
    app.state.catalog = catalog()
    app.state.training = {'ready': False, 'checking': True, 'message': '正在检查训练环境'}
    async def probe():
        app.state.training = await asyncio.to_thread(check_training_runtime)
    check = asyncio.create_task(probe())
    yield
    check.cancel()
    await asyncio.to_thread(app.state.jobs.close)


app = FastAPI(title='Gaussian Lab API', lifespan=lifespan)


def manager() -> JobManager:
    return app.state.jobs


def get_job(job_id: str) -> dict:
    try:
        return manager().snapshot(job_id)
    except KeyError:
        raise HTTPException(404, '任务不存在')


def sample(sample_id: str) -> dict:
    data = app.state.catalog.get(sample_id)
    if not data:
        raise HTTPException(404, '示例不存在')
    return data


def ensure_training():
    if not app.state.training.get('ready'):
        raise HTTPException(503, app.state.training['message'] + '。配置 FASTGS_PYTHON 后重新启动服务。')


@app.get('/api/health')
async def health():
    return {'ok': True, 'training': app.state.training, 'version': '1.0.0'}


@app.post('/api/health/recheck')
async def recheck():
    app.state.training = await asyncio.to_thread(check_training_runtime)
    return app.state.training


@app.get('/api/samples')
async def samples():
    return [{k: v for k, v in item.items() if k not in {'source', 'model', 'thumbnail'}} for item in app.state.catalog.values()]


@app.get('/api/samples/{sample_id}/thumbnail')
async def sample_thumbnail(sample_id: str):
    path = sample(sample_id)['thumbnail']
    if not path:
        raise HTTPException(404)
    return FileResponse(path)


@app.get('/api/samples/{sample_id}/images')
async def sample_images(sample_id: str):
    item = sample(sample_id)
    if not item['source']:
        return []
    paths = sorted((item['source'] / 'train').glob('*.png'))[:12]
    return [{'name': p.name, 'url': f'/api/samples/{sample_id}/images/{p.name}'} for p in paths]


@app.get('/api/samples/{sample_id}/images/{filename}')
async def sample_image(sample_id: str, filename: str):
    root = sample(sample_id)['source']
    if not root:
        raise HTTPException(404)
    path = safe_path(root / 'train', filename)
    if not path.is_file() or path.suffix != '.png':
        raise HTTPException(404)
    return FileResponse(path)


@app.get('/api/samples/{sample_id}/model.ply')
async def sample_model(sample_id: str):
    path = sample(sample_id)['model']
    if not path:
        raise HTTPException(404, '示例模型不存在')
    return FileResponse(path, media_type='application/octet-stream', filename=f'{sample_id}.ply')


class SampleRequest(BaseModel):
    sample_id: str
    iterations: int = Field(7000, ge=1000, le=30000)
    white_background: bool = True


@app.post('/api/jobs/sample', status_code=201)
async def train_sample(request: SampleRequest):
    ensure_training()
    item = sample(request.sample_id)
    if not item['source']:
        raise HTTPException(400, '此示例没有训练数据')
    job = manager().create(item['name'], request.iterations, request.white_background)
    destination = manager().runtime / job['id'] / 'input'
    try:
        manager().update(job['id'], stage='validate', message='正在准备示例数据')
        await asyncio.to_thread(shutil.copytree, item['source'], destination)
        info = await asyncio.to_thread(validate_dataset, destination)
        manager().submit(job['id'], destination, info)
    except Exception as exc:
        manager().update(job['id'], status='failed', stage='failed', message=str(exc), finished_at=time.time())
        raise HTTPException(400, str(exc))
    return get_job(job['id'])


@app.post('/api/jobs/upload', status_code=201)
async def upload(files: list[UploadFile] = File(...), iterations: int = Form(7000),
                 white_background: bool = Form(True), name: str = Form('上传的数据集')):
    ensure_training()
    if not 1000 <= iterations <= 30000:
        raise HTTPException(422, '迭代数范围为 1000–30000')
    if len(files) > MAX_FILES:
        raise HTTPException(413, '最多上传 6000 个文件')
    job = manager().create(name, iterations, white_background)
    folder = manager().runtime / job['id']
    destination = folder / 'input'
    destination.mkdir()
    total = 0
    try:
        archive_upload = len(files) == 1 and (files[0].filename or '').lower().endswith('.zip')
        for file in files:
            path = folder / 'upload.zip' if archive_upload else safe_path(destination, file.filename or 'unnamed')
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                raise DatasetError('上传文件包含重复路径。')
            with path.open('wb') as output:
                while chunk := await file.read(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise DatasetError('上传文件总大小不得超过 2 GB。')
                    output.write(chunk)
        manager().update(job['id'], stage='validate', message='正在检查数据集和相机参数')
        if archive_upload:
            await asyncio.to_thread(extract_archive, folder / 'upload.zip', destination)
            (folder / 'upload.zip').unlink()
        source = dataset_root(destination)
        info = await asyncio.to_thread(validate_dataset, source)
        manager().submit(job['id'], source, info)
    except (DatasetError, OSError) as exc:
        manager().update(job['id'], status='failed', stage='failed', message=str(exc), finished_at=time.time())
        raise HTTPException(400, str(exc))
    finally:
        for file in files:
            await file.close()
    return get_job(job['id'])


@app.get('/api/jobs')
async def jobs():
    with manager().lock:
        ids = list(manager().jobs)
    return sorted([get_job(i) for i in ids], key=lambda j: j['created_at'], reverse=True)[:30]


@app.get('/api/jobs/{job_id}')
async def job_status(job_id: str):
    return get_job(job_id)


@app.post('/api/jobs/{job_id}/cancel')
async def cancel(job_id: str):
    get_job(job_id)
    manager().cancel(job_id)
    return get_job(job_id)


@app.get('/api/jobs/{job_id}/model.ply')
async def job_model(job_id: str):
    data = get_job(job_id)
    if data['status'] != 'completed':
        raise HTTPException(409, '模型尚未生成')
    return FileResponse(data['model'], media_type='application/octet-stream', filename=f'{job_id}.ply')


@app.get('/api/jobs/{job_id}/preview.jpg')
async def preview(job_id: str):
    get_job(job_id)
    path = manager().runtime / job_id / 'output' / 'demo_preview.jpg'
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, headers={'Cache-Control': 'no-store'})


@app.get('/api/jobs/{job_id}/log')
async def log(job_id: str):
    get_job(job_id)
    path = manager().runtime / job_id / 'train.log'
    if not path.exists():
        return {'text': '尚无训练日志。'}
    with path.open('rb') as f:
        f.seek(max(0, path.stat().st_size - 24000))
        return {'text': f.read().decode('utf-8', errors='replace')}


@app.websocket('/api/jobs/{job_id}/ws')
async def progress(socket: WebSocket, job_id: str):
    await socket.accept()
    try:
        while True:
            try:
                state = get_job(job_id)
            except HTTPException:
                await socket.close(code=1008)
                return
            await socket.send_json(state)
            if state['status'] in {'completed', 'failed', 'cancelled', 'interrupted'}:
                await socket.close()
                return
            await asyncio.sleep(1)
    except (WebSocketDisconnect, RuntimeError):
        pass


DIST = PROJECT / 'demo' / 'dist'
if DIST.is_dir():
    app.mount('/', StaticFiles(directory=DIST, html=True), name='frontend')
