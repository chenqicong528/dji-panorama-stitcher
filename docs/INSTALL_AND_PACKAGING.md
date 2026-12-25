# AeroPano 跨平台安装、GPU 加速、本机打包与自动发布完整教程

本教程覆盖普通用户直接下载使用、开发者源码运行、Docker 部署、本机自行打包，以及用 GitHub Actions 一键自动构建 Windows / macOS / Linux 原生安装包并发布到 GitHub Releases 的全部流程。

---

## 1. 系统与运行环境要求

| 项目 | 要求 |
| --- | --- |
| 支持操作系统 | Windows 10 / 11（64 位）、macOS 11+（Apple Silicon M 系列与 Intel 芯片均支持）、Linux（Ubuntu 20.04+ / Debian 11+ / Fedora 等 x86_64 发行版，其他架构可源码运行） |
| 浏览器 | Chrome / Edge / Firefox / Safari 15+（需要 WebGL1，用于 720° 球幕拖动环视） |
| Python（仅源码方式需要） | Python 3.10 及以上，推荐 Python 3.11 或 3.12 |
| 内存 | 建议 8 GB 以上，日常 6K 拼接推荐 16 GB（8K/12K/16K 输出建议 32 GB 或适当降低输出宽度） |
| GPU（可选） | 支持 NVIDIA CUDA 的显卡（如 GTX 16 系、RTX 20/30/40 系），用于加速投影、融合与补洞；没有 N 卡自动用 CPU |

**为什么不同系统的便携包不能混用？**
PyInstaller 是「原生打包」工具，不能跨系统交叉编译（在 Windows 上打出来的是 Windows 可执行程序，在 macOS 上打出来的只能跑在 macOS）。因此：
- 下载便携包时请选对对应系统与芯片架构的包；
- 跨平台源码包（`source.zip` / `source.tar.gz`）和 Docker 镜像在任何系统上都能跑；
- 本仓库配置了 GitHub Actions 矩阵流水线，会在微软/苹果/GitHub 提供的真实 Windows、macOS、Ubuntu 跑器上分别打包原生便携包并自动上传。

---

## 2. 从 GitHub Releases 直接下载（最省事）

打开仓库右侧 **Releases**（或访问 `https://github.com/chenqicong528/dji-panorama-stitcher/releases/latest`）：

| 你的设备 | 下载文件 | 包内入口 |
| --- | --- | --- |
| Windows 10/11 64 位 | `AeroPano-<版本>-windows-x64.zip` | 解压后双击 `AeroPano.exe`（或 `启动AeroPano.bat`） |
| 苹果芯片 Mac（M1/M2/M3/M4 等） | `AeroPano-<版本>-macos-arm64.tar.gz` | `./start.sh` 或双击 `start.command` |
| Intel 芯片 Mac | `AeroPano-<版本>-macos-x86_64.tar.gz` | `./start.sh` 或双击 `start.command` |
| Linux x86_64 | `AeroPano-<版本>-linux-x64.tar.gz` | `./start.sh` |
| 任意系统（想自己装依赖或开 GPU） | `AeroPano-<版本>-source.zip` / `.tar.gz` | 按第 4 节源码运行 |

### 校验下载完整性（SHA-256）

每个 Release 都附带 `SHA256SUMS.txt`。下载后在终端核对：

```bash
# Windows PowerShell
Get-FileHash .\AeroPano-1.0.0-windows-x64.zip -Algorithm SHA256

# macOS / Linux
shasum -a 256 AeroPano-1.0.0-*.tar.gz
```

把算出的哈希与 `SHA256SUMS.txt` 中对应文件名那一行对比，一致即说明文件下载完整。

---

## 3. 预编译便携包安装与启动（免装 Python）

### 3.1 Windows

