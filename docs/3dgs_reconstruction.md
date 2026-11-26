# 已知相机参数的 3DGS 重建

主应用已接入 `3dgs_scientific_pipeline/FastGS`。前端可上传完整数据集，后端负责校验、单 GPU 排队、启动 FastGS、推送训练进度，并提供预览图和最终 PLY。

## 运行配置

API 仍使用项目的 `agno-assist` 环境；GPU 训练使用独立的 FastGS Python。启动 API 前设置：

```powershell
$env:FASTGS_PYTHON = "D:\path\to\fastgs-env\python.exe"
$env:RECONSTRUCTION_PIPELINE_DIR = "D:\path\to\3dgs_scientific_pipeline"  # 当前项目内同名目录可省略
conda run -n agno-assist python -m uvicorn api.main:app --host 127.0.0.1 --port 8080 --workers 1
```

FastGS Python 必须包含 CUDA 版 PyTorch、项目源码编译的三个 CUDA 扩展以及 pipeline README 中列出的训练依赖。服务启动后访问 `/api/reconstruction/health` 检查训练环境。

Windows 下若环境位于 `%USERPROFILE%\fastgs-env` 或 `D:\wyfzzz\Anaconda\envs\fastgs-env`，应用会自动发现；本机已使用后者。有效的 `FASTGS_PYTHON` 仍具有最高优先级；迁移后已不存在的路径会被跳过。主启动脚本还会检查用户级环境变量，兼容尚未重启的终端。

迁移环境后可以先运行 `./start-dev.ps1 -CheckOnly`，检查两个 Python 的路径和版本，不启动服务、不安装或构建依赖。正常启动使用 `./quick-start.cmd`，需要构建前端资源时使用 `./start-dev.cmd`。显式传入的 `-PythonExecutable` 和 `-FastGsPython` 若不存在则直接报错。

若 `pip.exe` 或 `uvicorn.exe` 仍指向已删除的旧环境，使用 `conda run -n agno-assist python tools/repair_migrated_launchers.py` 预览，再加 `--apply` 修复。原启动器备份保存在同目录的 `*.exe.pre-migration.bak`，不会重装依赖。

不要启动多个 Uvicorn worker；重建任务由进程内队列串行使用 GPU。

## 上传格式

上传 ZIP 或完整文件夹：

```text
my_dataset/
  transforms_train.json   # 必需
  transforms_test.json    # 可选
  points3d.ply             # 可选初始点云
  train/
    r_000.png
    r_001.png
```

`file_path` 必须是数据集内部的相对路径，位姿采用 Blender/OpenGL camera-to-world 4×4 矩阵。至少需要 3 张图片和 2 个不同的相机位置。

任务文件默认保存在 `runtime/reconstruction/<job-id>/`，可通过 `RECONSTRUCTION_RUNTIME_DIR` 修改。

## 性能指标

训练完成后，「重建舞台」会加载最终 PLY，并在舞台上提供与「智能分析」工作区一致的性能显示：

- 右上角 **性能徽标**：显示“交互延时”，取最近 30 次有效交互的中位数。
- 「智能分析」工作区的性能面板会显示最近一次 `input->next paint after GPU` 以及滚动 P50/P95；「重建舞台」完成模型加载后会直接采集并显示紧凑指标。

指标沿用现有的 `/api/metrics/render` 与 `/api/metrics/interaction` 接口，写入 `metrics/raw/` 下的同名 CSV；重建产生的行以 `model_format=ply`、`model_name=<任务名>` 与分析侧区分。

### 交互延迟的测量口径

以首次有效移动或滚轮事件的 `event.timeStamp` 为起点，包含事件等待主线程处理的时间，基线位姿在相机改动之前取。Spark 相机变化会在 Web Worker 中异步完成 Gaussian 排序；采集器先等待排序与 LOD 状态稳定，并渲染使用新 ordering texture 的画面。随后在 `renderer.render()` 后插入 WebGL2 fence 并 flush，使用异步任务以零超时的 `clientWaitSync` 检查 GPU 完成。

GPU 完成后，采集器通过一次 `requestAnimationFrame` 等待下一次浏览器绘制机会，并在该回调安排的零延时任务中结算。结果为“输入到观察到 GPU 后续页面绘制”的浏览器端估算，包含排序、光栅化、事件排队及测量任务的调度误差；仍无法确认显示器扫描和像素响应，因此不是严格的 input-to-photon。同步对象创建失败、上下文丢失、等待失败或等待超过 10 秒时丢弃样本并释放资源。

同一时间仅保留一个待结算样本，新输入不会覆盖已有样本。加载完成前、无效时间戳及未改变相机的输入不计入；隐藏页面、关闭采集或销毁查看器时取消待结算样本。模型重新加载时清空统计窗口。

- **拖拽旋转/平移** 在首个发生位移的 `pointermove` 上打点。按下到开始拖动之间的停顿属于人的反应时间，不计入延迟——否则读数会被放大到几百毫秒。
- **滚轮缩放** 在 `wheel` 事件处理、相机移动之前打点。基线若取在移动之后，下一帧就检测不到位姿变化，缩放延迟将永远无法被记录。
- 滚轮事件会连发，缩放打点按 250 ms 限流，持续滚动时约每 250 ms 记录一条。
- 页面统计保留最近 30 次有效交互，使用线性插值计算 P50 与 P95；模型切换或重新加载时清空窗口。

相应地，交互指标的 `event_type` 列中，拖拽记为 `pointermove`（此前是 `pointerdown`），缩放记为 `wheel`。
新数据单独写入 `metrics/raw/interaction_display_metrics.csv`，口径标识为 `event_to_next_paint_after_gpu_v1`，数值字段为 `input_to_next_paint_after_gpu_ms`。旧日志保留不变。新日志附带历史数值字段用于兼容，但不应与旧日志混合统计。
