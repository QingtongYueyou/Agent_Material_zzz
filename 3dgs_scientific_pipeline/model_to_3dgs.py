#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Scientific model -> synthetic multi-view dataset for 3D Gaussian Splatting.

Supported inputs:
  * Ball-stick: XYZ, CIF
  * Phase field: VTK STRUCTURED_GRID with a categorical point scalar (default: eta)
  * Textured static meshes: GLB (glTF 2.0, opaque materials)

Outputs (NeRF-synthetic compatible):
  dataset/
    train/r_000.png ...
    test/r_000.png ...
    masks/train/r_000.png ...
    masks/test/r_000.png ...
    depth/train/r_000.npy ...      # metric camera-space depth
    depth/test/r_000.npy ...
    transforms_train.json
    transforms_test.json
    points3d.ply                   # GT-derived initialization cloud
    scene_meta.json

The camera poses written to transforms_*.json follow the Blender/OpenGL
camera-to-world convention used by NeRF Synthetic: +X right, +Y up,
-Z looking direction.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shlex
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image
import vtk
from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy


# -----------------------------------------------------------------------------
# Element appearance / bond inference
# -----------------------------------------------------------------------------

# Covalent radii in Angstrom (small table is enough for the selected six models,
# with a few common extras for reuse).
COVALENT_RADIUS = {
    "H": 0.31,
    "B": 0.85,
    "C": 0.76,
    "N": 0.71,
    "O": 0.66,
    "F": 0.57,
    "Mg": 1.41,
    "Al": 1.21,
    "Si": 1.11,
    "P": 1.07,
    "S": 1.05,
    "Cl": 1.02,
    "Fe": 1.24,
    "Ni": 1.21,
    "Cu": 1.32,
    "Zn": 1.22,
}

# CPK-like RGB colors, 0-255.
ELEMENT_COLOR = {
    "H": (245, 245, 245),
    "B": (255, 181, 181),
    "C": (70, 70, 70),
    "N": (48, 80, 248),
    "O": (255, 13, 13),
    "F": (144, 224, 80),
    "Mg": (138, 255, 0),
    "Al": (191, 166, 166),
    "Si": (240, 200, 160),
    "P": (255, 128, 0),
    "S": (255, 255, 48),
    "Cl": (31, 240, 31),
    "Fe": (224, 102, 51),
    "Ni": (80, 208, 80),
    "Cu": (200, 128, 51),
    "Zn": (125, 128, 176),
}

DEFAULT_ELEMENT_COLOR = (170, 170, 190)
DEFAULT_COVALENT_RADIUS = 1.10
BOND_COLOR = (115, 115, 115)

# Per-element display-radius overrides (multiplied by covalent radius).
# When an element is missing from this table the per-model --atom-radius-scale
# is used instead. Mg and Al are tuned larger for ball-stick clarity.
DEFAULT_ATOM_RADIUS_TABLE: Dict[str, float] = {
    "Mg": 0.48,
    "Al": 0.43,
}


def parse_atom_radius_table(spec: Optional[str]) -> Dict[str, float]:
    """Parse "Mg=0.6,Al=0.5" style overrides on top of DEFAULT_ATOM_RADIUS_TABLE."""
    out: Dict[str, float] = dict(DEFAULT_ATOM_RADIUS_TABLE)
    if not spec:
        return out
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            raise ValueError(f"--atom-radius-table entry must be EL=VAL, got '{chunk}'")
        k, v = chunk.split("=", 1)
        out[canonical_element(k.strip())] = float(v.strip())
    return out


def atom_radius_for_element(
    el: str,
    default_scale: float,
    table: Dict[str, float],
) -> float:
    scale = table.get(el, default_scale)
    return scale * radius_for_element(el)


@dataclass
class AtomModel:
    elements: List[str]
    positions: np.ndarray  # (N,3), original coordinates
    cell: Optional[np.ndarray] = None  # (3,3), row vectors a,b,c if known
    source_format: str = "unknown"


@dataclass
class BuiltScene:
    actors: List[vtk.vtkActor]
    surface_polydata: vtk.vtkPolyData
    center: np.ndarray
    radius: float
    metadata: Dict


# -----------------------------------------------------------------------------
# Parsing helpers
# -----------------------------------------------------------------------------

def canonical_element(token: str) -> str:
    m = re.match(r"([A-Za-z]+)", str(token).strip())
    if not m:
        return str(token)
    s = m.group(1)
    return s[0].upper() + s[1:].lower()


def read_xyz(path: Path) -> AtomModel:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    if not lines:
        raise ValueError(f"Empty XYZ file: {path}")
    try:
        n_expected = int(lines[0].strip())
        data_lines = lines[2:]
    except ValueError:
        n_expected = None
        data_lines = lines

    elements: List[str] = []
    xyz: List[List[float]] = []
    for line in data_lines:
        parts = line.split()
        if len(parts) < 4:
            continue
        try:
            p = [float(parts[1]), float(parts[2]), float(parts[3])]
        except ValueError:
            continue
        elements.append(canonical_element(parts[0]))
        xyz.append(p)

    if n_expected is not None and len(xyz) != n_expected:
        print(f"[warn] XYZ header says {n_expected} atoms, parsed {len(xyz)}")
    if not xyz:
        raise ValueError(f"No atoms parsed from {path}")
    return AtomModel(elements, np.asarray(xyz, dtype=np.float64), None, "xyz")


def parse_cif_number(text: str) -> float:
    # 12.34(5) -> 12.34
    text = text.strip().strip("'\"")
    text = re.sub(r"\([^)]*\)$", "", text)
    return float(text)


def cell_matrix_from_lengths_angles(
    a: float, b: float, c: float, alpha_deg: float, beta_deg: float, gamma_deg: float
) -> np.ndarray:
    alpha = math.radians(alpha_deg)
    beta = math.radians(beta_deg)
    gamma = math.radians(gamma_deg)
    av = np.array([a, 0.0, 0.0], dtype=np.float64)
    bv = np.array([b * math.cos(gamma), b * math.sin(gamma), 0.0], dtype=np.float64)
    cx = c * math.cos(beta)
    if abs(math.sin(gamma)) < 1e-12:
        raise ValueError("Invalid CIF cell: sin(gamma) is zero")
    cy = c * (math.cos(alpha) - math.cos(beta) * math.cos(gamma)) / math.sin(gamma)
    cz2 = max(c * c - cx * cx - cy * cy, 0.0)
    cv = np.array([cx, cy, math.sqrt(cz2)], dtype=np.float64)
    return np.stack([av, bv, cv], axis=0)


