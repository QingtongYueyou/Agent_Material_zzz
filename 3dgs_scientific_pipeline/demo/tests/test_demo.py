from __future__ import annotations

import io
import json
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from demo.backend.app import app
from demo.backend.datasets import DatasetError, extract_archive, safe_path, validate_dataset
from demo.backend.jobs import JobManager


def fixture_dataset(root: Path):
    (root / 'train').mkdir(parents=True)
    frames = []
    for i in range(3):
        Image.new('RGB', (12, 12), (i * 40, 90, 70)).save(root / 'train' / f'{i}.jpg')
        frames.append({'file_path': f'./train/{i}.jpg', 'transform_matrix': [[1, 0, 0, i + 1], [0, 1, 0, 0], [0, 0, 1, 2], [0, 0, 0, 1]]})
    (root / 'transforms_train.json').write_text(json.dumps({'camera_angle_x': 0.7, 'frames': frames}), encoding='utf-8')


class DatasetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_normalize_jpeg_and_create_empty_test_split(self):
        fixture_dataset(self.root)
        info = validate_dataset(self.root)
        self.assertEqual(info['train_images'], 3)
        self.assertEqual(info['initialization'], 'random')
        data = json.loads((self.root / 'transforms_train.json').read_text())
        self.assertEqual(data['frames'][0]['file_path'], './_demo_images/train/00000')
        self.assertTrue((self.root / '_demo_images/train/00000.png').is_file())
        self.assertEqual(json.loads((self.root / 'transforms_test.json').read_text())['frames'], [])

    def test_reject_cross_platform_absolute_and_parent_paths(self):
        for path in ('../outside.png', 'C:/Windows/file.png', '/etc/passwd', '..\\outside.png', 'train/../../x'):
            with self.subTest(path=path), self.assertRaises(DatasetError):
                safe_path(self.root, path)

    def test_zip_traversal_does_not_write_outside_dataset(self):
        archive = self.root / 'bad.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('good/train.png', b'not extracted')
            z.writestr('../escaped.txt', b'bad')
        with self.assertRaises(DatasetError):
            extract_archive(archive, self.root / 'input')
        self.assertFalse((self.root / 'escaped.txt').exists())
        self.assertFalse((self.root / 'input/good/train.png').exists())

    def test_missing_image_is_actionable(self):
        fixture_dataset(self.root)
        (self.root / 'train/1.jpg').unlink()
        with self.assertRaisesRegex(DatasetError, '找不到.*train/1.jpg'):
            validate_dataset(self.root)

    def test_singular_camera_is_rejected(self):
        fixture_dataset(self.root)
        file = self.root / 'transforms_train.json'
        data = json.loads(file.read_text())
        data['frames'][0]['transform_matrix'][0] = [0, 0, 0, 0]
        file.write_text(json.dumps(data))
        with self.assertRaisesRegex(DatasetError, '不可逆'):
            validate_dataset(self.root)