1. 下载 `AeroPano-1.0.0-windows-x64.zip`，右键 **全部解压** 到一个非系统保护目录（例如 `D:\Tools\AeroPano`）。
2. 双击文件夹里的 **`AeroPano.exe`**（或 **`启动AeroPano.bat`**）。
3. 会弹出一个黑色命令行窗口，几秒后浏览器自动打开 `http://127.0.0.1:8765/`。
   - **黑色窗口不要关**：服务运行在窗口里，拼接时关窗口会中断任务；停止服务按 `Ctrl+C` 或直接关闭窗口。
   - 如果 Windows 弹出防火墙提示，本地单机使用保持默认即可（服务默认只监听本机 `127.0.0.1`）。
4. 你的拼接结果、上传素材与作品库索引默认保存在 exe 旁边的 **`data/`** 文件夹里。把整个文件夹拷到别的电脑，作品库数据会一起带走。
5. 本便携包为保持体积精简使用 **CPU 计算**（全功能可用）。Windows 免安装包实测在启动后可直接完成拼接任务。

### 3.2 macOS（Apple Silicon 与 Intel 通用步骤）

1. 下载对应芯片的 `.tar.gz`，在终端解压（或双击解压）：
   ```bash
   tar -xzf AeroPano-1.0.0-macos-arm64.tar.gz
   cd AeroPano
   ```
2. 首次运行给可执行权限：
   ```bash
   chmod +x AeroPano start.sh start.command
   ```
3. 启动方式任选：
   - 方式 A（终端推荐）：`./start.sh`，随后浏览器自动打开 `http://127.0.0.1:8765/`。
   - 方式 B（访达双击）：在访达中 **右键 `start.command` → 打开**（首次确认一次以后可直接双击）。
4. **macOS 安全提示“无法打开，因为无法验证开发者 / 已损坏”怎么办？**
   便携包未购买苹果开发者证书签名，属于 Gatekeeper 正常提示：
   - 在访达中右键 `AeroPano` 主程序（或 `start.command`）→ 点 **打开** → 在弹窗里再点 **打开**；
   - 或在终端进入解压目录执行一行解除隔离属性后正常运行：
     ```bash
     xattr -dr com.apple.quarantine .
     ```
5. 停止服务：回到终端按 `Ctrl+C`。

### 3.3 Linux

1. 解压并赋予权限：
   ```bash
   tar -xzf AeroPano-1.0.0-linux-x64.tar.gz
   cd AeroPano
   chmod +x AeroPano start.sh
   ./start.sh
   ```
2. **无图形界面的 Linux 服务器 / NAS**：服务默认尝试打开浏览器，可加 `--no-browser` 参数并监听局域网地址：
   ```bash
   ./start.sh --host 0.0.0.0 --port 8765 --no-browser
   ```
   然后在同一局域网其他电脑的浏览器访问 `http://<这台机器的IP>:8765/`。
   - 注意：对外开放局域网时请确保网络可信（本地工具本身无账号登录系统）。
3. 若运行时报缺少 `libglib` 等基础共享库（极小化 Docker/服务器镜像常见），Debian/Ubuntu 执行：
   ```bash
   sudo apt-get update && sudo apt-get install -y libglib2.0-0
   ```
4. 在 Linux 上做成开机自启 `systemd` 服务（可选）：
   ```ini
   # /etc/systemd/system/aeropano.service
   [Unit]
   Description=AeroPano 720 Panorama Stitcher
   After=network.target

   [Service]
   Type=simple
   WorkingDirectory=/opt/AeroPano
   ExecStart=/opt/AeroPano/AeroPano --host 0.0.0.0 --port 8765 --no-browser
   Restart=on-failure
   Environment=AEROPANO_DATA=/var/lib/aeropano

   [Install]
   WantedBy=multi-user.target
   ```
   启用命令：
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now aeropano
   ```

---

## 4. 跨平台源码运行（所有系统通用，可开 GPU 加速）

### 4.1 Windows 源码运行

```powershell
# 1) 解压源码包或在 git clone 的项目目录打开 PowerShell
python -m venv .venv

# 2) 安装依赖（国内网络可加 -i https://pypi.tuna.tsinghua.edu.cn/simple 加速）
.\.venv\Scripts\python -m pip install -r requirements.txt