def read_cif(path: Path) -> AtomModel:
    raw_lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    lines = [ln.strip() for ln in raw_lines]

    cell_values: Dict[str, float] = {}
    keys = {
        "_cell_length_a", "_cell_length_b", "_cell_length_c",
        "_cell_angle_alpha", "_cell_angle_beta", "_cell_angle_gamma",
    }
    for ln in lines:
        if not ln or ln.startswith("#"):
            continue
        parts = shlex.split(ln)
        if parts and parts[0] in keys and len(parts) >= 2:
            cell_values[parts[0]] = parse_cif_number(parts[1])

    required = list(keys)
    missing = [k for k in required if k not in cell_values]
    if missing:
        raise ValueError(f"CIF missing cell parameters {missing}: {path}")

    cell = cell_matrix_from_lengths_angles(
        cell_values["_cell_length_a"],
        cell_values["_cell_length_b"],
        cell_values["_cell_length_c"],
        cell_values["_cell_angle_alpha"],
        cell_values["_cell_angle_beta"],
        cell_values["_cell_angle_gamma"],
    )

    atom_headers = None
    atom_rows: List[List[str]] = []
    i = 0
    while i < len(lines):
        if lines[i].lower() != "loop_":
            i += 1
            continue
        i += 1
        headers = []
        while i < len(lines) and lines[i].startswith("_"):
            headers.append(lines[i].split()[0])
            i += 1
        if "_atom_site_fract_x" not in headers:
            # Skip this loop's data.
            while i < len(lines):
                s = lines[i]
                if not s:
                    i += 1
                    continue
                if s.lower() == "loop_" or s.startswith("_") or s.lower().startswith("data_"):
                    break
                i += 1
            continue

        atom_headers = headers
        while i < len(lines):
            s = lines[i]
            if not s:
                i += 1
                continue
            if s.lower() == "loop_" or s.startswith("_") or s.lower().startswith("data_"):
                break
            tokens = shlex.split(s)
            if len(tokens) >= len(headers):
                atom_rows.append(tokens[: len(headers)])
            i += 1
        break

    if atom_headers is None or not atom_rows:
        raise ValueError(f"No fractional atom loop found in CIF: {path}")

    idx = {h: j for j, h in enumerate(atom_headers)}
    element_col = idx.get("_atom_site_type_symbol", idx.get("_atom_site_label"))
    if element_col is None:
        raise ValueError("CIF atom loop has neither type_symbol nor label")

    elements = []
    frac = []
    for row in atom_rows:
        elements.append(canonical_element(row[element_col]))
        frac.append([
            parse_cif_number(row[idx["_atom_site_fract_x"]]),
            parse_cif_number(row[idx["_atom_site_fract_y"]]),
            parse_cif_number(row[idx["_atom_site_fract_z"]]),
        ])
    frac_arr = np.asarray(frac, dtype=np.float64)
    # Row-vector convention: frac @ [a;b;c]
    cart = frac_arr @ cell
    return AtomModel(elements, cart, cell, "cif")


def read_atom_model(path: Path) -> AtomModel:
    ext = path.suffix.lower()
    if ext == ".xyz":
        return read_xyz(path)
    if ext == ".cif":
        return read_cif(path)
    raise ValueError(f"Unsupported ball-stick format in v1: {ext}")


# -----------------------------------------------------------------------------
# Geometry helpers
# -----------------------------------------------------------------------------

def radius_for_element(el: str) -> float:
    return COVALENT_RADIUS.get(el, DEFAULT_COVALENT_RADIUS)


def color_for_element(el: str) -> Tuple[int, int, int]:
    return ELEMENT_COLOR.get(el, DEFAULT_ELEMENT_COLOR)


def infer_bonds(
    elements: Sequence[str], positions: np.ndarray,
    factor: float = 1.20, min_distance: float = 0.35,
    absolute_cutoff: Optional[float] = None,
) -> np.ndarray:
    """Infer bonds by distance < factor*(r_cov_i+r_cov_j), no PBC wrapping.

    This is deliberate for rendering a finite cluster: periodic wrap bonds would
    create cylinders that cross the unit-cell boundary to image atoms.
    """
    n = len(elements)
    if n < 2:
        return np.empty((0, 2), dtype=np.int32)
    radii = np.asarray([radius_for_element(e) for e in elements], dtype=np.float64)
    # Selected models are <= 984 atoms, so a dense distance matrix is small and fast.
    diff = positions[:, None, :] - positions[None, :, :]
    d2 = np.einsum("ijk,ijk->ij", diff, diff)
    if absolute_cutoff is None:
        threshold = factor * (radii[:, None] + radii[None, :])
    else:
        threshold = np.full((n, n), float(absolute_cutoff), dtype=np.float64)
    mask = (d2 > min_distance * min_distance) & (d2 <= threshold * threshold)
    ii, jj = np.where(np.triu(mask, 1))
    return np.column_stack([ii, jj]).astype(np.int32)


def compute_normalization(points: np.ndarray, pad: float = 0.0) -> Tuple[np.ndarray, float, float]:
    mins = points.min(axis=0) - pad
    maxs = points.max(axis=0) + pad
    center = 0.5 * (mins + maxs)
    halfdiag = 0.5 * np.linalg.norm(maxs - mins)
    if halfdiag < 1e-12:
        halfdiag = 1.0
    scale = 1.0 / halfdiag
    return center, scale, halfdiag


def add_rgb_array(poly: vtk.vtkPolyData, rgb: Tuple[int, int, int], name: str = "RGB") -> None:
    n = poly.GetNumberOfPoints()
    arr = vtk.vtkUnsignedCharArray()
    arr.SetName(name)
    arr.SetNumberOfComponents(3)
    arr.SetNumberOfTuples(n)
    arr.FillComponent(0, int(rgb[0]))
    arr.FillComponent(1, int(rgb[1]))
    arr.FillComponent(2, int(rgb[2]))
    poly.GetPointData().AddArray(arr)
    poly.GetPointData().SetActiveScalars(name)


def actor_from_polydata(
    poly: vtk.vtkPolyData,
    color: Optional[Tuple[int, int, int]] = None,
    smooth: bool = True,
    specular: float = 0.06,
) -> vtk.vtkActor:
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(poly)
    if color is None and poly.GetPointData().GetArray("RGB") is not None:
        mapper.SetScalarModeToUsePointData()
        mapper.SelectColorArray("RGB")
        mapper.SetColorModeToDirectScalars()
        mapper.ScalarVisibilityOn()
    else:
        mapper.ScalarVisibilityOff()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    prop = actor.GetProperty()
    if color is not None:
        prop.SetColor(*(np.asarray(color) / 255.0))
    if smooth:
        prop.SetInterpolationToPhong()
    else:
        prop.SetInterpolationToFlat()
    prop.SetAmbient(0.24)
    prop.SetDiffuse(0.78)
    prop.SetSpecular(specular)
    prop.SetSpecularPower(18.0)
    return actor


