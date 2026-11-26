# GLB 多视角采集

`model_to_3dgs.py` 新增 `glb` 子命令，使用现有 VTK 渲染与数据导出流程。
无需安装 Blender；依赖仍为 `requirements_data.txt` 中的 NumPy、Pillow、VTK。

在项目根目录运行（将输入文件路径改为实际下载位置）：

```powershell
.\.venv\Scripts\python.exe model_to_3dgs.py glb `
  --input "Data\科普\granite.glb" `
  --output "datasets_3dgs\glb_granite" `
  --train 96 --test 16 --width 800 --height 800
```

快速检查可以改用 `--train 8 --test 2 --width 256 --height 256`。
建议正式采集使用新的输出目录，避免之前不同视角数量的文件残留。

## 输出兼容性

```text
glb_granite/
  train/r_000.png ...
  test/r_000.png ...
  masks/train/r_000.png ...
  masks/test/r_000.png ...
  depth/train/r_000.npy ...
  depth/test/r_000.npy ...
  transforms_train.json
  transforms_test.json
  points3d.ply
  scene_meta.json
```

- 图片为 RGB PNG，白色背景；掩码为 0/255 单通道 PNG。
- 深度为 float32 NumPy 数组：正的相机空间深度，背景为 0；归一化开启时单位为归一化后的场景单位。
- 相机 JSON 字段保持原样：`camera_angle_x`、`fl_x`、`fl_y`、`cx`、`cy`、`w`、`h`、`white_background`、`frames`。
- 每帧仍为 `file_path` 和 `transform_matrix`，位姿为 Blender/OpenGL camera-to-world（+X 向右，+Y 向上，-Z 朝前）。
- `points3d.ply` 仍为小端二进制 XYZ、法线、RGB。几何来自源模型，颜色使用材质基色；点云不烘焙纹理，渲染图片保留纹理细节。
- `scene_meta.json` 保留 `normalization`、`dataset`，模型类型为 `kind: glb`，另记导入部件数量与材质扩展回退信息。

相机分布、训练/测试划分、灯光及 `--fov`、`--camera-distance`、`--max-init-points` 等选项与原有子命令一致。
默认将所有部件的世界坐标统一居中并归一化到单位包围球；`--no-normalize` 保留原始坐标和尺度，相机围绕模型实际中心采集。
GLB 自带的相机和灯光不用于采集。原有 `batch` 仍处理之前选定的六个科学模型；GLB 使用独立子命令。

## 支持范围

适用于 glTF 2.0 静态、不透明、带纹理的网格，支持多部件及节点层级变换。
动画保持默认静态姿态，不随采集视角播放。
蒙皮、形变目标、透明/镂空材质、多 UV 集、镜像纹理环绕以及不支持的必需扩展会报错，需先烘焙或转换为支持的静态资产。
可选扩展若不被支持，会提示采用标准 glTF 材质回退；复杂材质效果不保证与 Blender 相同。
VTK 对不同纹理使用不同 UV 变换的材质也有限制，建议将此类纹理变换烘焙后导出。

这是已知位姿的合成采集流程，初始化点云来自源网格。若做严格的“仅凭图片重建”实验，应另由 COLMAP 求位姿和点云。

## 验证

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试动态生成含内嵌纹理、多部件和父子节点变换的 GLB，实际渲染并校验图片、掩码、深度、相机约定、点云及旧 XYZ 输出兼容性。