# 3) 启动（自动选空闲端口并打开浏览器）
.\.venv\Scripts\python run.py
```
也可以直接双击项目根目录的 **`start.bat`**（在有本机共享环境时会优先用共享环境，找不到则回退系统 `python`）。

### 4.2 macOS / Linux 源码运行

最简单的一键脚本（自动创建 `.venv`、安装 `requirements.txt` 并启动）：
```bash
chmod +x setup.sh start.sh start.command
bash setup.sh
```
或者手动执行：
```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./start.sh
```

### 4.3 启动参数与命令行批量拼接

| 参数 | 说明 | 示例 |
| --- | --- | --- |
| `--port` | 指定起始端口（默认 8765，被占用自动顺延） | `python run.py --port 8800` |
| `--host` | 监听地址（默认 `127.0.0.1` 仅本机；局域网访问设 `0.0.0.0`） | `python run.py --host 0.0.0.0` |
| `--data` | 指定作品库与成片保存目录 | `python run.py --data /mnt/photos/aeropano_data` |
| `--no-browser` | 启动后不自动打开浏览器（适合服务器） | `python run.py --no-browser` |
| `--cpu`（`cli.py`） | 强制 CPU 拼接，不使用 CUDA GPU | 见下方 CLI 示例 |

命令行批量拼接（不开网页直接出图）：
```bash
# Windows（macOS/Linux 把 python 换成 .venv/bin/python）
python cli.py "D:\DCIM\PANORAMA\001_0174" -o out\pano_6k.jpg
python cli.py "D:\DCIM\PANORAMA\001_0174" -o out\pano_8k.jpg --width 8192 --blend seam --quality 95
python cli.py "D:\DCIM\PANORAMA" -o out\first_set.jpg --cpu
```
`cli.py --blend` 可选 `seam`（默认，接缝单帧归属双频段，去重影无重边）、`multiband`（接缝多频段金字塔）、`smooth`（多帧平滑平均，近景易重影）、`linear`（仅单帧标量增益快速融合）。

---

## 5. Docker 运行（跨 Windows / macOS / Linux）

无需在本机安装 Python，Docker 镜像内运行 CPU 版服务（适合 Linux 服务器、NAS、容器环境）。

```bash
# 在项目根目录构建镜像（目录里有 Dockerfile）
docker build -t aeropano:latest .

# 运行容器：映射端口、作品库数据目录，以及只读挂载你的素材盘
# 注意：网页里填写的是“容器内路径” /input/... ，不是电脑上的 D:\...
docker run -d --name aeropano \
  -p 8765:8765 \
  -v aeropano-data:/data \
  -v /你的本机/PANORAMA目录:/input:ro \
  aeropano:latest
```
打开浏览器访问 `http://127.0.0.1:8765/`（服务器部署则访问服务器 IP），在「拼接全景 → 本机路径」中填写 **`/input/001_0174`**（对应上面挂载到 `/input` 里的素材文件夹）。

常用维护命令：
```bash
docker logs -f aeropano      # 查看日志
docker stop aeropano         # 停止
docker start aeropano        # 再次启动
```

---

## 6. NVIDIA CUDA GPU 加速开启与验证

源码运行时可以启用 CUDA 加速（自写融合 CUDA 内核负责球面投影、畸变采样、增益与 sRGB LUT、权重模糊、双频段融合与补洞迭代）。官方 Releases 中的便携包为通用 CPU 包。

### Windows（NVIDIA 显卡）
- 适用：驱动版本 R452 以上（含 472.12 等最高支持 CUDA 11.4 的驱动，无需升级驱动、无需安装 CUDA Toolkit）。
- 激活虚拟环境后执行：
  ```powershell
  .\.venv\Scripts\python -m pip install cupy-cuda11x==13.6.0 nvidia-cuda-runtime-cu11==11.8.89 nvidia-cuda-nvrtc-cu11==11.8.89 nvidia-cublas-cu11==11.11.3.6
  ```
  若显卡较新、驱动在 525/527 以上想直接用 CUDA 12 版，也可安装 `cupy-cuda12x` 系列（对应 `nvidia-cuda-runtime-cu12` 等运行库）。

