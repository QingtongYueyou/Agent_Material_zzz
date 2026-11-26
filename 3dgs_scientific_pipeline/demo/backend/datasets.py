"""Validate uploaded NeRF Synthetic datasets before handing them to FastGS."""
from __future__ import annotations

import json
import math
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath

from PIL import Image

MAX_BYTES = 2 * 1024**3
MAX_FILES = 6000
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}


class DatasetError(ValueError):
    pass


def safe_path(root: Path, name: str) -> Path:
    """Reject Windows paths too, even when the server runs on Linux."""
    if not isinstance(name, str) or not name:
        raise DatasetError('图片路径必须是非空字符串。')
    name = name.replace('\\', '/')
    parts = PurePosixPath(name).parts
    if not parts or name.startswith('/') or any(p in {'..', ''} or ':' in p for p in parts):
        raise DatasetError('文件路径不合法，请使用数据集内部的相对路径。')
    result = (root / Path(*parts)).resolve()
    if not result.is_relative_to(root.resolve()):
        raise DatasetError('文件路径超出了数据集目录。')
    return result


def extract_archive(archive: Path, destination: Path) -> None:
    try:
        with zipfile.ZipFile(archive) as z:
            items = z.infolist()
            if len(items) > MAX_FILES or sum(i.file_size for i in items) > MAX_BYTES:
                raise DatasetError('数据集解压后不得超过 2 GB 或 6000 个文件。')
            targets: set[Path] = set()
            for item in items:
                path = safe_path(destination, item.filename)
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise DatasetError('数据集不能包含符号链接。')
                if path in targets and not item.is_dir():
                    raise DatasetError('压缩包中存在重复文件路径。')
                targets.add(path)
            for item in items:
                path = safe_path(destination, item.filename)
                if item.is_dir():
                    path.mkdir(parents=True, exist_ok=True)
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(item) as src, path.open('wb') as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        raise DatasetError('无法读取 ZIP，请检查压缩包是否完整且未加密。') from exc


def dataset_root(root: Path) -> Path:
    candidates = [p.parent for p in root.rglob('transforms_train.json') if '__MACOSX' not in p.parts]
    if len(candidates) != 1:
        raise DatasetError('请上传一个数据集，包含且仅包含一个 transforms_train.json。普通照片的相机估计将在后续版本支持。')
    return candidates[0]


def _image_for_frame(root: Path, name: str) -> Path:
    path = safe_path(root, name)
    # FastGS's synthetic reader appends .png unconditionally. Normalize below.
    candidates = [path] if path.suffix.lower() in IMAGE_EXTENSIONS else [path.with_suffix(x) for x in ('.png', '.jpg', '.jpeg', '.webp')]
    found = next((p for p in candidates if p.is_file()), None)
    if found is None:
        raise DatasetError(f'找不到相机参数对应的图片：{name}')
    return found


def validate_dataset(root: Path, *, normalize: bool = True) -> dict:
    total = 0
    train_count = 0
    has_test = False
    for split in ('train', 'test'):
        file = root / f'transforms_{split}.json'
        if not file.exists():
            if split == 'train':
                raise DatasetError('缺少 transforms_train.json。')
            if normalize:
                train = json.loads((root / 'transforms_train.json').read_text('utf-8'))
                file.write_text(json.dumps({**train, 'frames': []}), encoding='utf-8')
            continue
        try:
            data = json.loads(file.read_text('utf-8-sig'))
            if not isinstance(data, dict):
                raise DatasetError('相机参数必须是包含 camera_angle_x 和 frames 的 JSON 对象。')
            angle = data.get('camera_angle_x')
            if not isinstance(angle, (int, float)) or not math.isfinite(angle) or not 0 < angle < math.pi:
                raise DatasetError('相机参数需要有效的 camera_angle_x（弧度）。')
            frames = data['frames']
            if not isinstance(frames, list) or len(frames) > MAX_FILES:
                raise DatasetError('相机帧列表不合法或数量过多。')
            if split == 'train' and len(frames) < 3:
                raise DatasetError('至少需要 3 张有相机参数的训练图片。')
            positions = set()
            for i, frame in enumerate(frames):
                matrix = frame['transform_matrix']
                if (not isinstance(matrix, list) or len(matrix) != 4 or
                    any(not isinstance(row, list) or len(row) != 4 for row in matrix) or
                    any(not isinstance(v, (int, float)) or not math.isfinite(v) for row in matrix for v in row)):
                    raise DatasetError('相机 transform_matrix 必须是有效的 4×4 矩阵。')
                if any(abs(matrix[3][j] - (1 if j == 3 else 0)) > 1e-5 for j in range(4)):
                    raise DatasetError('相机矩阵最后一行必须为 [0, 0, 0, 1]。')
                a, b, c = matrix[0][:3], matrix[1][:3], matrix[2][:3]
                determinant = a[0]*(b[1]*c[2]-b[2]*c[1]) - a[1]*(b[0]*c[2]-b[2]*c[0]) + a[2]*(b[0]*c[1]-b[1]*c[0])
                if abs(determinant) < 1e-8:
                    raise DatasetError('相机矩阵不可逆，请检查相机位姿。')
                positions.add(tuple(round(matrix[j][3], 6) for j in range(3)))
                source = _image_for_frame(root, frame['file_path'])
                # Inspect metadata before decoding to bound image allocation.
                with Image.open(source) as image:
                    if image.width * image.height > 40_000_000:
                        raise DatasetError('单张图片不得超过 4000 万像素。')
                    image.verify()
                if normalize:
                    target = root / '_demo_images' / split / f'{i:05d}.png'
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with Image.open(source) as image:
                        image.convert('RGBA').save(target)
                    frame['file_path'] = f'./_demo_images/{split}/{i:05d}'
            if split == 'train' and len(positions) < 2:
                raise DatasetError('训练相机位置完全相同，需要不同视角的相机位姿。')
            if normalize:
                file.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            total += len(frames)
            if split == 'train':
                train_count = len(frames)
            else:
                has_test = bool(frames)
        except DatasetError:
            raise
        except (KeyError, ValueError, TypeError, OSError, Image.DecompressionBombError) as exc:
            raise DatasetError(f'{file.name} 或对应图片无效，请检查数据集。') from exc
    return {'images': train_count, 'total_images': total, 'train_images': train_count, 'has_test': has_test,
            'initialization': 'provided' if (root / 'points3d.ply').exists() else 'random'}