def transform_polydata(poly: vtk.vtkPolyData, center: np.ndarray, scale: float) -> vtk.vtkPolyData:
    tf = vtk.vtkTransform()
    # vtkTransform concatenates in PreMultiply mode by default; use explicit matrix.
    mat = vtk.vtkMatrix4x4()
    mat.Identity()
    mat.SetElement(0, 0, scale)
    mat.SetElement(1, 1, scale)
    mat.SetElement(2, 2, scale)
    mat.SetElement(0, 3, -scale * center[0])
    mat.SetElement(1, 3, -scale * center[1])
    mat.SetElement(2, 3, -scale * center[2])
    tf.SetMatrix(mat)
    f = vtk.vtkTransformPolyDataFilter()
    f.SetTransform(tf)
    f.SetInputData(poly)
    f.Update()
    out = vtk.vtkPolyData()
    out.DeepCopy(f.GetOutput())
    return out


def build_ballstick_scene(
    path: Path,
    normalize: bool = True,
    bond_factor: float = 1.20,
    bond_cutoff: Optional[float] = None,
    atom_radius_scale: float = 0.36,
    atom_radius_table: Optional[Dict[str, float]] = None,
    bond_radius_scale: float = 0.15,
    sphere_theta: int = 16,
    sphere_phi: int = 12,
    tube_sides: int = 10,
) -> BuiltScene:
    model = read_atom_model(path)
    positions = model.positions.copy()
    elements = model.elements
    bonds = infer_bonds(elements, positions, factor=bond_factor, absolute_cutoff=bond_cutoff)

    table = atom_radius_table if atom_radius_table is not None else DEFAULT_ATOM_RADIUS_TABLE

    max_atom_r = max(atom_radius_for_element(e, atom_radius_scale, table) for e in elements)
    orig_center, scale, orig_radius = compute_normalization(positions, pad=max_atom_r)
    if not normalize:
        scale = 1.0
        orig_center = np.zeros(3, dtype=np.float64)
    p = (positions - orig_center) * scale

    actors: List[vtk.vtkActor] = []
    append = vtk.vtkAppendPolyData()

    # One glyph actor per element type -> efficient even for 984 atoms.
    for el in sorted(set(elements)):
        inds = [i for i, e in enumerate(elements) if e == el]
        vtk_pts = vtk.vtkPoints()
        for i in inds:
            vtk_pts.InsertNextPoint(*p[i])
        point_poly = vtk.vtkPolyData()
        point_poly.SetPoints(vtk_pts)

        sphere = vtk.vtkSphereSource()
        sphere.SetRadius(atom_radius_for_element(el, atom_radius_scale, table) * scale)
        sphere.SetThetaResolution(sphere_theta)
        sphere.SetPhiResolution(sphere_phi)
        sphere.Update()

        glyph = vtk.vtkGlyph3D()
        glyph.SetInputData(point_poly)
        glyph.SetSourceConnection(sphere.GetOutputPort())
        glyph.ScalingOff()
        glyph.OrientOff()
        glyph.Update()
        g = vtk.vtkPolyData()
        g.DeepCopy(glyph.GetOutput())
        rgb = color_for_element(el)
        add_rgb_array(g, rgb)
        append.AddInputData(g)
        actors.append(actor_from_polydata(g, color=rgb, smooth=True, specular=0.08))

    # Bonds as one line polydata + one tube filter.
    bond_tube_poly = None
    if len(bonds):
        pts = vtk.vtkPoints()
        lines = vtk.vtkCellArray()
        for a, b in bonds:
            ia = pts.InsertNextPoint(*p[a])
            ib = pts.InsertNextPoint(*p[b])
            line = vtk.vtkLine()
            line.GetPointIds().SetId(0, ia)
            line.GetPointIds().SetId(1, ib)
            lines.InsertNextCell(line)
        line_poly = vtk.vtkPolyData()
        line_poly.SetPoints(pts)
        line_poly.SetLines(lines)
        tube = vtk.vtkTubeFilter()
        tube.SetInputData(line_poly)
        # Fixed original-unit bond radius, scaled with the scene.
        med_cov = float(np.median([radius_for_element(e) for e in elements]))
        tube.SetRadius(max(0.10, bond_radius_scale * med_cov) * scale)
        tube.SetNumberOfSides(tube_sides)
        tube.CappingOn()
        tube.Update()
        bond_tube_poly = vtk.vtkPolyData()
        bond_tube_poly.DeepCopy(tube.GetOutput())
        add_rgb_array(bond_tube_poly, BOND_COLOR)
        append.AddInputData(bond_tube_poly)
        actors.insert(0, actor_from_polydata(bond_tube_poly, color=BOND_COLOR, smooth=True, specular=0.03))

    append.Update()
    surface = vtk.vtkPolyData()
    surface.DeepCopy(append.GetOutput())
    radius = 1.0 if normalize else float(orig_radius)

    counts = {el: elements.count(el) for el in sorted(set(elements))}
    meta = {
        "kind": "ballstick",
        "source": str(path),
        "source_format": model.source_format,
        "atom_count": len(elements),
        "element_counts": counts,
        "bond_count": int(len(bonds)),
        "bond_factor": bond_factor,
        "bond_cutoff_absolute": bond_cutoff,
        "bond_radius_scale": bond_radius_scale,
        "atom_radius_default_scale": atom_radius_scale,
        "atom_radius_table": dict(table),
        "normalization": {
            "enabled": normalize,
            "original_center": orig_center.tolist(),
            "scale_to_dataset": float(scale),
            "original_bounding_radius": float(orig_radius),
        },
    }
    return BuiltScene(actors, surface, np.zeros(3), radius, meta)


# -----------------------------------------------------------------------------
# Phase-field categorical cutaway
# -----------------------------------------------------------------------------

def phase_palette(label_values: np.ndarray) -> Dict[int, Tuple[int, int, int]]:
    """Deterministic high-contrast colors using golden-ratio hue stepping."""
    import colorsys
    out: Dict[int, Tuple[int, int, int]] = {}
    phi = 0.618033988749895
    h = 0.08
    for label in sorted(int(x) for x in label_values):
        h = (h + phi) % 1.0
        s = 0.60 + 0.12 * ((label * 37) % 3) / 2.0
        v = 0.88 + 0.08 * ((label * 17) % 2)
        rgb = colorsys.hsv_to_rgb(h, min(s, 0.82), min(v, 0.98))
        out[label] = tuple(int(round(255 * c)) for c in rgb)
    return out