### Linux（NVIDIA 显卡）
```bash
.venv/bin/python -m pip install cupy-cuda12x
```
（要求驱动支持 CUDA 12，即 Linux 驱动 525.60.13+；老驱动可改装 `cupy-cuda11x`。）

### macOS
苹果平台不支持 NVIDIA CUDA，自动使用 CPU 拼接（功能与画质一致）。

### 验证 GPU 是否启用
1. 网页「拼接全景」按钮下方徽标会显示 **「CUDA GPU 加速已启用：NVIDIA GeForce …」**；
2. 或浏览器/终端访问 `http://127.0.0.1:8765/api/meta`，查看返回 JSON 中的 `"gpu": {"available": true, "name": "NVIDIA GeForce ..."}`；
3. 拼接任务的实时日志中会出现 `CUDA GPU 加速已启用`、`GPU 探针`、`GPU 加速渲染融合` 等步骤。

**安全兜底**：GPU 初始化失败、运行异常或显存不足时，程序会自动捕获并切换到 CPU 继续跑完当前任务，不会中断报错。想强制使用 CPU 可在命令行传 `--cpu`（CLI）或 `use_gpu=false`（Web 接口）。

---

## 7. 使用图文教程（从 SD 卡到 720° 环视）

### 第一步：找到大疆全景原始帧
- 大疆无人机拍完「球形 / 720° 全景」后，SD 卡目录结构通常如下：
  ```
  SD卡/
  └─ DCIM/
     └─ PANORAMA/
        ├─ 001_0174/          ← 一组球面全景原始单帧（25 / 26 / 33 / 35 张等）
        │  ├─ DJI_0001.JPG    （也可能是 PANO_0001.JPG）
        │  ├─ DJI_0002.JPG
        │  └─ ...
        ├─ 002_0188/
        └─ ...
  ```
- **注意区分**：
  - **原始单帧**（`DJI_xxxx.JPG` 或 `PANO_xxxx.JPG`，每张 4:3 透视图，带 `drone-dji:GimbalYawDegree` 等 XMP 字段）→ 用来**拼接**，放入「拼接全景」页。
  - **DJI Fly 导出的成品 2:1 全景图**（一张长宽比 2:1 的大图）→ 不需要拼接，直接在「作品库 → 导入 720 全景」里导入就能拖动环视。
  - 经过截图、微信非原图转发、修图软件另存的照片会丢失 XMP 云台姿态，程序会自动忽略。

### 第二步：导入与拼接（3 种方式任选）
1. **本机路径（最快、不复制照片）**：在「拼接全景」路径框粘贴文件夹路径（如 `D:\DCIM\PANORAMA\001_0174`），点「读取路径」。
2. **拖拽**：把整个文件夹直接拖进网页窗口。
3. **选择文件/文件夹上传**：点「选择文件夹」上传原图到本机 `data/uploads/`。

读取后页面会显示识别出的帧数、相机型号、每帧云台角度（`Y↑` 偏航、`P` 俯仰）与缩略图。

### 第三步：参数怎么选

| 参数 | 建议 |
| --- | --- |
| 输出宽度 | 默认「自动」输出 6144×3072（约 6K），日常清晰与速度最均衡；想快选 4K（4096），追求细节可选 8K（8192） |
| 特征精修对齐 | 默认开启（SIFT + 光束法平差 k1+k2 二阶畸变 + 抗差 IRLS），把云台角误差从几十像素修到 1～2 px 以内 |
| 自动曝光均衡 | 默认开启（线性光 IRLS + 平滑空间增益场），消除大疆各朝向 1–2 档自动曝光差引起的深浅色块 |
| 融合算法（高级选项） | 默认 **智能接缝去重影**（单帧归属去重影 + 双频段平滑消色差，推荐）；可选接缝多频段 `multiband`、多帧平滑 `smooth`（易重影）、快速加权 `linear` |
| 补全天顶/空洞 | 默认开启（粗到细边界精确调和扩散，只写空洞像素、不覆盖周围天空） |
| JPEG 质量 | 默认 95（推荐）；归档可选 98，快速预览可选 90 |

