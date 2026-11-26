from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
FASTGS = PROJECT / 'FastGS'
RUNTIME = Path(os.environ.get('DEMO_RUNTIME_DIR', str(PROJECT / 'demo' / 'runtime'))).resolve()
PYTHON = os.environ.get('FASTGS_PYTHON', sys.executable)
TERMINAL = {'completed', 'failed', 'cancelled', 'interrupted'}


def check_training_runtime() -> dict:
    code = """
import json, importlib.util
names = ['torch', 'diff_gaussian_rasterization_fastgs', 'simple_knn', 'fused_ssim', 'plyfile', 'torchvision', 'numpy', 'tqdm', 'PIL', 'websockets']
missing = [n for n in names if importlib.util.find_spec(n) is None]
if missing:
    print(json.dumps({'ready': False, 'message': '训练环境缺少：' + ', '.join(missing)}))
else:
    try:
        import torch
        import diff_gaussian_rasterization_fastgs, simple_knn._C, fused_ssim, torchvision
        ready = torch.cuda.is_available()
        print(json.dumps({'ready': ready, 'message': torch.cuda.get_device_name(0) if ready else 'CUDA 不可用，请检查驱动与 PyTorch。'}))
    except Exception as e:
        print(json.dumps({'ready': False, 'message': 'CUDA 扩展加载失败：' + str(e)}))
"""
    try:
        result = subprocess.run([PYTHON, '-c', code], cwd=FASTGS, capture_output=True,
                                text=True, encoding='utf-8', errors='replace', timeout=45,
                                env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        report = json.loads(result.stdout.strip().splitlines()[-1])
        return {**report, 'python': PYTHON}
    except Exception:
        return {'ready': False, 'python': PYTHON, 'message': '无法运行训练环境。请设置 FASTGS_PYTHON 为已配置 FastGS 的 Python 路径。'}


class JobManager:
    def __init__(self, runtime: Path = RUNTIME):
        self.runtime = runtime
        self.runtime.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.jobs: dict[str, dict] = {}
        self.pending: queue.Queue = queue.Queue()
        self.processes: dict[str, subprocess.Popen] = {}
        self.closed = threading.Event()
        for file in self.runtime.glob('*/job.json'):
            try:
                data = json.loads(file.read_text('utf-8'))
                if data['status'] not in TERMINAL:
                    data.update(status='interrupted', stage='interrupted', message='服务重启，任务已中断。可使用原数据重新训练。', finished_at=time.time())
                self.jobs[data['id']] = data
                self._persist(data)
            except (ValueError, KeyError, OSError):
                continue
        self.worker = threading.Thread(target=self._worker, daemon=True, name='gpu-job-queue')
        self.worker.start()

    def _persist(self, data: dict):
        folder = self.runtime / data['id']
        folder.mkdir(parents=True, exist_ok=True)
        temp = folder / 'job.tmp'
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        temp.replace(folder / 'job.json')

    def create(self, name: str, iterations: int, white: bool) -> dict:
        data = {'id': uuid.uuid4().hex, 'name': name[:120], 'iterations': iterations,
                'iteration': 0, 'white_background': white, 'status': 'uploading',
                'stage': 'upload', 'message': '正在接收数据', 'created_at': time.time(),
                'started_at': None, 'finished_at': None, 'images': 0}
        with self.lock:
            self.jobs[data['id']] = data
            self._persist(data)
        return data.copy()

    def update(self, job_id: str, **values):
        with self.lock:
            self.jobs[job_id].update(values)
            self._persist(self.jobs[job_id])

    def snapshot(self, job_id: str) -> dict:
        with self.lock:
            job = self.jobs[job_id].copy()
        progress = self.runtime / job_id / 'output' / 'demo_progress.json'
        if progress.exists() and job['status'] in {'running', 'completed'}:
            try:
                values = json.loads(progress.read_text('utf-8'))
                for key in ('iteration', 'loss', 'gaussians', 'elapsed_seconds', 'preview_iteration'):
                    if key in values:
                        job[key] = values[key]
            except (OSError, ValueError):
                pass
        if job['status'] == 'completed':
            job['model_url'] = f'/api/jobs/{job_id}/model.ply'
            job['iteration'] = job['iterations']
        if (self.runtime / job_id / 'output' / 'demo_preview.jpg').exists():
            job['preview_url'] = f'/api/jobs/{job_id}/preview.jpg?v={job.get("preview_iteration", 0)}'
        job['elapsed_seconds'] = max(0, (job.get('finished_at') or time.time()) - job['started_at']) if job.get('started_at') else 0
        return job

    def submit(self, job_id: str, source: Path, info: dict):
        with self.lock:
            if self.jobs[job_id]['status'] in TERMINAL:
                return
            self.update(job_id, status='queued', stage='queue', message='等待 GPU', source=str(source), **info)
            self.pending.put(job_id)

    def cancel(self, job_id: str):
        with self.lock:
            if self.jobs[job_id]['status'] in TERMINAL:
                return
            self.update(job_id, status='cancelled', stage='cancelled', message='任务已取消', finished_at=time.time())
            process = self.processes.get(job_id)
            if process and process.poll() is None:
                process.terminate()

    def _worker(self):
        while not self.closed.is_set():
            try:
                job_id = self.pending.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._run(job_id)
            except Exception as exc:
                with self.lock:
                    if self.jobs[job_id]['status'] not in TERMINAL:
                        self.update(job_id, status='failed', stage='failed', message=f'任务失败：{exc}', finished_at=time.time())
            finally:
                self.pending.task_done()

    def _run(self, job_id: str):
        with self.lock:
            job = self.jobs[job_id].copy()
            if job['status'] != 'queued' or self.closed.is_set():
                return
            self.update(job_id, status='running', stage='prepare', message='正在加载数据和相机', started_at=time.time())
        output = self.runtime / job_id / 'output'
        output.mkdir(exist_ok=True)
        iterations = job['iterations']
        command = [PYTHON, '-u', str(FASTGS / 'train.py'), '-s', job['source'], '-m', str(output),
                   '--eval',
                   '--iterations', str(iterations), '--save_iterations', str(iterations),
                   '--test_iterations', str(iterations), '--optimizer_type', 'default',
                   '--densification_interval', '500', '--resolution', '800', '--data_device', 'cpu',
                   '--demo_progress', '--demo_interval', '250']
        if job['white_background']:
            command.append('--white_background')
        with (self.runtime / job_id / 'train.log').open('w', encoding='utf-8') as log:
            with self.lock:
                if self.jobs[job_id]['status'] in TERMINAL or self.closed.is_set():
                    return
                process = subprocess.Popen(command, cwd=FASTGS, stdout=log, stderr=subprocess.STDOUT,
                    env={**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'})
                self.processes[job_id] = process
            try:
                while process.poll() is None:
                    if (output / 'demo_progress.json').exists():
                        with self.lock:
                            if self.jobs[job_id]['stage'] == 'prepare':
                                self.update(job_id, stage='training', message='正在优化 3D Gaussian Splatting 模型')
                    if self.closed.wait(0.5):
                        process.terminate()
                    with self.lock:
                        cancelled = self.jobs[job_id]['status'] == 'cancelled'
                    if cancelled or self.closed.is_set():
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                        break
                returncode = process.wait()
            finally:
                with self.lock:
                    self.processes.pop(job_id, None)
        with self.lock:
            if self.jobs[job_id]['status'] in TERMINAL:
                return
            model = output / 'point_cloud' / f'iteration_{iterations}' / 'point_cloud.ply'
            if returncode == 0 and model.is_file():
                self.update(job_id, status='completed', stage='completed', message='重建完成，可以交互查看模型',
                            finished_at=time.time(), model=str(model), iteration=iterations)
            else:
                self.update(job_id, status='failed', stage='failed', message='训练未完成，请展开运行日志查看原因。', finished_at=time.time())

    def close(self):
        self.closed.set()
        with self.lock:
            for job_id, data in list(self.jobs.items()):
                if data['status'] in TERMINAL:
                    continue
                process = self.processes.get(job_id)
                if process and process.poll() is None:
                    process.terminate()
                self.update(job_id, status='interrupted', stage='interrupted', message='服务已停止，任务中断。', finished_at=time.time())
        self.worker.join(timeout=12)