def majority_cell_labels(point_labels: np.ndarray, dims: Tuple[int, int, int]) -> np.ndarray:
    nx, ny, nz = dims
    lab = point_labels.reshape((nz, ny, nx), order="C")
    corners = np.stack([
        lab[:-1, :-1, :-1], lab[:-1, :-1, 1:],
        lab[:-1, 1:, :-1],  lab[:-1, 1:, 1:],
        lab[1:, :-1, :-1],  lab[1:, :-1, 1:],
        lab[1:, 1:, :-1],   lab[1:, 1:, 1:],
    ], axis=-1)
    unique = np.unique(point_labels)
    # <=23 labels for the selected models: this is memory-safe (~22 MB).
    counts = np.stack([(corners == val).sum(axis=-1) for val in unique], axis=-1)
    return unique[np.argmax(counts, axis=-1)]


def build_phase_cutaway_polydata(
    grid: vtk.vtkStructuredGrid,
    scalar_name: str = "eta",
    cutaway: str = "corner",
    normalize: bool = True,
) -> Tuple[vtk.vtkPolyData, Dict]:
    _dims = [0, 0, 0]
    grid.GetDimensions(_dims)
    dims = tuple(int(v) for v in _dims)
    nx, ny, nz = dims
    if min(dims) < 2:
        raise ValueError(f"Structured grid too small: {dims}")

    arr = grid.GetPointData().GetArray(scalar_name)
    if arr is None:
        arr = grid.GetPointData().GetScalars()
        if arr is None:
            raise ValueError(f"No point scalar found; requested '{scalar_name}'")
        scalar_name = arr.GetName() or scalar_name
    point_labels = vtk_to_numpy(arr).reshape(-1)
    # Labels may be stored as float but represent categorical integer IDs.
    if np.allclose(point_labels, np.round(point_labels), atol=1e-6):
        point_labels = np.round(point_labels).astype(np.int64)

    vtk_points = vtk_to_numpy(grid.GetPoints().GetData()).astype(np.float64)
    original_center, scale, original_radius = compute_normalization(vtk_points)
    if not normalize:
        scale = 1.0
        original_center = np.zeros(3, dtype=np.float64)
    pts = (vtk_points - original_center) * scale
    coords = pts.reshape((nz, ny, nx, 3), order="C")

    cell_label = majority_cell_labels(point_labels, dims)
    # Cell center from 8 structured corners.
    centers = (
        coords[:-1, :-1, :-1] + coords[:-1, :-1, 1:] +
        coords[:-1, 1:, :-1]  + coords[:-1, 1:, 1:] +
        coords[1:, :-1, :-1]  + coords[1:, :-1, 1:] +
        coords[1:, 1:, :-1]   + coords[1:, 1:, 1:]
    ) / 8.0

    keep = np.ones(cell_label.shape, dtype=bool)
    if cutaway == "corner":
        # Remove the +X,+Y,+Z octant in normalized world coordinates.
        keep &= ~((centers[..., 0] > 0.0) & (centers[..., 1] > 0.0) & (centers[..., 2] > 0.0))
    elif cutaway != "none":
        raise ValueError(f"Unknown phase cutaway: {cutaway}")

    unique_labels = np.unique(point_labels)
    palette = phase_palette(unique_labels)

    points_out = vtk.vtkPoints()
    polys = vtk.vtkCellArray()
    point_rgb = vtk.vtkUnsignedCharArray()
    point_rgb.SetName("RGB")
    point_rgb.SetNumberOfComponents(3)
    cell_rgb = vtk.vtkUnsignedCharArray()
    cell_rgb.SetName("CellRGB")
    cell_rgb.SetNumberOfComponents(3)
    label_out = vtk.vtkLongLongArray()
    label_out.SetName("eta_label")

    nk, nj, ni = keep.shape

    def visible_neighbor(k: int, j: int, i: int) -> bool:
        return 0 <= k < nk and 0 <= j < nj and 0 <= i < ni and bool(keep[k, j, i])

    def add_face(face_pts: Sequence[np.ndarray], label: int) -> None:
        rgb = palette[int(label)]
        quad = vtk.vtkQuad()
        for q, pnt in enumerate(face_pts):
            pid = points_out.InsertNextPoint(float(pnt[0]), float(pnt[1]), float(pnt[2]))
            quad.GetPointIds().SetId(q, pid)
            point_rgb.InsertNextTuple3(*rgb)
        polys.InsertNextCell(quad)
        cell_rgb.InsertNextTuple3(*rgb)
        label_out.InsertNextValue(int(label))

    # Emit only exposed faces: outer box + the three cutaway faces.
    for k in range(nk):
        for j in range(nj):
            for i in range(ni):
                if not keep[k, j, i]:
                    continue
                p000 = coords[k, j, i]
                p100 = coords[k, j, i + 1]
                p010 = coords[k, j + 1, i]
                p110 = coords[k, j + 1, i + 1]
                p001 = coords[k + 1, j, i]
                p101 = coords[k + 1, j, i + 1]
                p011 = coords[k + 1, j + 1, i]
                p111 = coords[k + 1, j + 1, i + 1]
                label = int(cell_label[k, j, i])
                if not visible_neighbor(k, j, i - 1):  # -i
                    add_face([p000, p001, p011, p010], label)
                if not visible_neighbor(k, j, i + 1):  # +i
                    add_face([p100, p110, p111, p101], label)
                if not visible_neighbor(k, j - 1, i):  # -j
                    add_face([p000, p100, p101, p001], label)
                if not visible_neighbor(k, j + 1, i):  # +j
                    add_face([p010, p011, p111, p110], label)
                if not visible_neighbor(k - 1, j, i):  # -k
                    add_face([p000, p010, p110, p100], label)
                if not visible_neighbor(k + 1, j, i):  # +k
                    add_face([p001, p101, p111, p011], label)

    poly = vtk.vtkPolyData()
    poly.SetPoints(points_out)
    poly.SetPolys(polys)
    poly.GetPointData().AddArray(point_rgb)
    poly.GetPointData().SetActiveScalars("RGB")
    poly.GetCellData().AddArray(cell_rgb)
    poly.GetCellData().AddArray(label_out)

    meta = {
        "structured_grid_dimensions": list(dims),
        "point_count": int(grid.GetNumberOfPoints()),
        "cell_count_original": int((nx - 1) * (ny - 1) * (nz - 1)),
        "surface_face_count": int(poly.GetNumberOfCells()),
        "scalar_name": scalar_name,
        "label_count": int(len(unique_labels)),
        "label_values": [int(x) if float(x).is_integer() else float(x) for x in unique_labels],
        "cutaway": cutaway,
        "normalization": {
            "enabled": normalize,
            "original_center": original_center.tolist(),
            "scale_to_dataset": float(scale),
            "original_bounding_radius": float(original_radius),
        },
    }
    return poly, meta


