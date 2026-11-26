"""Small real-render regression tests; no downloaded assets required."""
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image
from vtk.util.numpy_support import vtk_to_numpy

from model_to_3dgs import build_glb_scene, render_dataset, build_ballstick_scene


def make_glb(path, alpha_mode="OPAQUE"):
    # Six independently textured faces; shared mesh instanced under a parent.
    corners = np.array([
        [-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
        [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1],
    ], dtype=np.float32)
    faces = [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4],
             [3, 7, 6, 2], [0, 4, 7, 3], [1, 2, 6, 5]]
    positions = corners[np.array(faces)].reshape(-1, 3).astype("<f4")
    uv = np.tile([[0, 0], [1, 0], [1, 1], [0, 1]], (6, 1)).astype("<f4")
    indices = np.array([i * 4 + j for i in range(6) for j in [0, 1, 2, 0, 2, 3]], dtype="<u2")
    pixels = np.zeros((32, 32, 3), dtype=np.uint8)
    pixels[:, :16] = [240, 25, 25]
    pixels[:, 16:] = [25, 240, 25]
    png = io.BytesIO()
    Image.fromarray(pixels).save(png, format="PNG")
    payload = bytearray()
    views = []
    for block in [positions.tobytes(), uv.tobytes(), indices.tobytes(), png.getvalue()]:
        payload.extend(b"\0" * (-len(payload) % 4))
        views.append({"buffer": 0, "byteOffset": len(payload), "byteLength": len(block)})
        payload.extend(block)
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"translation": [7, -3, 2], "children": [1, 2]},
                  {"mesh": 0, "scale": [1, 2, 0.5]},
                  {"mesh": 0, "translation": [4, 0, 0], "scale": [0.5, 0.5, 0.5]}],
        "buffers": [{"byteLength": len(payload)}], "bufferViews": views,
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": 24, "type": "VEC3",
             "min": [-1, -1, -1], "max": [1, 1, 1]},
            {"bufferView": 1, "componentType": 5126, "count": 24, "type": "VEC2"},
            {"bufferView": 2, "componentType": 5123, "count": 36, "type": "SCALAR"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1},
                                      "indices": 2, "material": 0}]}],
        "images": [{"bufferView": 3, "mimeType": "image/png"}],
        "textures": [{"source": 0}],
        "materials": [{"doubleSided": True, "alphaMode": alpha_mode,
                       "pbrMetallicRoughness": {"baseColorTexture": {"index": 0},
                                                "metallicFactor": 0, "roughnessFactor": 1}}],
    }
    encoded = json.dumps(doc).encode()
    encoded += b" " * (-len(encoded) % 4)
    payload.extend(b"\0" * (-len(payload) % 4))
    total = 12 + 8 + len(encoded) + 8 + len(payload)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, total)
                     + struct.pack("<II", len(encoded), 0x4E4F534A) + encoded
                     + struct.pack("<II", len(payload), 0x004E4942) + payload)


class GLBPipelineTests(unittest.TestCase):
    def test_textured_render_and_legacy_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "纹理模型.glb"
            make_glb(source)
            scene = build_glb_scene(source)
            self.assertEqual(len(scene.actors), 2)
            xyz = vtk_to_numpy(scene.surface_polydata.GetPoints().GetData())
            self.assertAlmostEqual(float(np.linalg.norm(xyz, axis=1).max()), 1, places=5)
            for actor in scene.actors:
                self.assertIsNotNone(actor.GetProperty().GetTexture("albedoTex"))
            out = root / "glb_dataset"
            render_dataset(scene, out, train_views=3, test_views=1, width=96, height=64,
                           camera_distance=4, max_init_points=20)
            textured_pixels = 0
            expected_keys = {"camera_angle_x", "fl_x", "fl_y", "cx", "cy", "w", "h",
                             "white_background", "frames"}
            for split, count in [("train", 3), ("test", 1)]:
                info = json.loads((out / f"transforms_{split}.json").read_text())
                self.assertEqual(set(info), expected_keys)
                self.assertEqual(len(info["frames"]), count)
                for frame in info["frames"]:
                    stem = Path(frame["file_path"]).name
                    rgb = np.asarray(Image.open(out / split / f"{stem}.png"))
                    mask = np.asarray(Image.open(out / "masks" / split / f"{stem}.png")) > 0
                    depth = np.load(out / "depth" / split / f"{stem}.npy")
                    self.assertEqual(rgb.shape, (64, 96, 3))
                    self.assertEqual(depth.dtype, np.float32)
                    self.assertTrue(mask.any())
                    self.assertTrue(np.all(depth[mask] > 0))
                    self.assertTrue(np.all(depth[~mask] == 0))
                    textured_pixels += np.count_nonzero(mask & (np.abs(rgb[:, :, 0].astype(int) - rgb[:, :, 1]) > 50))
                    pose = np.array(frame["transform_matrix"])
                    np.testing.assert_allclose(pose[:3, :3].T @ pose[:3, :3], np.eye(3), atol=1e-6)
                    # Unproject the depth using EXPORTED camera intrinsics/pose.
                    # Every reconstructed foreground point must lie inside the
                    # rendered mesh's bounds (allow one edge pixel tolerance).
                    y, x = np.nonzero(mask)
                    z = depth[mask]
                    cam = np.column_stack([(x + 0.5 - info["cx"]) * z / info["fl_x"],
                                           -(y + 0.5 - info["cy"]) * z / info["fl_y"], -z])
                    world = cam @ pose[:3, :3].T + pose[:3, 3]
                    self.assertTrue(np.all(world >= xyz.min(axis=0) - 0.08))
                    self.assertTrue(np.all(world <= xyz.max(axis=0) + 0.08))
            self.assertGreater(textured_pixels, 100)
            ply = (out / "points3d.ply").read_bytes()
            self.assertIn(b"element vertex 20\n", ply)
            meta = json.loads((out / "scene_meta.json").read_text())
            self.assertEqual(meta["dataset"]["initialization_points"], 20)
            self.assertEqual(meta["kind"], "glb")
            # Ensure the existing XYZ branch still emits the identical schema.
            atom = root / "atom.xyz"
            atom.write_text("1\nfixture\nC 0 0 0\n")
            legacy = root / "legacy"
            render_dataset(build_ballstick_scene(atom), legacy, train_views=1, test_views=0,
                           width=32, height=32, max_init_points=20)
            old = json.loads((legacy / "transforms_train.json").read_text())
            self.assertEqual(set(old), expected_keys)

    def test_original_coordinates_and_node_transforms(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "instances.glb"
            make_glb(source)
            scene = build_glb_scene(source, normalize=False)
            points = vtk_to_numpy(scene.surface_polydata.GetPoints().GetData())
            np.testing.assert_allclose(points.min(axis=0), [6, -5, 1.5])
            np.testing.assert_allclose(points.max(axis=0), [11.5, -1, 2.5])
            np.testing.assert_allclose(scene.center, [8.75, -3, 2])
            actor_bounds = np.array([actor.GetBounds() for actor in scene.actors])
            np.testing.assert_allclose(actor_bounds[:, ::2].min(axis=0), points.min(axis=0))
            np.testing.assert_allclose(actor_bounds[:, 1::2].max(axis=0), points.max(axis=0))

    def test_reject_transparency_and_invalid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "invalid.glb"
            source.write_bytes(b"not a GLB")
            with self.assertRaisesRegex(ValueError, "header"):
                build_glb_scene(source)
            make_glb(source, alpha_mode="BLEND")
            with self.assertRaisesRegex(ValueError, "transparency"):
                build_glb_scene(source)


if __name__ == "__main__":
    unittest.main()