点击「开始合并全景」，页面实时显示各阶段进度与日志，离开拼接页任务也不会中断（侧栏持续显示进度）。

### 第四步：像 DJI Fly 一样拖动环视
- **环视**：鼠标左键按住拖动（手机单指拖动），松手带惯性。
- **缩放**：滚轮或双指捏合（视角 25°–105°），双击画面回到初始视角。
- **局部全景自动约束**：180° 或水平局部素材自动识别覆盖范围并写入 GPano 裁切参数，拖拽到边缘会自动限位，不会拖进空白黑区。
- **切换作品**：查看器左右边缘 `‹ / ›` 按钮或键盘 `PageUp / PageDown`，保持当前观察方向切换作品。
- **小行星视角**：底部「小行星」按钮切换立体投影小行星，上下拖动或滚轮缩放，左右拖动旋转。
- **自动旋转与沉浸**：开启自动旋转后拖动会暂停、松手 2 秒恢复；3.5 秒无操作界面自动淡出（移动鼠标恢复），按 `空格` 开关自动旋转。
- **保存画面**：底部「保存画面」把当前视角导出为 3840 px 高清 JPEG。
- **全屏**：底部「全屏」或按 `F11` 进入沉浸浏览；`Esc` 退出全屏/返回。

---

## 8. 开发者本机打包教程（PyInstaller）

### 8.1 为什么不能“一键在 Windows 上同时打出 macOS 和 Linux 的 exe”？
PyInstaller 的工作方式是把你当前 Python 环境的解释器、C 扩展动态库（`.pyd` / `.so` / `.dylib`）和代码打包成原生程序：
- Windows 编译产物是 PE 格式 `.exe` + `.dll` / `.pyd`；
- macOS 产物是 Mach-O 格式可执行文件 + `.dylib`（还分 `arm64` 和 `x86_64` 两种 CPU 架构）；
- Linux 产物是 ELF 可执行文件 + `.so`。
这三者二进制格式与动态链接器完全不同，所以**必须在对应操作系统（及对应 CPU 架构）上原生构建**。跨系统自动化请直接用下一节的 **GitHub Actions 矩阵工作流**。

### 8.2 在你自己的系统上一键打包
在对应系统的项目根目录执行：

```bash
# 1) 安装依赖与打包工具（建议在虚拟环境 .venv 里）
pip install -r requirements.txt pyinstaller

# 2) 运行跨平台打包脚本（自动识别当前系统与 CPU 架构）
python packaging/build_package.py --version 1.0.0
```

脚本会自动完成：
1. 读取 `packaging/aeropano.spec` 调用 PyInstaller 构建单目录版（onedir）到 `dist/AeroPano/`；
2. 写入对应系统的启动脚本（Windows `启动AeroPano.bat`；macOS `start.command` / `start.sh`；Linux `start.sh`）与中文 `快速开始.txt`；
3. 打包便携压缩包与全平台通用源码压缩包到 `release/`；
4. 生成 `release/SHA256SUMS.txt` 与 `release/RELEASE_NOTES.md`。

| 在哪台机器上运行脚本 | 生成的便携包文件名 |
| --- | --- |
| Windows 10/11 x64 | `release/AeroPano-1.0.0-windows-x64.zip` |
| Apple Silicon Mac（M 系列） | `release/AeroPano-1.0.0-macos-arm64.tar.gz` |
| Intel Mac | `release/AeroPano-1.0.0-macos-x86_64.tar.gz` |
| Linux x86_64 | `release/AeroPano-1.0.0-linux-x64.tar.gz` |
| 任意系统（源码包） | `release/AeroPano-1.0.0-source.zip` 与 `.tar.gz` |