class QueueTests(unittest.TestCase):
    def test_running_cancellation_releases_gpu_for_next_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = JobManager(Path(tmp))
            started = threading.Event()
            terminated = threading.Event()
            second_started = threading.Event()
            first = runner.create('first', 3000, True)
            second = runner.create('second', 3000, True)
            calls = []

            def launch(command, **kwargs):
                calls.append(command)
                if len(calls) == 1:
                    class BlockingProcess:
                        def poll(self): return -15 if terminated.is_set() else None
                        def terminate(self): terminated.set()
                        def kill(self): terminated.set()
                        def wait(self, timeout=None):
                            terminated.wait(timeout=timeout or 3)
                            return -15
                    started.set()
                    return BlockingProcess()
                second_started.set()
                class ExitedProcess:
                    def poll(self): return 1
                    def wait(self, timeout=None): return 1
                return ExitedProcess()

            try:
                with patch('demo.backend.jobs.subprocess.Popen', side_effect=launch):
                    runner.submit(first['id'], Path(tmp) / 'one', {'images': 3})
                    self.assertTrue(started.wait(3))
                    runner.submit(second['id'], Path(tmp) / 'two', {'images': 3})
                    self.assertFalse(second_started.is_set())
                    runner.cancel(first['id'])
                    self.assertTrue(second_started.wait(3))
                    runner.pending.join()
                self.assertTrue(terminated.is_set())
                self.assertEqual(runner.snapshot(first['id'])['status'], 'cancelled')
                self.assertEqual(runner.snapshot(second['id'])['status'], 'failed')
            finally:
                runner.close()

    def test_training_command_output_and_progress_contract(self):
        # Exercise the actual runner with a controlled subprocess substitute.
        # This does not assert that CUDA training has run.
        with tempfile.TemporaryDirectory() as tmp:
            runner = JobManager(Path(tmp))
            try:
                job = runner.create('fixture', 3000, True)
                captured = []

                def launch(command, **kwargs):
                    captured.append(command)
                    output = Path(command[command.index('-m') + 1])
                    model = output / 'point_cloud/iteration_3000/point_cloud.ply'
                    model.parent.mkdir(parents=True)
                    model.write_bytes(b'ply\nend_header\n')
                    (output / 'demo_progress.json').write_text(json.dumps({'iteration': 3000, 'loss': 0.02, 'gaussians': 10}))

                    class Process:
                        def poll(self): return 0
                        def wait(self, timeout=None): return 0
                    return Process()

                with patch('demo.backend.jobs.subprocess.Popen', side_effect=launch):
                    runner.submit(job['id'], Path(tmp) / 'source', {'images': 3})
                    runner.pending.join()
                result = runner.snapshot(job['id'])
                self.assertEqual(result['status'], 'completed')
                self.assertEqual(result['iteration'], 3000)
                self.assertEqual(result['gaussians'], 10)
                self.assertIn('--demo_progress', captured[0])
                self.assertIn('--white_background', captured[0])
                self.assertEqual(captured[0][captured[0].index('--optimizer_type') + 1], 'default')
            finally:
                runner.close()

    def test_cancel_queued_job_and_restore_interrupted_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runner = JobManager(root)
            one = runner.create('cancel', 3000, True)
            runner.cancel(one['id'])
            runner.submit(one['id'], root / 'source', {})
            self.assertEqual(runner.snapshot(one['id'])['status'], 'cancelled')
            self.assertTrue(runner.pending.empty())
            two = runner.create('interrupted', 3000, True)
            runner.update(two['id'], status='running', stage='training', started_at=time.time())
            runner.close()
            restored = JobManager(root)
            try:
                self.assertEqual(restored.snapshot(two['id'])['status'], 'interrupted')
                self.assertEqual(restored.snapshot(one['id'])['status'], 'cancelled')
            finally:
                restored.close()


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manager = JobManager(self.root / 'runtime')
        self.runner_patch = patch('demo.backend.app.JobManager', return_value=self.manager)
        self.runtime_patch = patch('demo.backend.app.check_training_runtime', return_value={'ready': False, 'message': 'test environment'})
        self.runner_patch.start(); self.runtime_patch.start()
        self.client = TestClient(app)
        self.client.__enter__()
        deadline = time.monotonic() + 3
        while self.client.get('/api/health').json()['training'].get('checking'):
            if time.monotonic() > deadline:
                self.fail('Runtime probe did not finish')
        app.state.training = {'ready': False, 'message': 'test environment'}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.runtime_patch.stop(); self.runner_patch.stop()
        self.tmp.cleanup()

    def test_sample_model_and_range_download(self):
        samples = self.client.get('/api/samples').json()
        self.assertGreaterEqual(len(samples), 1)
        result = self.client.get(samples[0]['model_url'], headers={'Range': 'bytes=0-127'})
        self.assertEqual(result.status_code, 206)
        self.assertTrue(result.content.startswith(b'ply'))
        self.assertEqual(len(result.content), 128)
        self.assertNotIn('source', samples[0])

    def test_training_unavailable_fails_before_creating_job(self):
        response = self.client.post('/api/jobs/sample', json={'sample_id': 'ballstick_FPx', 'iterations': 3000})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.client.get('/api/jobs').json(), [])

    def test_dataset_zip_upload_is_validated_and_queued(self):
        source = self.root / 'fixture'
        fixture_dataset(source)
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as z:
            for path in source.rglob('*'):
                if path.is_file(): z.write(path, f'wrapper/{path.relative_to(source).as_posix()}')
        app.state.training = {'ready': True, 'message': 'test stub'}
        with patch.object(self.manager, 'submit') as submit:
            response = self.client.post('/api/jobs/upload', files={'files': ('scene.zip', archive.getvalue(), 'application/zip')}, data={'iterations': '3000'})
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(submit.call_args.args[2]['train_images'], 3)
        self.assertTrue((submit.call_args.args[1] / '_demo_images/train/00000.png').exists())

    def test_upload_missing_cameras_is_rejected(self):
        app.state.training = {'ready': True, 'message': 'test stub'}
        response = self.client.post('/api/jobs/upload', files={'files': ('image.png', b'not an image', 'image/png')})
        self.assertEqual(response.status_code, 400)
        self.assertIn('transforms_train.json', response.json()['detail'])

    def test_websocket_terminal_status_and_unknown_task(self):
        job = self.manager.create('cancel', 3000, True)
        self.manager.cancel(job['id'])
        with self.client.websocket_connect(f'/api/jobs/{job["id"]}/ws') as ws:
            self.assertEqual(ws.receive_json()['status'], 'cancelled')
        self.assertEqual(self.client.get('/api/jobs/unknown').status_code, 404)


if __name__ == '__main__':
    unittest.main()
