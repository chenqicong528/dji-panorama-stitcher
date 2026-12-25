# AeroPano · DJI 720 全景拼接与球幕查看器（DJI 720 Panorama Stitcher & Viewer）

> **读取 XMP 云台姿态，经 SIFT 光束法平差、多频段 / 接缝融合与天顶补全，输出标准 2:1 等距柱状全景 —— 像 PTGUI 一样合并，像 DJI Fly 一样拖动环视。**

**关键词（Keywords）**：大疆全景拼接 · DJI Sphere Panorama Stitcher · DJI 720 Panorama · 大疆 720° 原始帧合并 · GPano Photo Sphere · 等距柱状投影 Equirectangular Stitching · PTGUI 开源替代 · WebGL 720° Panorama Viewer · 全景图拖动查看器 · CUDA GPU 加速拼接

![Release](https://img.shields.io/github/v/release/chenqicong528/dji-panorama-stitcher?color=7c5cff)
![Build](https://github.com/chenqicong528/dji-panorama-stitcher/actions/workflows/build-release.yml/badge.svg)
![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.10%2B-3776ab.svg)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)
![GitHub Pages](https://img.shields.io/badge/GitHub%20Pages-在线体验-38bdf8)

> **🌐 [点这里在线体验 Demo（无需安装）](https://chenqicong528.github.io/dji-panorama-stitcher/)**：浏览器直接拖动环视 360° 球幕，「重影 / 色差修复」**球内左右分屏**对比、小行星投影、陀螺仪、GPano 局部全景视角约束，还可拖入自己的 2:1 全景图本地预览（纯前端 WebGL，不上传任何图片）。

完全**本地运行、离线可用**，无需上传照片到云端。无需购买或打开 PTGUI，把大疆无人机拍摄的 720° 球面全景**原始多帧 JPG** 拖进来，一键拼成标准 **2:1 等距柱状全景 + GPano（Photo Sphere）元数据**，并在内置的 **WebGL 720° 球幕查看器**里像 DJI Fly 一样拖动环视、小行星浏览与保存画面。

---

## 界面与效果预览

> 说明：本 README 与文档中的**所有截图和对比图均使用 CC0 免版权全景素材（Poly Haven CC0）或纯程序合成测试素材制作**，不包含任何私人照片。

| 720° 球幕拖动环视（DJI Fly 风格） | 小行星（Stereographic）视角 |
| --- | --- |
| ![720 球幕查看器](docs/screenshots/viewer.png) | ![小行星视角](docs/screenshots/planet.png) |

| 拼接页（自动识别云台 XMP 与帧缩略图、GPU 状态徽标） | 作品库（GPano、去重影接缝、局部全景标签） |
| --- | --- |
| ![拼接全景](docs/screenshots/stitch.png) | ![作品库](docs/screenshots/library.png) |

| 局部全景视角约束与信息面板 | 曝光色块消除对比（CC0 合成 25 帧） |
| --- | --- |
| ![局部全景视角约束](docs/screenshots/viewer_partial_constrained.png) | ![色差修复对比](docs/effect_color_cc0.jpg) |

**去重影效果对比**（上：旧式多帧平滑平均窗格抹成拖影；中：默认接缝单帧归属窗格恢复锐利；下：精确同像素映射地面真值 —— 纯合成近楼 + CC0 天空）：

![去重影效果对比](docs/effect_deghost_cc0.jpg)

---

## 一键下载（Windows / macOS / Linux 原生便携包 + 源码包）

前往 **[GitHub Releases](https://github.com/chenqicong528/dji-panorama-stitcher/releases/latest)** 下载对应你系统的压缩包（下表链接指向最新正式版 `v1.0.0` 资产）：

| 你的系统 | 直接下载 | 解压后怎么启动 |
| --- | --- | --- |
| **Windows 10/11 (64 位)** | [AeroPano-1.0.0-windows-x64.zip](https://github.com/chenqicong528/dji-panorama-stitcher/releases/latest/download/AeroPano-1.0.0-windows-x64.zip) | 双击 `AeroPano.exe` 或 `启动AeroPano.bat`（无需安装 Python，实测可直接启动并完成拼接） |
| **macOS Apple Silicon (M 系列)** | [AeroPano-1.0.0-macos-arm64.tar.gz](https://github.com/chenqicong528/dji-panorama-stitcher/releases/latest/download/AeroPano-1.0.0-macos-arm64.tar.gz) | 终端 `./start.sh` 或右键 `start.command` 打开（首次 Gatekeeper 提示见教程） |
| **macOS Intel 芯片** | [AeroPano-1.0.0-macos-x86_64.tar.gz](https://github.com/chenqicong528/dji-panorama-stitcher/releases/latest/download/AeroPano-1.0.0-macos-x86_64.tar.gz) | 同上 |
| **Linux x86_64** | [AeroPano-1.0.0-linux-x64.tar.gz](https://github.com/chenqicong528/dji-panorama-stitcher/releases/latest/download/AeroPano-1.0.0-linux-x64.tar.gz) | `chmod +x AeroPano start.sh && ./start.sh` |
| **跨平台源码包（所有系统）** | [AeroPano-1.0.0-source.zip](https://github.com/chenqicong528/dji-panorama-stitcher/releases/latest/download/AeroPano-1.0.0-source.zip) / [tar.gz](https://github.com/chenqicong528/dji-panorama-stitcher/releases/latest/download/AeroPano-1.0.0-source.tar.gz) | 见下方「快速开始（源码运行）」 |
| **SHA-256 校验清单** | [SHA256SUMS.txt](https://github.com/chenqicong528/dji-panorama-stitcher/releases/latest/download/SHA256SUMS.txt) | `Get-FileHash`（Win）或 `shasum -a 256`（mac/Linux） |

- **macOS / Linux 原生包**由 GitHub Actions 在真实 `macos-15`（arm64）、`macos-15-intel`（x86_64）、`ubuntu-latest`、`windows-latest` 跑器上自动打包并上传到 Release（见「跨平台打包与自动发布」）。Windows、Linux、macOS Intel 三个包独立流水线约 4 分钟内到齐；Apple Silicon（`macos-15` arm64）拆成独立异步任务，抢到 GitHub arm64 runner 后自动补传并合并 `SHA256SUMS.txt`（当前 `v1.0.0` 四平台原生包均已全部发布到位）。
- **M 系列 Mac 在 arm64 包尚未补齐时的立即可用方案**：① 直接用下方源码包运行 `bash setup.sh`（原生 arm64 Python 运行，1 分钟装好，功能与 GPU 之外的便携包一致）；② 下载上面的 `macos-x86_64` Intel 包，在开启 Rosetta 2 的 macOS 上可直接运行（`softwareupdate --install-rosetta --agree-to-license`），首次打开如遇拦截执行 `xattr -cr 解压目录`。
- 预编译便携包默认使用 **CPU 计算**（功能完整）。要开启 **NVIDIA CUDA GPU 加速**请用源码方式安装对应 CuPy 包（见 GPU 加速一节）。

> **完整跨平台安装、Docker、本机打包、GitHub Actions 自动发布与故障排查教程**：见 **[docs/INSTALL_AND_PACKAGING.md](docs/INSTALL_AND_PACKAGING.md)**（逐命令可复制）。

---

## 核心功能

### 1. 像 PTGUI 一样自动合并大疆 720 原始帧
- **自动读取 XMP 云台姿态与 EXIF 内参**：解析 `drone-dji:GimbalYawDegree / GimbalPitchDegree / GimbalRollDegree`（按 `yaw → roll → pitch` 顺序应用）、35mm 等效焦距与 EXIF 焦距（自动换算像素焦距）、快门 / ISO / 光圈（计算相对曝光先验），并清洗机型字符串尾随 NUL。支持常见 `FC3682` 等机型预设。
- **SIFT + 旋转光束法平差（k1+k2 二阶镜头畸变 + 抗差 IRLS）**：SIFT（CLAHE 增强灰度图）+ FLANN 匹配 + 先验射线夹角过滤 + `findHomography` RANSAC；在重叠帧间做稀疏最小二乘（`trf` + `jac_sparsity`），同时精修每帧旋转、共享焦距缩放与 `k1/k2`，3 轮 Cauchy 型 IRLS 权重与 8px 外点剔除，支持任务中途取消。实测重叠 RMS 从 37–74 px 收敛到 **1.4–2.0 px**。
- **线性光色彩均衡（防深浅色块核心）**：大疆自动曝光在不同朝向相差实测 **1.74–2.00 档（EV）**。引擎在真实线性光下做带 EXIF 先验的稳健对数增益拟合，再迭代求解平滑空间增益场，消除帧间曝光差与残余亮度渐变。
- **融合与天顶补全（多模式可选）**：
  - `seam` **智能接缝融合（默认）**：单帧接缝归属 + **双频段**（细节窄羽化单帧去重影、底色宽过渡消色差）+ 局部对比度去雾归属，兼顾「去重影」和「无色差」；
  - `multiband` **接缝多频段金字塔融合**：单帧接缝归属 + 6 层拉普拉斯金字塔融合，过渡层次丰富；
  - `smooth` 多帧平滑角度权重融合（纯多帧平均，近景易重影，供对比保留）、`linear` 快速标量增益融合（最快）。
  - **天顶与空洞补全**：细网格最近有效像素精确边界 + 粗到细 Jacobi 调和扩散，**只写洞内像素、不覆盖周围真实天空**，无圆顶印子或暗环。
- **2:1 标准输出 + 完整元数据**：输出 2:1 等距柱状 JPEG，写入标准 **GPano（Photo Sphere）XMP**（含 `FullPanoWidthPixels`、`CroppedArea*`、`InitialViewHeadingDegrees`、`PoseHeadingDegrees`）并复制首帧 GPS / 机型 / 拍摄时间 EXIF，可被 Google Photos、VR 播放器识别为 360° 全景。
- **360° 球面 / 局部全景自动判别**：按探针赤道带经度覆盖比例判断。非 360° 素材（如 180°、广角）自动裁切成局部全景并写 GPano 裁切参数。

### 2. 像 DJI Fly 一样拖动环视的球幕查看器（原生 WebGL，零 CDN 离线可用）
- 拖动 / 触摸环视 + 惯性滑动、滚轮 / 双指缩放（25°–105°）、双击回正、全屏、键盘方向键 / `+ -` 环视缩放。
- **顶部罗盘刻度条**（方位角 + 中文方位标签）、自动旋转（拖动暂停、松手 2 秒恢复）、**小行星视角**平滑形变过渡。
- **陀螺仪环视**：开启瞬间对齐当前朝向不跳变、横竖屏方向修正、EMA 平滑与矩阵正交化（手机端 iOS 权限请求）。
- **局部全景视角限位**：按 GPano 裁切比例计算可环视范围与最大 FOV，不会拖进黑边区。
- **作品间快速切换**：`‹ / ›` 按钮或 `PageUp / PageDown`，保持当前视角方向切换。
- **空闲自动隐藏 HUD**（3.5 秒无操作自动淡出，鼠标一动唤醒）、**XHR 带进度纹理加载**（百分比进度条 + 后台高清徽标）、信息面板（分辨率、对齐残差、可环视范围等）、保存当前视角 3840px JPEG。

### 3. 作品库与工程化体验
- 作品库支持上传/本机路径导入成品全景、重命名、定位文件、删除、缩略图与预览图，卡片标注融合模式徽章（去重影接缝 / 多频段 / 平滑平均 / 快速加权）。
- 后台单线程任务队列（进度、日志、取消、离页不中断）；支持 CUDA GPU 加速并**在 GPU 异常或显存不足时自动降级 CPU 跑完**；**Web 静态资源零注释**（HTML/CSS/JS/SVG 注释为 0，CI 自动检查）。

---

## 快速开始

### 方式 A：直接运行 Releases 免安装便携包（普通用户推荐）
见上方「一键下载」。Windows 解压双击 `AeroPano.exe`；macOS/Linux 解压后终端执行 `./start.sh`。服务默认在 `http://127.0.0.1:8765/`，黑色窗口保持开启。

### 方式 B：源码运行（全平台通用，支持 GPU 加速）

**Windows（PowerShell）**
```powershell
git clone https://github.com/chenqicong528/dji-panorama-stitcher.git
cd dji-panorama-stitcher
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python run.py
# 或者直接双击 start.bat
```

**macOS / Linux**
```bash
git clone https://github.com/chenqicong528/dji-panorama-stitcher.git
cd dji-panorama-stitcher
chmod +x setup.sh start.sh
bash setup.sh            # 自动建 .venv、装依赖并启动
```

常用启动参数：`python run.py --port 8800 --host 127.0.0.1 --data ./my_data --no-browser`。端口被占用自动顺延。

**命令行批量拼接（不开网页）**
```bash
python cli.py "D:\DCIM\PANORAMA\001_0174" -o out\pano.jpg
python cli.py "D:\DCIM\PANORAMA\001_0174" -o out\pano_8k.jpg --width 8192 --blend multiband --quality 95
python cli.py "D:\DCIM\PANORAMA\001_0174" -o out\pano_cpu.jpg --cpu
```
`cli.py` 参数：`--width`（默认自动 6144）、`--no-refine`、`--exposure auto|none`、`--blend seam|multiband|smooth|linear`（默认 `seam`）、`--no-fill`、`--quality`、`--cpu`（强制 CPU）。

### 方式 C：Docker（服务器 / NAS / 任意有 Docker 的系统）
```bash
docker build -t aeropano:latest .
docker run -d --name aeropano -p 8765:8765 -v aeropano-data:/data -v /你的素材目录:/input:ro aeropano:latest
# 浏览器访问 http://127.0.0.1:8765/ ，网页里素材路径填 /input/xxx （容器内路径）
```

---

## 使用教程速览

1. **找到原始帧**：SD 卡 `DCIM/PANORAMA/001_xxxx/` 下的 `DJI_xxxx.JPG` 或 `PANO_xxxx.JPG`（25 / 26 / 33 / 35 张，带云台 XMP）。已合成的 2:1 成品图请走「作品库 → 导入 720 全景」。
2. **导入**：粘贴本机文件夹路径点「读取路径」，或把文件夹拖进窗口（也可上传）。页面自动忽略非云台图片并显示识别帧数与缩略图。
3. **选参数**：默认参数已调优（自动 6K、特征精修开启、自动曝光均衡开启、默认接缝双频段融合、补天开启、质量 95），直接点「开始合并全景」。
4. **不同融合模式怎么选**：
   - 日常默认选 `seam`（智能接缝双频段）：无多帧叠影、无镜头雾霭色差块、无天空色块；
   - 想要更宽的低频层次过渡可选 `multiband`（接缝多频段金字塔）；
   - `linear` 最快但只补偿整帧亮度常数；`smooth` 多帧平均仅作旧效果对比。

| 查看器快捷键 | 功能 |
| --- | --- |
| 鼠标拖动 / 滚轮 / 双击 | 环视 / 缩放 / 回正 |
| `← → ↑ ↓`、`+ -` | 环视（步进旋转）/ 缩放视角 |
| `PageUp` / `PageDown` | 保持视角切换上一件 / 下一件作品 |
| `空格` | 开关自动旋转（松手 2 秒恢复） |
| `Esc` | 退出全屏 / 返回作品库 |

---

## CUDA GPU 加速（可选）

支持在源码运行下开启 CUDA 加速（`app/pano/gpu.py` 自写融合 CUDA 内核），把**球面投影、k1/k2 畸变、双线性采样、增益与 8193 档 sRGB 精确 LUT、权重高斯模糊、双频段融合与补洞 Jacobi 迭代**放在 GPU 上执行；SIFT/BA 与小块探针增益拟合经实测留在 CPU 更快。

- **Windows 安装命令**（适配驱动 R452+、含最高支持 CUDA 11.4 的老驱动如 472.12，无需装 CUDA Toolkit）：
  ```bash
  .venv/Scripts/python -m pip install cupy-cuda11x==13.6.0 nvidia-cuda-runtime-cu11==11.8.89 nvidia-cuda-nvrtc-cu11==11.8.89 nvidia-cublas-cu11==11.11.3.6
  ```
- **Linux 安装命令**：`.venv/bin/python -m pip install cupy-cuda12x`（驱动需支持 CUDA 12）。
- **自动降级安全**：检测不到 GPU 或 CuPy 自动用 CPU；运行中显存不足或异常自动切 CPU 继续完成当前任务。
- 详见教程第 6 节：[GPU 加速开启与验证](docs/INSTALL_AND_PACKAGING.md#6-nvidia-cuda-gpu-加速开启与验证)。

---

## 实测性能与效果数据（真实测试）

测试环境：Intel i5-9400（6 核）/ 16 GB 内存 / NVIDIA GTX 1650 4GB（驱动 472.12）/ Windows / Python 3.13。完整数据见 **[docs/BENCHMARKS.md](docs/BENCHMARKS.md)**（含各轮迭代参数扫描、失败方案数据与全部 JSON 原始记录）。

### GPU 加速实测（6K 自动宽度，独立子进程）

| 素材 | 尺寸 | GPU 用时（首轮含初始化） | 同代码纯 CPU 用时 | 加速比 | 对齐 RMS（前→后） | 天空跳变 P95 |
| --- | --- | --- | --- | --- | --- | --- |
| 真图组 A（35 帧晴空） | 6144×3072 | 26.12 s | 62.38 s | **2.39×** | 44.39 → 1.41 px | 3.82 |
| 真图组 B（35 帧白天） | 6144×3072 | 24.67 s | 61.70 s | **2.50×** | 37.11 → 2.03 px | 3.80 |
| 真图组 C（35 帧夜景） | 6144×3072 | **20.97 s** | —（CPU 旧默认约 41–49 s） | ~2.1× | 73.79 → 1.63 px | 0.90 |
| 局部素材（7 帧） | 4320×925 | **6.00 s** | 6.6–7.4 s | — | 39.14 → 0.82 px | 6.52 |

- **最优分工后的 6K 热启动默认管线实测仅 18.51–19.53 s**，**Web 服务端默认 API 实跑管线用时 18.18 s / 18.50 s**（相比同素材旧版浏览器任务 74.57 s 快约 4 倍）。6K 单次 GPU 融合内核仅约 2.1 s。
- **合成 CC0 曝光抖动色彩测试**（25 帧、带姿态与曝光抖动）：不补偿 PSNR **26.08 dB / MAE 9.75**，默认接缝双频段 PSNR **43.10 dB / MAE 1.11**（PSNR 提升 **17.02 dB**，裁剪区 MAE 降 **87.6%**）。
- **去重影对比**：合成视差近楼重叠裁剪区锐度（Laplacian 方差）由旧多帧平均的 **7611 提升至默认接缝单帧的 10215（+34%）**；真实素材重影热点裁剪锐度较旧平滑平均提升约 **59%**。
- **平差精度**：k1+k2 + 3 轮 IRLS 较一阶 k1 线性在真图上内点 RMS 再降 **7%–11%**；1.2° 合成云台抖动集平均姿态误差由 **1.719° 收敛到 0.316°**。
- **自动化验证**：Playwright + Chrome 对查看器与 Web 流程 **13/13 通过**（含网页默认拼接验证），控制台 0 错误 0 警告；`scripts/check_web_clean.py` 验证 Web 文件 **0 注释**、JS 语法全部通过。

---

## 跨平台打包与自动发布

### 本机打包（在哪个系统跑就打出哪个系统的原生便携包）
```bash
pip install -r requirements.txt pyinstaller
python packaging/build_package.py --version 1.0.0
```
产物位于 `release/`：当前系统的 `AeroPano-1.0.0-<平台标签>.zip`（Win）或 `.tar.gz`（mac/Linux），以及全平台通用的 `source.zip` / `source.tar.gz` 与 `SHA256SUMS.txt`、`RELEASE_NOTES.md`。
> 本仓库 Windows 便携包已在本机用 PyInstaller 6 实际打包并实跑验证：`.exe` 能正常启动 Web 服务、返回零注释 HTML/CSS/JS，并通过 API 完整执行一次真实拼接生成 2048×1007 JPEG 成片（残差 RMS 0.58 px）。

### GitHub Actions 自动构建 4 路原生包并上传到 Releases
仓库自带 `.github/workflows/build-release.yml`：
- **正式发版**：`git tag v1.0.0 && git push origin v1.0.0` → 自动在 `windows-latest`、`macos-15-intel (x86_64)`、`ubuntu-latest` 并行打包上传，同时 `macos-15 (arm64)` 独立并行打包（规避 GitHub arm64 池拥堵拖累其他包发布），成功后自动追加到同一 Release 并合并校验表；也支持 Actions 页面 `Run workflow` 手动触发指定版本号上传到对应 `v<version>` Release；

### 在线演示站（GitHub Pages）
- 演示站源码位于仓库 [`site/`](https://github.com/chenqicong528/dji-panorama-stitcher/tree/main/site)（零第三方 CDN、零外部依赖、纯静态 HTML/CSS/JS + 手写 WebGL 查看器，同样通过零注释检查）。
- 发布到 `gh-pages` 分支根目录（已开启 `.nojekyll`）：
  ```bash
  python scripts/publish_pages.py            # 正常 git push 发布
  python scripts/publish_pages.py --via-api --enable   # 在 github.com git 端口受限的网络下改用 GitHub REST API 推送并自动开通 Pages
  ```
- 本地测试演示站：`python -m http.server 8910 --directory site`，然后浏览器打开 `http://127.0.0.1:8910/`；回归测试脚本 `tests/_ui/pages_test.cjs`（Playwright 自动验证球体渲染、拖拽缩放、小行星、分屏拖动、GPano 局部视角约束、截图下载与手机端排版）。
- **手动试打包**：GitHub 网页 **Actions → build-packages → Run workflow** 填版本号 → 运行完成后在该次运行页面底部 **Artifacts** 下载各系统压缩包。

逐步操作说明见 **[打包与自动发布教程第 8–9 节](docs/INSTALL_AND_PACKAGING.md#8-开发者本机打包教程pyinstaller)**。

---

## 项目结构

```
.
├─ run.py                     Web 服务启动入口（跨平台，自动选空闲端口、开浏览器）
├─ cli.py                     命令行批量拼接工具
├─ start.bat / start.sh       Windows / Linux 启动脚本
├─ start.command / setup.sh   macOS 双击启动 / POSIX 一键建虚拟环境安装启动脚本
├─ Dockerfile / .dockerignore Docker CPU 镜像构建文件
├─ requirements.txt           核心依赖（含可选 CUDA CuPy 依赖注释说明）
├─ packaging/
│  ├─ aeropano.spec           PyInstaller 单目录打包配置（精简体积、无 UPX 误报）
│  ├─ entry_point.py          冻结环境入口（freeze_support、便携 data/ 目录）
│  └─ build_package.py        跨平台打包 + 源码包 + SHA256 清单生成脚本
├─ .github/workflows/
│  └─ build-release.yml       Windows/macOS-Intel/macOS-ARM/Linux 四路原生打包与 Release 自动发布
├─ app/
│  ├─ config.py               路径与常量（兼容源码与 PyInstaller 冻结模式）
│  ├─ server.py               FastAPI 路由：素材扫描/上传、任务、作品库、静态文件
│  ├─ jobs.py                 后台单线程任务队列（进度、日志、取消）
│  ├─ library.py              作品库 JSON 索引、缩略图与预览图
│  ├─ pano/
│  │  ├─ metadata.py          XMP 云台角 / EXIF / GPano 读写、JPEG 编解码
│  │  ├─ camera.py            旋转矩阵、相机模型、k1/k2 正反投影
│  │  ├─ align.py             SIFT、FLANN、RANSAC、k1+k2 IRLS 稀疏光束法平差
│  │  ├─ geometry.py          等距柱状画布、分块反投影、平滑角度权重与边缘衰减
│  │  ├─ color.py             sRGB ↔ 线性光 8193 档精确 LUT
│  │  ├─ blend.py             线性曝光拟合、平滑增益场、接缝双频段/多频段融合、精确补洞
│  │  ├─ pipeline.py          端到端流程编排与 GPU 自动调度/回退
│  │  └─ gpu.py               CuPy CUDA 融合内核加速（自动处理 DLL 与 CPU 回退）
│  └─ static/                 原生 HTML/CSS/JS 单页应用（零注释、无 CDN、离线可用）
├─ scripts/
│  ├─ check_web_clean.py      CI 用 Web 零注释与 JS 语法检查
│  ├─ strip_web_comments.py   词法感知 Web 注释安全剥离工具
│  └─ make_public_effect_figures.py  生成公开 CC0/合成效果对比图
├─ tests/                     合成数据生成、真值回归、迭代基准与 Playwright 测试
└─ docs/                      教程文档、实测报告 BENCHMARKS.md、CC0 截图与效果配图
```

---

## 常见问题 FAQ

**Q：支持哪些大疆机型？**
只要是大疆全景模式拍的原始 JPG（带 `drone-dji:GimbalYawDegree` 等 XMP），不管是 `DJI_*.JPG` 还是 `PANO_*.JPG`、25/26/33/35 张都支持；EXIF 35mm 等效焦距自动换算像素焦距，内置常见机型预设并支持未知型号自动估计。目前仅处理 JPG 原始帧（DNG 会跳过）。

**Q：拍好的图已经导出成一张 2:1 大图了还要拼吗？**
不用。去「作品库 → 导入 720 全景」上传或本机路径导入就能直接拖动环视。本软件解决的是把 SD 卡里未合成的全景原始多帧合并成 2:1。

**Q：为什么拼出来局部还有雾蒙蒙的感觉或重影？**
默认 `seam` 已避免多帧叠影，并通过对比度归属优先避开雾霭重的局部；但某张原片本身若存在强烈光学反光点/大面积镜头雾，只能做到不把它扩散叠到其他干净画面上。拍摄时避开正逆光或使用遮光罩可减少原片雾霭。

**Q：天顶为什么是柔和渐变色？**
大疆球面全景天顶区域通常没有拍摄像素，补洞器取最近真实天空像素做调和扩散补齐，只写洞内像素。若天顶附近有复杂建筑边缘则只能做柔和近似。

**Q：为什么 macOS 便携包提示无法验证开发者？**
包未做苹果商业代码签名，按教程在访达右键「打开」或在目录执行 `xattr -dr com.apple.quarantine .` 即可正常使用。

---

## 开源借鉴与许可致谢

本项目的拼接算法、接缝思路与查看器交互调研参考了以下开源项目（**仅借鉴算法思路与接口经验，代码全部自行实现**；许可证已逐一核实）：

| 项目 | 许可证 | 借鉴要点 |
| --- | --- | --- |
| [OpenStitching/stitching](https://github.com/OpenStitching/stitching) | Apache-2.0 | OpenCV 接缝器 float32 调用约定与 `DpSeamFinder("COLOR")` 默认接缝思路 |
| [ppwwyyxx/OpenPano](https://github.com/ppwwyyxx/OpenPano) | MIT | 角衰减权重与多频段金字塔分层归属思想（Brown & Lowe 2007 路线） |
| [Montago/PanoStitchPy](https://github.com/Montago/PanoStitchPy) | MIT | DJI 云台角约定、SIFT + 旋转 BA、局部裁切思路 |
| [skibidius/DJIPanoBuilder](https://github.com/skibidius/DJIPanoBuilder) | MIT | 大疆元数据解析与球面投影管线组织 |
| [mpetroff/pannellum](https://github.com/mpetroff/pannellum) | MIT | 局部全景 `haov/vaov` 视角约束、自动旋转空闲恢复 |
| [mistic100/Photo-Sphere-Viewer](https://github.com/mistic100/Photo-Sphere-Viewer) | MIT | 陀螺仪初始对齐、屏幕方向修正与平滑跟随 |

- 核心依赖：[OpenCV](https://opencv.org/)、[NumPy](https://numpy.org/)、[SciPy](https://scipy.org/)、[FastAPI](https://fastapi.tiangolo.com/)、[Pillow](https://python-pillow.org/)、[CuPy](https://cupy.dev/)（可选 GPU 加速）。
- 文档与测试配图素材：[Poly Haven — Kloofendal](https://polyhaven.com/a/kloofendal_48d_partly_cloudy) 与 [Poly Haven — Pure Sky](https://polyhaven.com/a/kloofendal_48d_partly_cloudy_puresky)（**CC0 免版权**），以及 three.js 示例等距柱状贴图。

AeroPano 代码以 **MIT License** 开源，详见 [LICENSE](LICENSE)。欢迎 Star、Issue 反馈与 PR！