其他可选参数：
- `--skip-pyinstaller`：不重新跑 PyInstaller，直接对 `dist/AeroPano` 已有产物重新压缩（改启动说明文字后很好用）。
- `--source-only`：只打跨平台源码包与清单，不要求本机有 `dist/`（CI 的 Release 汇总步骤用的就是这个参数）。
- `--out-dir 自定义目录`：指定输出目录。

### 8.3 打包时的几个设计细节（代码里已实现）
- **不打包 GPU 运行时进便携包**：`.spec` 的 `excludes` 排除了 `cupy`、`torch`、GUI 框架等重型可选包，Windows 便携包压缩后仅约 109 MB，纯净无冗余。需要 CUDA 加速的用户使用源码安装方式即可。
- **隐藏导入（hiddenimports）**：自动收集 `uvicorn`、`fastapi`、`multipart`/`python_multipart`、`PIL` 动态插件子模块，确保 PyInstaller 打包后 HTTP 服务、图片解码上传都能正常运行。
- **静态资源与数据目录定位**：`app/config.py` 检测 `sys.frozen`：冻结模式下静态网页从 PyInstaller 资源目录读取；用户数据默认放在可执行程序旁边的 `data/` 文件夹（绿色便携、随包拷贝）。
- **多进程安全**：入口 `packaging/entry_point.py` 调用 `multiprocessing.freeze_support()`，避免 Windows 冻结环境下多进程模块异常。
- **打包后务必做一次冒烟测试**：本机 Windows 便携包在交付前已用 `AeroPano.exe` 实跑验证了「启动 HTTP 服务、返回静态网页与 JS/CSS、API 提交真实拼接任务并输出 JPEG 成片」全流程。

### 8.4 macOS 分发签名（可选进阶）
默认打出的未签名包按第 3.2 节方法即可运行。如果你有 Apple Developer 证书并想免提示分发，可在 macOS 打包后执行：
```bash
codesign --force --deep --sign "Developer ID Application: Your Name (TEAMID)" dist/AeroPano/AeroPano
# 分发压缩包后可进一步用 xcrun notarytool 做苹果公证（Notarization）
```

---

## 9. GitHub Actions 自动打三平台四架构包并发布到 Releases

仓库已内置 `.github/workflows/build-release.yml`，会在 GitHub 提供的**真实原生跑器**上自动构建：
- `windows-latest` → `AeroPano-<版本>-windows-x64.zip`
- `macos-15`（Apple Silicon arm64） → `AeroPano-<版本>-macos-arm64.tar.gz`
- `macos-15-intel`（Intel x86_64） → `AeroPano-<版本>-macos-x86_64.tar.gz`
- `ubuntu-latest`（Linux x86_64） → `AeroPano-<版本>-linux-x64.tar.gz`
外加全平台源码包 `source.zip` / `source.tar.gz` 与汇总 `SHA256SUMS.txt`。

工作流里还会先自动跑冒烟测试与 `scripts/check_web_clean.py`（检查所有 HTML/CSS/JS/SVG 零注释、JS 语法通过），测试不过则不发布。

### 方式 A：打版本标签自动发布到 GitHub Releases（推荐给正式发版）
```bash
git tag v1.0.0
git push origin v1.0.0
```
推送 tag 后：
1. 打开仓库顶部 **Actions** 标签页，能看到 `build-packages` 工作流开始运行。Windows、Linux、macOS Intel 三个平台在 `build` 矩阵中并行构建，Apple Silicon（`build-arm64`）作为独立并行任务构建；
2. 前三个稳定平台约 2.5–4 分钟构建完成，`release` 任务立即把这三个原生包、源码包和 `SHA256SUMS.txt` 上传（或覆盖更新到已存在的同 tag）到 **Releases → v1.0.0** 页面；
3. `macos-arm64` 任务一旦从 GitHub Apple Silicon 公共池抢到 runner 并构建成功，独立的 `release-arm64` 任务会自动把 `AeroPano-<版本>-macos-arm64.tar.gz` 追加到同一个 Release，并合并更新 `SHA256SUMS.txt`（两个上传任务用 `concurrency` 互斥串行，不会互相覆盖校验表）。
4. 为什么拆开：`macos` arm64 公共池在高峰期常出现官方提示 `Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times`，若与其他包共用 `needs: build` 矩阵汇总，arm64 排队超时取消会导致其他三个已经打好的包也无法发布。拆开后互不影响。