def build_phase_scene(
    path: Path,
    scalar_name: str = "eta",
    cutaway: str = "corner",
    normalize: bool = True,
) -> BuiltScene:
    reader = vtk.vtkDataSetReader()
    reader.SetFileName(str(path))
    reader.ReadAllScalarsOn()
    reader.Update()
    grid = reader.GetOutput()
    if not isinstance(grid, vtk.vtkStructuredGrid):
        # Python wrappers may expose base class; check dataset type string too.
        if grid.GetDataObjectType() != vtk.VTK_STRUCTURED_GRID:
            raise ValueError(f"Expected STRUCTURED_GRID in {path}, got {grid.GetClassName()}")

    poly, meta2 = build_phase_cutaway_polydata(grid, scalar_name, cutaway, normalize)

    # Direct point RGB: each emitted face owns its four points, so no color bleeding.
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(poly)
    mapper.SetScalarModeToUsePointData()
    mapper.SelectColorArray("RGB")
    mapper.SetColorModeToDirectScalars()
    mapper.ScalarVisibilityOn()
    mapper.InterpolateScalarsBeforeMappingOff()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetInterpolationToFlat()
    actor.GetProperty().SetAmbient(0.30)
    actor.GetProperty().SetDiffuse(0.74)
    actor.GetProperty().SetSpecular(0.02)

    meta = {"kind": "phase", "source": str(path), **meta2}
    radius = 1.0 if normalize else float(meta2["normalization"]["original_bounding_radius"])
    return BuiltScene([actor], poly, np.zeros(3), radius, meta)


# -----------------------------------------------------------------------------
# GLB import
# -----------------------------------------------------------------------------

def build_glb_scene(path: Path, normalize: bool = True) -> BuiltScene:
    """Import static textured actors, sharing world transforms with the PLY.

    Keep rendering/export in render_dataset so every input format uses exactly
    the same image, depth, split and camera conventions. Animation is frozen.
    Transparent surfaces are rejected because the existing masks and depth are
    defined by the opaque OpenGL depth buffer.
    """
    path = path.resolve()
    if path.suffix.lower() != ".glb":
        raise ValueError("The glb command expects a .glb file")
    with path.open("rb") as stream:
        header = stream.read(20)
        if len(header) != 20:
            raise ValueError(f"Truncated GLB header: {path}")
        magic, version, length, json_length, chunk_type = struct.unpack("<4s4I", header)
        if (magic != b"glTF" or version != 2 or chunk_type != 0x4E4F534A
                or length != path.stat().st_size or json_length > length - 20):
            raise ValueError(f"Expected a valid glTF 2.0 binary file: {path}")
        document = json.loads(stream.read(json_length))
    if document.get("skins") or any(
        primitive.get("targets")
        for mesh in document.get("meshes", []) for primitive in mesh.get("primitives", [])
    ):
        raise ValueError("Skinned/morph GLBs must first be exported as a static mesh")
    if any(m.get("alphaMode", "OPAQUE") != "OPAQUE" for m in document.get("materials", [])):
        raise ValueError("GLB uses transparency/alpha masking; export opaque materials for depth/mask consistency")
    supported_extensions = {"KHR_lights_punctual", "KHR_materials_unlit", "KHR_texture_transform"}
    unsupported = set(document.get("extensionsRequired", [])) - supported_extensions
    if unsupported:
        raise ValueError(f"Unsupported required GLB extensions: {sorted(unsupported)}; export standard glTF 2.0")
    optional_fallbacks = sorted(set(document.get("extensionsUsed", [])) - supported_extensions)
    if optional_fallbacks:
        print(f"[warn] Optional GLB extensions use core glTF fallback: {optional_fallbacks}")
    # The current VTK importer uses a single UV set and cannot mirror-wrap it.
    def check_texture_info(value):
        if isinstance(value, dict):
            if value.get("texCoord", 0) != 0:
                raise ValueError("GLB uses multiple UV sets; export textures using TEXCOORD_0")
            for child in value.values():
                check_texture_info(child)
        elif isinstance(value, list):
            for child in value:
                check_texture_info(child)
    check_texture_info(document.get("materials", []))
    if any(s.get(axis) == 33648 for s in document.get("samplers", []) for axis in ("wrapS", "wrapT")):
        raise ValueError("Mirrored texture wrapping is unsupported; bake textures before importing")

    importer = vtk.vtkGLTFImporter()
    import_window = vtk.vtkRenderWindow()
    import_window.SetOffScreenRendering(1)
    importer.SetRenderWindow(import_window)
    importer.SetFileName(str(path))
    errors = []
    importer.AddObserver(vtk.vtkCommand.ErrorEvent, lambda *_: errors.append("GLB importer error"))
    importer.Update()
    if errors:
        raise ValueError(f"Could not import {path}; see VTK diagnostic above")
    for index in range(importer.GetNumberOfAnimations()):
        importer.DisableAnimation(index)
    renderer = importer.GetRenderer()
    actors = []
    collection = renderer.GetActors()
    collection.InitTraversal()
    while True:
        actor = collection.GetNextActor()
        if actor is None:
            break
        if actor.GetVisibility() and actor.GetMapper() is not None:
            actor.GetMapper().Update()
            poly = actor.GetMapper().GetInput()
            if isinstance(poly, vtk.vtkPolyData) and poly.GetNumberOfPoints() > 0:
                actors.append(actor)
    if not actors:
        raise ValueError(f"GLB has no renderable mesh geometry: {path}")

    # Include glTF node hierarchy transforms BEFORE computing normalization.
    world_parts = []
    world_matrices = []
    for actor in actors:
        matrix = vtk.vtkMatrix4x4()
        matrix.DeepCopy(actor.GetMatrix())
        world_matrices.append(matrix)
        transform = vtk.vtkTransform()
        transform.SetMatrix(matrix)
        filt = vtk.vtkTransformPolyDataFilter()
        filt.SetInputData(actor.GetMapper().GetInput())
        filt.SetTransform(transform)
        filt.Update()
        poly = vtk.vtkPolyData()
        poly.DeepCopy(filt.GetOutput())
        world_parts.append(poly)
    points = np.concatenate([vtk_to_numpy(p.GetPoints().GetData()) for p in world_parts])
    if not np.isfinite(points).all():
        raise ValueError("GLB contains non-finite coordinates")
    bounds_center = (points.min(axis=0) + points.max(axis=0)) * 0.5
    original_radius = float(np.linalg.norm(points - bounds_center, axis=1).max())
    if original_radius <= 1e-12:
        raise ValueError("GLB geometry has zero extent")
    scale = 1.0 / original_radius if normalize else 1.0
    offset = bounds_center if normalize else np.zeros(3)
    normalizer = vtk.vtkMatrix4x4()
    normalizer.Identity()
    for axis in range(3):
        normalizer.SetElement(axis, axis, scale)
        normalizer.SetElement(axis, 3, -offset[axis] * scale)

    append = vtk.vtkAppendPolyData()
    for actor, matrix, world_poly in zip(actors, world_matrices, world_parts):
        combined = vtk.vtkMatrix4x4()
        vtk.vtkMatrix4x4.Multiply4x4(normalizer, matrix, combined)
        # Replace, rather than double-apply, the original actor/node transform.
        actor.SetPosition(0, 0, 0)
        actor.SetOrientation(0, 0, 0)
        actor.SetScale(1, 1, 1)
        actor.SetOrigin(0, 0, 0)
        actor.SetUserMatrix(combined)
        transform = vtk.vtkTransform()
        transform.SetMatrix(normalizer)
        filt = vtk.vtkTransformPolyDataFilter()
        filt.SetInputData(world_poly)
        filt.SetTransform(transform)
        filt.Update()
        poly = vtk.vtkPolyData()
        poly.DeepCopy(filt.GetOutput())
        # Initialization colors are material base colors, not baked lighting.
        # Full texture detail is retained on the actors used to render images.
        color = np.clip(np.asarray(actor.GetProperty().GetColor()) * 255, 0, 255).astype(np.uint8)
        rgb = numpy_to_vtk(np.tile(color, (poly.GetNumberOfPoints(), 1)), deep=True,
                           array_type=vtk.VTK_UNSIGNED_CHAR)
        rgb.SetName("RGB")
        poly.GetPointData().AddArray(rgb)
        append.AddInputData(poly)
    append.Update()
    surface = vtk.vtkPolyData()
    surface.DeepCopy(append.GetOutput())
    import_window.Finalize()
    metadata = {
        "kind": "glb", "source": str(path), "source_format": "glb",
        "actor_count": len(actors), "animation": "static default pose",
        "optional_extension_fallbacks": optional_fallbacks,
        "initialization_color": "material base color (texture detail is in rendered images)",
        "normalization": {
            "enabled": normalize, "original_center": offset.tolist(),
            "scale_to_dataset": float(scale), "original_bounding_radius": original_radius,
        },
    }
    return BuiltScene(actors, surface, (bounds_center - offset) * scale,
                      original_radius * scale, metadata)


