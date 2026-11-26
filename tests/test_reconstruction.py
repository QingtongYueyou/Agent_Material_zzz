from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from core.reconstruction.datasets import DatasetError, safe_path, validate_dataset
from core.reconstruction.jobs import JobManager


def create_dataset(root: Path) -> None:
    (root / "train").mkdir(parents=True)
    frames = []
    for index in range(3):
        Image.new("RGB", (12, 12), (index * 40, 90, 70)).save(root / "train" / f"{index}.jpg")
        frames.append(
            {
                "file_path": f"./train/{index}.jpg",
                "transform_matrix": [
                    [1, 0, 0, index + 1],
                    [0, 1, 0, 0],
                    [0, 0, 1, 2],
                    [0, 0, 0, 1],
                ],
            }
        )
    (root / "transforms_train.json").write_text(
        json.dumps({"camera_angle_x": 0.7, "frames": frames}),
        encoding="utf-8",
    )


class ReconstructionDatasetTests(unittest.TestCase):
    def test_normalizes_images_and_creates_empty_test_split(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            create_dataset(root)
            result = validate_dataset(root)

            self.assertEqual(result["train_images"], 3)
            self.assertEqual(result["initialization"], "random")
            normalized = json.loads((root / "transforms_train.json").read_text("utf-8"))
            self.assertEqual(normalized["frames"][0]["file_path"], "./_reconstruction_images/train/00000")
            self.assertTrue((root / "_reconstruction_images/train/00000.png").is_file())
            self.assertEqual(json.loads((root / "transforms_test.json").read_text("utf-8"))["frames"], [])

    def test_rejects_paths_outside_dataset(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("../outside.png", "C:/Windows/file.png", "/etc/passwd", "..\\outside.png"):
                with self.subTest(name=name), self.assertRaises(DatasetError):
                    safe_path(root, name)


class ReconstructionQueueTests(unittest.TestCase):
    def test_training_contract_produces_model(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manager = JobManager(root / "runtime", root / "FastGS", "training-python")
            job = manager.create("fixture", 3000, True)
            captured = []

            def launch(command, **kwargs):
                captured.append(command)
                output = Path(command[command.index("-m") + 1])
                model = output / "point_cloud/iteration_3000/point_cloud.ply"
                model.parent.mkdir(parents=True)
                model.write_bytes(b"ply\nend_header\n")
                (output / "demo_progress.json").write_text(
                    json.dumps({"iteration": 3000, "loss": 0.02, "gaussians": 10}),
                    encoding="utf-8",
                )

                class Process:
                    def poll(self): return 0
                    def wait(self, timeout=None): return 0

                return Process()

            try:
                with patch("core.reconstruction.jobs.subprocess.Popen", side_effect=launch):
                    manager.submit(job["id"], root / "source", {"images": 3})
                    manager.pending.join()
                result = manager.snapshot(job["id"])
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["gaussians"], 10)
                self.assertIn("--demo_progress", captured[0])
                self.assertIn("--white_background", captured[0])
            finally:
                manager.close()

    def test_cancel_running_job_releases_queue(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manager = JobManager(root / "runtime", root / "FastGS", "training-python")
            started = threading.Event()
            terminated = threading.Event()
            job = manager.create("cancel", 3000, True)

            class BlockingProcess:
                def poll(self): return -15 if terminated.is_set() else None
                def terminate(self): terminated.set()
                def kill(self): terminated.set()
                def wait(self, timeout=None):
                    terminated.wait(timeout=timeout or 3)
                    return -15

            try:
                with patch("core.reconstruction.jobs.subprocess.Popen", side_effect=lambda *args, **kwargs: (started.set(), BlockingProcess())[1]):
                    manager.submit(job["id"], root / "source", {"images": 3})
                    self.assertTrue(started.wait(3))
                    manager.cancel(job["id"])
                    manager.pending.join()
                self.assertTrue(terminated.is_set())
                self.assertEqual(manager.snapshot(job["id"])["status"], "cancelled")
            finally:
                manager.close()


if __name__ == "__main__":
    unittest.main()
