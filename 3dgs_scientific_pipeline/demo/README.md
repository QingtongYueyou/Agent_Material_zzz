# Gaussian Lab：科学模型 3DGS 重建 Demo

React + TypeScript 界面，FastAPI API，PlayCanvas 3DGS 查看器，独立 FastGS 训练进程。前端和 API 可以由同一个服务提供，无需外部账户或托管服务。

## 当前功能

- 查看本项目已有的六个科学模型，旋转、缩放、右键平移、自动旋转、重置、全屏、切换背景和下载 PLY。
- 上传数据集 ZIP / 整个文件夹，也可选择图片后添加相机参数与初始点云。
- 快速预览（3000 次）、标准（7000 次）、精细（30000 次）训练档位。
- 单进程 API 内串行 GPU 队列、任务取消、最近任务、日志、服务重启后的中断状态。
- WebSocket 真实训练进度，断开后重连；固定相机的 JPEG 预览每 250 次迭代更新。
- 训练完成后自动加载该任务产生的 3DGS PLY；已有结果有单独标记。

**范围：第一版支持已知相机参数的 NeRF Synthetic 数据。普通照片的 COLMAP 相机估计尚未接入；不能只上传几张普通照片就直接训练。**

## 安装与启动（Windows）

在项目根目录，用可用的 Python 3.10–3.12 创建一个独立的界面服务环境。界面服务不需要安装 PyTorch：

```powershell
python -m venv demo/.venv
./demo/.venv/Scripts/python.exe -m pip install -r demo/requirements.txt
Set-Location demo
npm.cmd ci --cache .npm-cache
npm.cmd run build
Set-Location ..
./demo/start.ps1
```

打开 **http://127.0.0.1:8000**。已安装本 Demo 依赖并构建后，再次使用只需双击 `demo/start-demo.cmd`，或运行 `./demo/start.ps1`。按 Ctrl+C 停止。

### 指定真实训练环境

```powershell
./demo/start.ps1 -TrainingPython 'D:/your-fastgs-env/python.exe'
```

或者：

```powershell
$env:FASTGS_PYTHON = 'D:/your-fastgs-env/python.exe'
./demo/.venv/Scripts/python.exe demo/run.py --port 8000
```

训练环境必须具备本项目 FastGS 所需的 PyTorch/CUDA、torchvision、numpy、Pillow、plyfile、tqdm、websockets，以及从本项目源码编译的三个扩展：

- `FastGS/submodules/simple-knn`
- `FastGS/submodules/fused-ssim`
- `FastGS/submodules/diff-gaussian-rasterization_fastgs`

参考项目原有 `requirements.txt`、`scripts/requirements_extra.txt` 和 `scripts/requirements_extensions.txt`。不要用 PyPI 上名称类似的扩展替代项目源码。默认使用运行 API 的 Python；设置 `FASTGS_PYTHON` 后需要重启服务。

本机已有 `~/miniconda3/envs/fastgs/python.exe` 训练环境，Windows 启动脚本会自动发现并使用它；也可用 `-TrainingPython` 覆盖。Demo 使用单独的 `demo/.venv` 提供界面服务，未替换原项目环境，也未安装或修改 CUDA/PyTorch。其他机器训练环境未就绪时，仍可选择本地文件并查看已有模型，训练按钮会禁用并说明原因。

## Linux GPU 服务器

在有现成 FastGS 环境的服务器上：

```bash
python3 -m venv demo/.venv
demo/.venv/bin/python -m pip install -r demo/requirements.txt
cd demo
npm ci
npm run build
cd ..
FASTGS_PYTHON=/absolute/path/to/fastgs/bin/python demo/.venv/bin/python demo/run.py
```

保持默认仅监听服务器回环地址，使用 SSH 转发：

```bash
ssh -L 8000:127.0.0.1:8000 your-user@your-server
```

然后访问本机 http://127.0.0.1:8000。需要局域网演示时可以显式传入 `--host 0.0.0.0`；当前版本无登录系统，仅用于可信环境。**不要开启多个 Uvicorn worker**，每个进程有自己的队列，会导致 GPU 并发。

## 上传数据格式

```text
my_dataset/
  transforms_train.json
  transforms_test.json       # 可选；没有时自动创建空测试集
  points3d.ply                # 可选；注意大小写，初始点云，不是最终 3DGS
  train/
    r_000.png
    r_001.png
    ...
  test/                      # 当测试参数引用测试图片时必须提供
    r_000.png
```

上传 ZIP 可以包含一层或多层外目录，但其中必须只有一个训练数据集。上传文件夹会保留目录层级。相机参数中的 `file_path` 必须与文件相对路径匹配。

如果单独选择扁平的图片，请相应使用 `"file_path": "./r_000"`；若参数中是 `"./train/r_000"`，请上传整个文件夹或 ZIP。

```json
{
  "camera_angle_x": 0.767944870877505,
  "frames": [
    {
      "file_path": "./train/r_000",
      "transform_matrix": [[1,0,0,1],[0,1,0,0],[0,0,1,2],[0,0,0,1]]
    }
  ]
}
```

以上仅展示单帧格式；实际至少 3 张图片，且相机位置不能完全相同。位姿为 Blender/OpenGL camera-to-world。支持 PNG、JPG、JPEG、WebP；上传后在任务副本内转为 FastGS 所需的 PNG 引用，原始数据不变。最大上传/解压 2 GiB、6000 个文件，单图最多 4000 万像素。校验路径、矩阵、图片和相机文件对应关系；遇到缺图会停止并提示。

**科学模型示例的条件**：本项目生成器输出已知相机参数，并可输出由原始几何生成的 `points3d.ply`。示例训练使用这份初始点云，属于已知相机与几何初始化下的多视角重建，不应解释为完全未知结构的照片重建。没有初始点云时，沿用 FastGS 的随机初始化。

## 数据、队列和日志

```text
demo/runtime/<任务 ID>/
  job.json
  input/                    # 上传内容或示例副本
  train.log
  output/
    demo_progress.json
    demo_preview.jpg
    point_cloud/iteration_<次数>/point_cloud.ply
```

可通过 `DEMO_RUNTIME_DIR` 指定其他绝对目录。任务会保留到手动清理；服务关闭后再清理不需要的任务文件夹。服务重启会保留历史，尚未完成的任务标记为中断，不会自动重新占用 GPU。每次重建创建新任务，取消后可再次点击开始。

## 开发与验证

```powershell
# API（项目根目录）
./demo/.venv/Scripts/python.exe -m uvicorn demo.backend.app:app --host 127.0.0.1 --port 8000
# 前端热更新（另一个终端，demo 目录）
npm.cmd run dev
# 类型检查与生产构建（demo 目录）
npm.cmd run build
# API、上传校验与队列测试（项目根目录）
./demo/.venv/Scripts/python.exe -m unittest discover -s demo/tests -v
```

Vite 会将 `/api` 和 WebSocket 代理到 8000 端口。生产界面由 FastAPI 直接提供。主要 API：`/api/health`、`/api/samples`、`/api/jobs/upload`、`/api/jobs/sample`、`/api/jobs/{id}`、`/api/jobs/{id}/ws`、`/api/jobs/{id}/cancel`。

对现有训练脚本只增加 `--demo_progress` 和 `--demo_interval` 两个可选参数；不传参时原训练流程不启用预览输出。预览会增加少量渲染和磁盘开销。快速档位用于预览；不保证与 30000 次训练达到相同质量，实际速度需在目标 GPU 上测量。