# -----------------------------------------------------------------------------
# Camera and rendering
# -----------------------------------------------------------------------------

def fibonacci_sphere(n: int) -> np.ndarray:
    """Nearly uniform unit vectors with a deterministic azimuth offset."""
    if n <= 0:
        return np.empty((0, 3), dtype=np.float64)
    golden_angle = math.pi * (3.0 - math.sqrt(5.0))
    i = np.arange(n, dtype=np.float64)
    y = 1.0 - 2.0 * (i + 0.5) / n
    r = np.sqrt(np.maximum(0.0, 1.0 - y * y))
    theta = golden_angle * i + 0.37
    x = np.cos(theta) * r
    z = np.sin(theta) * r
    return np.column_stack([x, y, z])


def camera_c2w(position: np.ndarray, target: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    forward = target - position
    forward = forward / np.linalg.norm(forward)
    up_hint = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    if abs(float(np.dot(forward, up_hint))) > 0.96:
        up_hint = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    right = np.cross(forward, up_hint)
    right /= np.linalg.norm(right)
    up = np.cross(right, forward)
    up /= np.linalg.norm(up)
    backward = -forward

    c2w = np.eye(4, dtype=np.float64)
    c2w[:3, 0] = right
    c2w[:3, 1] = up
    c2w[:3, 2] = backward
    c2w[:3, 3] = position
    return c2w, up


def numpy_from_window(render_window: vtk.vtkRenderWindow, kind: str, width: int, height: int) -> np.ndarray:
    w2i = vtk.vtkWindowToImageFilter()
    w2i.SetInput(render_window)
    w2i.ReadFrontBufferOff()
    if kind == "rgb":
        w2i.SetInputBufferTypeToRGB()
    elif kind == "z":
        w2i.SetInputBufferTypeToZBuffer()
    else:
        raise ValueError(kind)
    w2i.Update()
    arr = vtk_to_numpy(w2i.GetOutput().GetPointData().GetScalars())
    if kind == "rgb":
        arr = arr.reshape((height, width, 3))
    else:
        arr = arr.reshape((height, width))
    # VTK/OpenGL origin is lower-left; PNG/NumPy image convention is upper-left.
    return np.flipud(arr).copy()


def zbuffer_to_metric(zbuf: np.ndarray, near: float, far: float, mask: np.ndarray) -> np.ndarray:
    z_ndc = 2.0 * zbuf.astype(np.float64) - 1.0
    denom = far + near - z_ndc * (far - near)
    depth = (2.0 * near * far) / np.maximum(denom, 1e-12)
    depth[~mask] = 0.0
    return depth.astype(np.float32)


def add_world_lights(renderer: vtk.vtkRenderer, center: np.ndarray, radius: float) -> None:
    renderer.RemoveAllLights()
    for pos, intensity in [
        (center + radius * np.array([3.2, -2.4, 4.0]), 0.82),
        (center + radius * np.array([-3.0, 2.7, 1.8]), 0.42),
    ]:
        light = vtk.vtkLight()
        light.SetLightTypeToSceneLight()
        light.SetPosition(*pos)
        light.SetFocalPoint(*center)
        light.SetColor(1.0, 1.0, 1.0)
        light.SetIntensity(float(intensity))
        renderer.AddLight(light)


def render_dataset(
    scene: BuiltScene,
    output_dir: Path,
    train_views: int = 96,
    test_views: int = 16,
    width: int = 800,
    height: int = 800,
    fov_x_deg: float = 50.0,
    camera_distance: float = 2.9,
    background: Tuple[int, int, int] = (255, 255, 255),
    max_init_points: int = 100_000,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for split in ["train", "test"]:
        (output_dir / split).mkdir(exist_ok=True)
        (output_dir / "masks" / split).mkdir(parents=True, exist_ok=True)
        (output_dir / "depth" / split).mkdir(parents=True, exist_ok=True)

    renderer = vtk.vtkRenderer()
    renderer.SetBackground(*(np.asarray(background, dtype=np.float64) / 255.0))
    for actor in scene.actors:
        renderer.AddActor(actor)
    add_world_lights(renderer, scene.center, scene.radius)

    render_window = vtk.vtkRenderWindow()
    render_window.SetOffScreenRendering(1)
    render_window.SetSize(width, height)
    render_window.SetMultiSamples(4)
    render_window.AddRenderer(renderer)

    camera = vtk.vtkCamera()
    camera.SetUseHorizontalViewAngle(True)
    camera.SetViewAngle(float(fov_x_deg))
    renderer.SetActiveCamera(camera)

    total = train_views + test_views
    dirs = fibonacci_sphere(total)
    # Exactly distributed test views when total/test is integral (112/16 -> every 7th).
    if test_views > 0:
        test_idx = set(np.linspace(0, total - 1, test_views, dtype=int).tolist())
    else:
        test_idx = set()

    frames = {"train": [], "test": []}
    counters = {"train": 0, "test": 0}
    dist = float(camera_distance * scene.radius)
    # Make clipping deterministic so metric z conversion is stable across views.
    near = max(0.01, dist - 1.35 * scene.radius)
    far = dist + 1.35 * scene.radius

    print(f"[render] {train_views} train + {test_views} test views, {width}x{height}, FOVx={fov_x_deg}°")
    for idx, d in enumerate(dirs):
        split = "test" if idx in test_idx else "train"
        if counters[split] >= (test_views if split == "test" else train_views):
            split = "train" if split == "test" else "test"
        local = counters[split]
        counters[split] += 1

        pos = scene.center + dist * d
        c2w, up = camera_c2w(pos, scene.center)
        camera.SetPosition(*pos)
        camera.SetFocalPoint(*scene.center)
        camera.SetViewUp(*up)
        camera.SetClippingRange(near, far)
        render_window.Render()

        rgb = numpy_from_window(render_window, "rgb", width, height).astype(np.uint8)
        zbuf = numpy_from_window(render_window, "z", width, height).astype(np.float32)
        mask = zbuf < 0.999999
        depth = zbuffer_to_metric(zbuf, near, far, mask)

        stem = f"r_{local:03d}"
        Image.fromarray(rgb, mode="RGB").save(output_dir / split / f"{stem}.png")
        Image.fromarray((mask.astype(np.uint8) * 255), mode="L").save(
            output_dir / "masks" / split / f"{stem}.png"
        )
        np.save(output_dir / "depth" / split / f"{stem}.npy", depth)

        frames[split].append({
            "file_path": f"./{split}/{stem}",
            "transform_matrix": c2w.tolist(),
        })
        if (idx + 1) % max(1, total // 8) == 0 or idx + 1 == total:
            print(f"  {idx + 1:>4}/{total} views")

    if counters["train"] != train_views or counters["test"] != test_views:
        raise RuntimeError(f"Split mismatch: got {counters}, expected train={train_views}, test={test_views}")

    fov_x = math.radians(fov_x_deg)
    fx = 0.5 * width / math.tan(0.5 * fov_x)
    fy = fx
    common = {
        "camera_angle_x": fov_x,
        "fl_x": fx,
        "fl_y": fy,
        "cx": width / 2.0,
        "cy": height / 2.0,
        "w": width,
        "h": height,
        "white_background": background == (255, 255, 255),
    }
    for split in ["train", "test"]:
        payload = {**common, "frames": frames[split]}
        (output_dir / f"transforms_{split}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    ply_count = write_initialization_ply(scene.surface_polydata, output_dir / "points3d.ply", max_init_points)
    meta = {
        **scene.metadata,
        "dataset": {
            "train_views": train_views,
            "test_views": test_views,
            "width": width,
            "height": height,
            "fov_x_deg": fov_x_deg,
            "camera_distance_in_scene_radii": camera_distance,
            "near": near,
            "far": far,
            "background_rgb": list(background),
            "pose_convention": "Blender/OpenGL camera-to-world (+X right, +Y up, -Z forward)",
            "depth_definition": "positive camera-space z distance; background=0",
            "initialization_points": ply_count,
        },
    }
    (output_dir / "scene_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[done] {output_dir}")


# -----------------------------------------------------------------------------
# PLY initialization
# -----------------------------------------------------------------------------

def write_initialization_ply(poly: vtk.vtkPolyData, path: Path, max_points: int = 100_000) -> int:
    if poly.GetNumberOfPoints() == 0:
        raise ValueError("Cannot write points3d.ply: surface has zero points")

    # Generate point normals on the actual rendered geometry.
    normals_filter = vtk.vtkPolyDataNormals()
    normals_filter.SetInputData(poly)
    normals_filter.ComputePointNormalsOn()
    normals_filter.ComputeCellNormalsOff()
    normals_filter.SplittingOff()
    normals_filter.ConsistencyOn()
    normals_filter.AutoOrientNormalsOn()
    normals_filter.Update()
    p = normals_filter.GetOutput()

    xyz = vtk_to_numpy(p.GetPoints().GetData()).astype(np.float32)
    normals_vtk = p.GetPointData().GetNormals()
    if normals_vtk is not None:
        normals = vtk_to_numpy(normals_vtk).astype(np.float32)
    else:
        normals = np.zeros_like(xyz, dtype=np.float32)

    rgb_arr = p.GetPointData().GetArray("RGB")
    if rgb_arr is not None:
        rgb = vtk_to_numpy(rgb_arr).astype(np.uint8)
        if rgb.ndim == 1:
            rgb = np.repeat(rgb[:, None], 3, axis=1)
        rgb = rgb[:, :3]
    else:
        rgb = np.full((len(xyz), 3), 180, dtype=np.uint8)

    n = len(xyz)
    if n > max_points:
        rng = np.random.default_rng(20260903)
        sel = np.sort(rng.choice(n, size=max_points, replace=False))
        xyz, normals, rgb = xyz[sel], normals[sel], rgb[sel]
        n = max_points

    dtype = np.dtype([
        ("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
        ("nx", "<f4"), ("ny", "<f4"), ("nz", "<f4"),
        ("red", "u1"), ("green", "u1"), ("blue", "u1"),
    ])
    data = np.empty(n, dtype=dtype)
    data["x"], data["y"], data["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    data["nx"], data["ny"], data["nz"] = normals[:, 0], normals[:, 1], normals[:, 2]
    data["red"], data["green"], data["blue"] = rgb[:, 0], rgb[:, 1], rgb[:, 2]

    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {n}\n"
        "property float x\nproperty float y\nproperty float z\n"
        "property float nx\nproperty float ny\nproperty float nz\n"
        "property uchar red\nproperty uchar green\nproperty uchar blue\n"
        "end_header\n"
    ).encode("ascii")
    with path.open("wb") as f:
        f.write(header)
        data.tofile(f)
    return int(n)


# -----------------------------------------------------------------------------
# CLI / selected-six batch
# -----------------------------------------------------------------------------

def find_unique(root: Path, filename: str) -> Path:
    matches = [p for p in root.rglob(filename) if p.is_file()]
    if not matches:
        raise FileNotFoundError(f"Could not find '{filename}' below {root}")
    if len(matches) > 1:
        print(f"[warn] multiple '{filename}' found; using {matches[0]}")
    return matches[0]


def common_render_kwargs(args) -> Dict:
    return dict(
        train_views=args.train,
        test_views=args.test,
        width=args.width,
        height=args.height,
        fov_x_deg=args.fov,
        camera_distance=args.camera_distance,
        max_init_points=args.max_init_points,
    )


def run_ballstick(args) -> None:
    scene = build_ballstick_scene(
        Path(args.input), normalize=not args.no_normalize,
        bond_factor=args.bond_factor,
        bond_cutoff=args.bond_cutoff,
        atom_radius_scale=args.atom_radius_scale,
        atom_radius_table=parse_atom_radius_table(args.atom_radius_table),
        bond_radius_scale=args.bond_radius_scale,
    )
    render_dataset(scene, Path(args.output), **common_render_kwargs(args))


def run_phase(args) -> None:
    scene = build_phase_scene(
        Path(args.input), scalar_name=args.scalar,
        cutaway=args.cutaway, normalize=not args.no_normalize,
    )
    render_dataset(scene, Path(args.output), **common_render_kwargs(args))


def run_glb(args) -> None:
    scene = build_glb_scene(Path(args.input), normalize=not args.no_normalize)
    render_dataset(scene, Path(args.output), **common_render_kwargs(args))


def run_batch(args) -> None:
    root = Path(args.data_root)
    out_root = Path(args.output_root)
    specs = [
        ("ballstick_FPx", "ballstick", "FPx.xyz"),
        ("ballstick_Mg32Zn49", "ballstick", "Mg32Zn49.cif"),
        ("ballstick_Al_984", "ballstick", "Al_984.cif"),
        ("phase_1", "phase", "相场1.vtk"),
        ("phase_2", "phase", "相场2.vtk"),
        ("phase_5", "phase", "相场5.vtk"),
    ]
    for name, kind, filename in specs:
        src = find_unique(root, filename)
        dst = out_root / name
        print("\n" + "=" * 80)
        print(f"[{kind}] {filename} -> {dst}")
        if kind == "ballstick":
            # FPx coordinates are much more compact than standard covalent-radius
            # heuristics assume; 2.0 keeps its first neighbor shell instead of
            # producing an over-dense metal-bond mesh. Other selected CIFs use
            # the covalent-radius rule unless the user supplies --bond-cutoff.
            model_cutoff = args.bond_cutoff
            if filename == "FPx.xyz" and model_cutoff is None:
                model_cutoff = 2.0
            scene = build_ballstick_scene(
                src, normalize=not args.no_normalize,
                bond_factor=args.bond_factor,
                bond_cutoff=model_cutoff,
                atom_radius_scale=args.atom_radius_scale,
                atom_radius_table=parse_atom_radius_table(args.atom_radius_table),
                bond_radius_scale=args.bond_radius_scale,
            )
        else:
            scene = build_phase_scene(
                src, scalar_name=args.scalar,
                cutaway=args.cutaway, normalize=not args.no_normalize,
            )
        render_dataset(scene, dst, **common_render_kwargs(args))


def add_render_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--train", type=int, default=96, help="number of training views")
    p.add_argument("--test", type=int, default=16, help="number of test views")
    p.add_argument("--width", type=int, default=800)
    p.add_argument("--height", type=int, default=800)
    p.add_argument("--fov", type=float, default=44.0, help="horizontal FOV in degrees")
    p.add_argument("--camera-distance", type=float, default=2.45, help="camera radius / scene bounding radius")
    p.add_argument("--max-init-points", type=int, default=100000)
    p.add_argument("--no-normalize", action="store_true", help="keep original physical coordinates instead of unit-radius normalization")


def add_ball_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--bond-factor", type=float, default=1.20, help="bond cutoff factor times sum of covalent radii")
    p.add_argument("--bond-cutoff", type=float, default=None, help="optional absolute bond cutoff in input coordinate units; overrides covalent-radius rule")
    p.add_argument("--atom-radius-scale", type=float, default=0.36, help="display sphere radius / covalent radius (used when element is not in --atom-radius-table)")
    p.add_argument("--atom-radius-table", type=str, default="",
                   help="per-element radius scale overrides, e.g. 'Mg=0.6,Al=0.5' (multiplies covalent radius)")
    p.add_argument("--bond-radius-scale", type=float, default=0.14,
                   help="bond tube radius = max(0.10, scale * median covalent radius) in input units")


def add_phase_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--scalar", default="eta", help="categorical point scalar name")
    p.add_argument("--cutaway", choices=["corner", "none"], default="corner")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render scientific 3D models into a known-pose multi-view dataset for 3DGS."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    b = sub.add_parser("ballstick", help="convert one XYZ/CIF ball-stick model")
    b.add_argument("--input", required=True)
    b.add_argument("--output", required=True)
    add_render_args(b)
    add_ball_args(b)
    b.set_defaults(func=run_ballstick)

    ph = sub.add_parser("phase", help="convert one categorical VTK structured-grid phase model")
    ph.add_argument("--input", required=True)
    ph.add_argument("--output", required=True)
    add_render_args(ph)
    add_phase_args(ph)
    ph.set_defaults(func=run_phase)

    glb = sub.add_parser("glb", help="convert one static textured GLB mesh")
    glb.add_argument("--input", required=True)
    glb.add_argument("--output", required=True)
    add_render_args(glb)
    glb.set_defaults(func=run_glb)

    ba = sub.add_parser("batch", help="convert the selected 3 ball-stick + 3 phase models")
    ba.add_argument("--data-root", required=True, help="root directory containing the unzipped 作图数据 files")
    ba.add_argument("--output-root", required=True)
    add_render_args(ba)
    add_ball_args(ba)
    add_phase_args(ba)
    ba.set_defaults(func=run_batch)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if args.train < 1 or args.test < 0:
        raise ValueError("Need train>=1 and test>=0")
    if args.width < 16 or args.height < 16:
        raise ValueError("Image size is too small")
    args.func(args)


if __name__ == "__main__":
    main()