### 方式 B：网页手动触发（按指定版本号构建并发布到 Release）
1. 打开 GitHub 仓库网页顶部 **Actions** → 左侧选 **`build-packages`**。
2. 点右侧 **Run workflow** 下拉按钮，选择分支 `main`，填入版本号（如 `1.0.1`）点绿色按钮运行。
3. 流水线会自动计算 tag `v1.0.1`（若填 `v1.0.1` 会自动去掉重复的 `v`），把打好的包发布到 `v1.0.1` Release（若该 Release 已存在则覆盖同名附件并更新 `SHA256SUMS.txt`）；运行详情页底部的 **Artifacts** 区域也会保留 `AeroPano-windows-x64`、`AeroPano-macos-arm64`（如已产出）、`AeroPano-macos-x86_64`、`AeroPano-linux-x64` 工作流产物备查。
4. 如果 `macos-arm64` 因 GitHub 容量不足显示 `continue-on-error` 取消，可直接在 Actions 运行页点 **Re-run failed jobs** 单独重排该任务；重排成功后 `release-arm64` 会自动补齐 Release 附件。M 系列 Mac 急需使用时也可直接用源码包 `bash setup.sh` 原生运行，或用 Rosetta 2 运行 `macos-x86_64` 包。

### 如果你 Fork 了这个仓库想自己跑
- GitHub 默认对 Fork 仓库关闭 Actions 自动触发：第一次进 **Actions** 页面点 **I understand my workflows, go ahead and enable them** 开启即可。
- 工作流已声明 `permissions: contents: write` 并使用 GitHub 内置 `GITHUB_TOKEN`，无需额外配置密钥即可自动创建/上传 Release。

---

## 10. 常见问题排查

| 问题现象 | 原因与解决办法 |
| --- | --- |
| 启动后浏览器没有自动弹出 | 看命令行窗口里打印的实际地址（端口被占用会自动顺延到 8766、8767 等），手动在浏览器输入该地址访问 |
| 提示「没有检测到云台姿态信息」 | 素材不是大疆全景模式原始 JPG，或经软件另存丢失了 `drone-dji` XMP；已是 2:1 成品全景请去「作品库 → 导入 720 全景」 |
| 提示「素材不完整：至少需要 2 张」 | 检查所选目录是否有至少 2 张带云台 XMP 的 JPG（DNG、截图、PNG 不参与识别） |
| 端口 8765 被别的程序占用 | `run.py` 会自动顺延到下一个空闲端口；也可显式 `--port 9000` |
| 拼接很慢，想确认有没有走 GPU | 拼接页徽标、`/api/meta` 返回和任务日志三处可确认；便携包默认 CPU，GPU 需源码安装 CuPy |
| 拼接中途显存不足 | 程序自动回退 CPU 继续跑完；也可手动选 4096 宽度或传 `--cpu` |
| 12K / 16K 输出内存爆掉 | 高分辨率全画布 float32 缓冲占用大，建议 16 GB 以下内存选 4K/6K/8K 输出 |
| Docker 里提示「路径不存在」 | 容器内路径必须是你 `docker run -v 本机目录:/input` 映射后的路径（如 `/input/001_0174`），不是 Windows 的 `D:\...` |
| macOS 提示「已损坏」或「无法验证开发者」 | 未做苹果开发者签名导致，执行 `xattr -dr com.apple.quarantine .` 或右键「打开」即可（见 3.2 节） |
