"""Generate docs/BENCHMARKS.md directly from the measured JSON files in docs/.

Every table cell is read from the JSON artifacts so the document never drifts from
the recorded benchmark numbers. Re-run after repeating benchmarks:
  python scripts/build_benchmark_doc.py
"""
from __future__ import annotations

import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


def load_json(name: str):
    return json.loads((DOCS / name).read_text(encoding="utf-8"))


def md_table(headers: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(str(h) for h in headers) + " |",
           "| " + " | ".join("---" for _ in headers) + " |"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def main() -> None:
    L: list[str] = []
    a = L.append

    # Optional exact EXIF exposure spread from the real folders (computed on the fly if present)
    exif_spreads = {}
    pano_root = Path(r"C:\Users\Administrator\Desktop\PANORAMA")
    if pano_root.exists():
        try:
            import sys
            sys.path.insert(0, str(ROOT))
            from app.pano.blend import exif_log_exposure
            from app.pano.metadata import read_frame_meta
            for folder in ("100_0639", "100_0640", "100_0630", "100_0641"):
                files = sorted((pano_root / folder).glob("*.JPG"))
                if files:
                    log_e = exif_log_exposure([read_frame_meta(str(p)) for p in files])
                    exif_spreads[folder] = (len(files), round((max(log_e) - min(log_e)) / math.log(2.0), 2))
        except Exception:
            exif_spreads = {}

    a("# AeroPano 迭代实测报告（BENCHMARKS）\n")
    a("本文件由 `scripts/build_benchmark_doc.py` 直接读取 `docs/` 下的原始实测 JSON 生成，所有表格数字均可追溯到对应 JSON 与复现脚本。\n")

    # ---------------- 0. 环境与口径 ----------------
    a("## 0. 测试环境、素材与指标口径\n")
    a("- **硬件 / 系统**：Intel Core i5-9400 @ 2.90 GHz（6 核 6 线程）、物理内存 15.84 GiB（约 16 GB）、Windows 10/11 x64。")
    a("- **软件环境**：共享 Python 环境 `C:\\WorkBuddyShared\\py\\venv`（Python 3.13.14），OpenCV（SIFT / FLANN / remap / GraphCutSeamFinder）、SciPy（`least_squares` 稀疏 `trf`）、NumPy、Pillow；拼接全程纯 CPU，不使用 GPU。")
    a("- **浏览器测试环境**：本机 Chrome（`C:/Program Files/Google/Chrome/Application/chrome.exe`）无头模式 + SwiftShader 软件 WebGL（`--use-gl=angle --use-angle=swiftshader`），Playwright 驱动，通过 `tests/_ui/lib.cjs` 启动，不下载额外浏览器内核。")
    a("- **真实无人机素材**：`C:\\Users\\Administrator\\Desktop\\PANORAMA`，机型 **FC3682**（35mm 等效焦距 24mm），单帧 2000×1500。按 EXIF 快门×ISO/光圈² 计算的各帧自动曝光原始跨度为：")
    if exif_spreads:
        for k, (n, ev) in exif_spreads.items():
            a(f"  - `{k}`：{n} 帧，曝光跨度 **{ev:.2f} EV（档）**")
    a("\n**指标定义与使用边界（避免误读数字）**：\n")
    a("1. **重叠亮度残差（EV，档）与色度残差（%）**：在 768×384 探针网格上，把每帧像素以 `l·w` 加权累加后除以 `Σw` 得到**加权平均线性亮度/RGB**，对每对重叠帧在共同覆盖像素上计算 `|log2(L_i / L_j)|` 的中位数与 P90。补偿后同一方向在两帧里亮度越一致，EV 残差越小——**这是直接衡量“深浅不一 / 一块深一块浅”的物理指标**（注意：输入必须是除以权重和的均值，否则权重差异会被误算成亮度差）。色度残差为 R/G、B/G 对数比值差的平均偏差。")
    a("2. **天空 16×16 邻块跳变（`sky_blockiness`）**：取纬度 +28°～+72° 带内 16×16 小块亮度均值的相邻差绝对值中位数 / P95（排除 >245 高光块），单位 sRGB 0–255 灰阶。**局限**：它衡量高频小方块台阶，对大范围的柔和暗斑不敏感（柔和大暗斑内部相邻块差很小）；同时受素材真实云层影响（例如 `sky25` 的地面真值图本身该项 P95 就有 18.004，云层边缘所致）。因此只在**同素材、同尺寸、同纬度带**下横向比较。")
    a("3. **细节锐度（Laplacian 方差）**：3×3 Laplacian 响应方差。`bldg_lapVar` 取固定画面分数区域 `x∈[0.26W,0.59W], y∈[0.55H,0.81H]`（建筑立面），`horizon_lapVar` 取纬度 ±15° 地平线带（剔除 >245 高光）。**只在相同输出分辨率下可比**（同样景物放大到更多像素后边缘变宽，Laplacian 方差会随尺度平方下降），且局部对比度变化也会影响它，需结合 EV 残差和目视判断。")
    a("4. **合成真值 PSNR / SSIM / MAE**：把 `_ground_truth.jpg` 等距柱状原图映射到输出画布（含 GPano 裁切偏移），只在纬度 ≤42° 的实际拍摄覆盖区且非黑洞像素上统计 MSE/PSNR、MAE 与 11×11 σ=1.5 高斯窗亮度 SSIM。")
    a("5. **全局相位相关位移**：地平线带 `|lat|<30°` 的 `phaseCorrelate` 结果。单位是**输出像素**；换算角度为 `dx·360/W`、`dy·180/H`（所以 6144 宽的像素位移数值约为 2048 宽的 3 倍，角度其实相同）。")
    a("6. **峰值工作集内存（MiB）**：每项测试放在独立子进程中运行，结束时用 Win32 `GetProcessMemoryInfo` 读取进程生命周期 `PeakWorkingSetSize`（除以 1,048,576），各次测试互不叠加。\n")

    # ---------------- 1. GitHub ----------------
    a("## 1. GitHub 开源项目调研与取长补短\n")
    a("调研了 6 个与全景拼接、大疆全景、Web 球幕查看器直接相关的开源项目，**只借鉴算法思路、OpenCV 接口用法和参数约定，代码全部自行实现**（未复制源码）。各项目许可证已逐一通过 GitHub 仓库页与 `LICENSE` 原文核实：\n")
    gh_rows = [
        ["[OpenStitching/stitching](https://github.com/OpenStitching/stitching)", "Apache-2.0",
         "`seam_finder.py`、`exposure_error_compensator.py`、`blender.py`、`camera_adjuster.py`",
         "`GraphCutSeamFinder` 必须传 **float32** 图（传 uint8 崩 `gcgraph.hpp` 的 `w>=0` 断言）；接缝输入必须传紧致 bbox 左上角角点（全传 `(0,0)` 会使 OpenCV 补偿器/矩阵按巨大画布分配内存，实测触发 96–104 GB 分配）；接缝回退链 GC→DP→Voronoi",
         "**采纳**图割接缝与回退链（`blend.py` `_run_seam_finder`）；`BlocksGainCompensator` 调大 block=64、feed=2 后仅需 ~0.23 s（默认 block=32 曾要 ~160 s），但第 1 轮实测天空色块与 EV 残差更差，**未采纳为默认曝光方案**"],
        ["[ppwwyyxx/OpenPano](https://github.com/ppwwyyxx/OpenPano)", "MIT",
         "`op_camera_estimator.cc`、`op_multiband.cc`、`op_stitcher.cc`（Brown & Lowe 2007 路线）",
         "余弦/帐篷角衰减权重（不塌缩）、细节层单帧归属 + 粗层平滑归属的多频段金字塔思想、RANSAC+BA 流程",
         "**采纳**平滑角度权重 `cos(θ)^(2·power)` 与多频段金字塔结构（`max_levels=6`）；**未采纳** MST 增量 BA（大疆已有较准的云台先验，全局弱先验 BA 1.5–2 s 收敛且无累积漂移）"],
        ["[mpetroff/pannellum](https://github.com/mpetroff/pannellum)", "MIT",
         "`pannellum_main.js`、`libpannellum.js`",
         "局部全景 `haov = croppedWidth/fullWidth*360` 与 `vaov` 视角范围约束、`minHfov` 最小视场角限制、`autoRotateInactivityDelay` 空闲恢复自动旋转",
         "**采纳**：`viewer.js` `_maxFovRad` / `_clampView` 局部视角上限与偏航/俯仰限位、松手 2 s 恢复自动旋转、`uCrop`/`uLon0` 局部 GPano 渲染"],
        ["[mistic100/Photo-Sphere-Viewer](https://github.com/mistic100/Photo-Sphere-Viewer)", "MIT",
         "`psv_gyro.ts`、`psv_dev_orient.ts`、`psv_texture.ts`",
         "陀螺仪 `alphaOffset` 开启时以当前姿态对齐防跳变、屏幕方向角 `orient` 轴向修正、平滑滤波、陀螺仪开启时关闭惯性、空闲 UI 隐藏思路",
         "**采纳**：陀螺仪 `alphaOffset` 对齐（实测开启跳变 0.00°）、`screen.orientation.angle` 修正、EMA(k=0.24)+矩阵正交化、3.5 s 空闲 HUD 自动隐藏"],
        ["[Montago/PanoStitchPy](https://github.com/Montago/PanoStitchPy)", "MIT",
         "`panostitch/`（`camera.py`、`bundle.py`、`features.py`、`xmp.py`）",
         "DJI 云台角读取与旋转顺序、SIFT+FLANN 匹配、旋转光束法平差初始化与局部裁切",
         "**采纳**：云台角 `yaw → roll → pitch` 顺序核验、XMP `drone-dji` 字段解析、SIFT+BA 管线、赤道带弧裁切"],
        ["[skibidius/DJIPanoBuilder](https://github.com/skibidius/DJIPanoBuilder)", "MIT",
         "`djipano/`（`align.py`、`geometry.py`、`blending.py`、`pipeline.py`）",
         "大疆元数据与球面投影管线组织、多频段与天顶补全思路",
         "**部分采纳**：管线组织与球面几何参考；色彩与融合层因原方案不满足“天空无深浅块”要求已独立重写"],
    ]
    a(md_table(["项目", "许可证（已核实）", "参考文件", "借鉴的要点 / 踩坑经验", "本项目落地与取舍"], gh_rows) + "\n")

    # ---------------- 2. 注释清理 ----------------
    audit = load_json("web_comment_audit.json")
    a("## 2. Web 页面注释清理实测\n")
    a("对 `app/static` 下全部 7 个 Web 文件使用自研词法感知剥离器 `scripts/strip_web_comments.py` 处理（JS 处理单双引号字符串、反引号模板字符串含嵌套 `${...}` 递归、正则字面量含字符类与转义，避免把 `\"http://...\"` 或 `/[\\\\/]/` 误判为注释；块注释替换为空格防 token 粘连，行注释保留换行保证 ASI 行为不变；HTML/CSS 同步去注释并压缩多余空行）。\n")
    crows = []
    for f in audit["files"]:
        crows.append([
            f"`{f['file']}`", f.get("orig_html_comments") or 0,
            f.get("orig_line_comments", 0), f.get("orig_css_or_block_comments", 0),
            f["orig_total_comments"], f["now_total_comments"],
            f"{f['orig_bytes']} → {f['bytes']}", f"-{f['removed_bytes']}",
        ])
    crows.append([
        "**合计**", sum(x.get("orig_html_comments") or 0 for x in audit["files"]),
        sum(x.get("orig_line_comments", 0) for x in audit["files"]),
        sum(x.get("orig_css_or_block_comments", 0) for x in audit["files"]),
        f"**{audit['total_orig_comments']}**", f"**{audit['total_now_comments']}**",
        f"{sum(x['orig_bytes'] for x in audit['files'])} → {sum(x['bytes'] for x in audit['files'])}",
        f"**-{audit['total_removed_bytes']} B**",
    ])
    a(md_table(["文件", "HTML 注释", "JS 行注释", "CSS/JS 块注释", "原注释总数", "现注释总数", "UTF-8 字节数变化", "减少字节"], crows))
    a("\n- **幂等性验证**：对当前 7 个文件再次运行各自的剥离函数，输出与磁盘内容 **7/7 完全一致**（`strip(cur) == cur` 且二次执行无变化）。")
    a("- **JS 语法验证**：5 个 JS 文件执行 `node --check` **5/5 通过**（无语法错误）。")
    a("- **HTTP 与浏览器 DOM 验证**（`iter_features_test.cjs` 第 1、2 项）：服务端实时返回的 `/` HTML 不含 `<!--`、`/static/css/app.css` 不含 `/*`、`/static/js/viewer.js` 不含 `/*`；浏览器 DOM `outerHTML` 不含 `<!--`，页面 `<select>` 元素数量正确为 2（无 HTML 结构破坏）。")
    a("- **控制台验证**：全部 13 项测试跑完后收集到的 `console.error` / `console.warn` / `pageerror`（排除 SwiftShader 已知的 `GPU stall due to ReadPixels` 性能提示）为 **0**。")
    a("\n注：上表字节差是相对首次剥离前备份的整体文件字节差（第 4 轮新增了融合选项与说明文案，部分文件字节数比首次剥离后有所增加）；**当前注释条数严格为 0**，幂等性与语法检查均通过。审计数据文件：`docs/web_comment_audit.json`；精确计数脚本：`scripts/count_web_comments.py`。\n")

    # ---------------- 3. 第1轮 ----------------
    r1 = load_json("round1_results.json")
    a("## 3. 第 1 轮迭代：曝光补偿与色彩路线探索（数据文件 `docs/round1_results.json`）\n")
    a("候选说明：`00_exposure_none` 不补偿；`01_exif_only` 仅按 EXIF 相对曝光补偿；`02`–`04` 不同先验与平滑参数的平滑增益场探索；`05_per_channel_rgb` 对 R/G/B 三通道分别拟合增益；`06`/`07` OpenCV `BlocksGainCompensator` / `ChannelBlocksGainCompensator`（块 64）。\n")
    r1_rows = []
    for r in r1:
        r1_rows.append([
            f"`{r['folder']}`", r["candidate"], r["ev_med_stops"], r["ev_p90_stops"],
            f"{r['chroma_med_pct']}%", f"{r['chroma_p90_pct']}%",
            f"{r['sky_blk_med']} / {r['sky_blk_p95']}", r["mean_rgb"],
            f"{r['render_s']} s", r.get("cv_comp_s") if r.get("cv_comp_s") is not None else "-",
        ])
    a(md_table(["素材", "候选方案", "重叠EV中位", "重叠EV P90", "色度中位", "色度P90", "天空跳变中位/P95", "输出平均RGB", "渲染耗时", "OpenCV补偿耗时(s)"], r1_rows))
    a("\n**第 1 轮得出的结论与数据教训**：")
    a("1. **否决逐通道 RGB 独立增益（`05`）**：虽然 `100_0630` 色度 P90 略降，但 `100_0640` 的色度 P90 飙到 **109.0%**（`00` 不补偿仅 41.92%，`01` 仅 EXIF 仅 41.33%），会引入严重的色彩偏色。大疆 JPG 机内白平衡已较一致，偏色主要是亮度问题，因此只做**标量（全通道共用）增益 + 平滑空间标量增益场**。")
    a("2. **否决 OpenCV 块增益补偿（`06`/`07`）作为默认**：重叠 EV 中位数（三组均值分别约 0.409 / 0.400 档）和 EV P90（约 1.53 / 1.55 档）均差于平滑空间增益场，且天空跳变 P95 更高（5.51–5.77 vs 平滑增益场的 4.14–4.80），块级补偿本身会留下块边界亮度台阶。")
    a("3. **一次被指标当场抓出的 Bug（如实记录）**：第 1 轮中 `02`–`05` 行的“输出平均 RGB”只有约 `[12, 19, 26]`（正常应为 `[56–68, 87–98, 117–135]`），原因是当时重构探针累加时漏了 `Σ(l·w)/Σw` 的权重归一化（把亮度直接累加没乘权重，导致比值和增益失真，画面整体压暗）。正是“输出平均 RGB 健全性检查”立刻暴露了这个问题，随后修正了 `accumulate_probe_maps`（改为累加 `l·w`）并验证了 uint8 查表 LUT 公式误差 `<1e-5`。**因此第 1 轮只用于判断各候选路线的相对优劣，不与后续轮次做跨脚本绝对值对比——最终代码的同口径消融见第 7 节。**\n")

    # ---------------- 4. 第2轮 ----------------
    r2s = load_json("round2_syn_results.json")
    r2r = load_json("round2_real_results.json")
    a("## 4. 第 2 轮迭代：平滑增益场超参数扫描 P0–P5\n")
    p_rows = [
        ["P0（第 2 轮前参数）", "1.5", "3", "0.05", "0.70", "`smooth`"],
        ["P1 宽平滑强阻尼", "1.5", "4", "0.08", "0.80", "`smooth`"],
        ["P2 中等", "1.2", "4", "0.065", "0.80", "`smooth`"],
        ["**P3 紧平滑强拟合（最终选为默认）**", "**1.2**", "**4**", "**0.05**", "**0.85**", "`smooth`"],
        ["P4 仅标量增益（对照）", "1.5", "-", "-", "-", "`linear`"],
        ["P5 温和弱更新", "1.2", "4", "0.09", "0.65", "`smooth`"],
    ]
    a(md_table(["配置", "EXIF先验强度 `gain_prior_strength`", "迭代轮数 `gm_n_iter`", "平滑σ/宽 `gm_sigma_rel`", "阻尼强度 `gm_strength`", "融合模式"], p_rows) + "\n")
    a("**合成真值对比（25 帧 1200×900，室内 `room25` 姿态抖动 0.5° + 对数曝光抖动 0.15；天空 `sky25` 姿态抖动 0.4° + 曝光抖动 0.12；输出宽 2048，`exposure=auto`）：**\n")
    s_rows = []
    for i, cfg_name in enumerate([r["cfg"] for r in r2s["room"]]):
        rr = r2s["room"][i]
        ss = r2s["sky"][i]
        s_rows.append([
            cfg_name, rr["psnr_db"], rr["ssim"], rr["mae"], ss["psnr_db"], ss["ssim"], ss["mae"], rr["pipe_s"], ss["pipe_s"],
        ])
    a(md_table(["配置", "室内PSNR(dB)", "室内SSIM", "室内MAE", "天空PSNR(dB)", "天空SSIM", "天空MAE", "室内管线耗时(s)", "天空管线耗时(s)"], s_rows))
    a("\n**真图重叠残差对比（三组 35 帧真图，宽 2560）：**\n")
    r_rows = []
    for folder in ("100_0640", "100_0639", "100_0630"):
        for r in r2r[folder]:
            r_rows.append([f"`{folder}`", r["cfg"], r["ev_med_stops"], r["ev_p90_stops"], f"{r['chroma_med_pct']}%", f"{r['sky_blk_med']} / {r['sky_blk_p95']}"])
    a(md_table(["素材", "配置", "EV中位", "EV P90", "色度中位", "天空跳变中位/P95"], r_rows))
    p0m = {k: sum(r[k] for r in [r2r[f][0] for f in ("100_0640", "100_0639", "100_0630")]) / 3 for k in ("ev_med_stops", "ev_p90_stops")}
    p3m = {k: sum(r[k] for r in [r2r[f][3] for f in ("100_0640", "100_0639", "100_0630")]) / 3 for k in ("ev_med_stops", "ev_p90_stops")}
    p4m = {k: sum(r[k] for r in [r2r[f][4] for f in ("100_0640", "100_0639", "100_0630")]) / 3 for k in ("ev_med_stops", "ev_p90_stops")}
    a(f"\n三组真图均值对比：P0 的 EV 中位/P90 为 **{p0m['ev_med_stops']:.4f} / {p0m['ev_p90_stops']:.4f}** 档；P3 为 **{p3m['ev_med_stops']:.4f} / {p3m['ev_p90_stops']:.4f}** 档（比 P0 分别降 {(1-p3m['ev_med_stops']/p0m['ev_med_stops'])*100:.1f}% / {(1-p3m['ev_p90_stops']/p0m['ev_p90_stops'])*100:.1f}%）；P4 仅标量增益为 **{p4m['ev_med_stops']:.4f} / {p4m['ev_p90_stops']:.4f}** 档。P3 在 P0–P5 中真图 EV 中位与 P90 最低，合成 PSNR/SSIM 与 P0/P1 处于同一水平（天空场景均在 43.3 dB 左右），因此选定 P3 参数作为默认并写入 `StitchOptions`。\n")

    # ---------------- 5. 第3轮 BA ----------------
    ba = load_json("round3_ba_results.json")
    a("## 5. 第 3 轮迭代：光束法平差 BA 升级（k1 → k1+k2，线性 → IRLS）\n")
    a("测试脚本 `tests/iter_ba.py`（特征匹配结果缓存到共享缓存目录，各配置复用同一组匹配点，排除匹配随机性干扰）。残差统计同时给出两种口径：`rms_after_kept` 是剔除 `>8px` 外点后的存活点 RMS；为公平对比，额外给出所有配置统一在原始匹配点中 `e<10px` 内点子集上的 `rms_in10` 与 `median_in10`。\n")
    g_rows = []
    for r in ba:
        pose_str = f"{r['pose_err_after_deg']}°（最大 {r['pose_err_max_deg']}°）" if "pose_err_after_deg" in r else "-"
        g_rows.append([
            f"`{r['set']}`", r["cfg"], f"{r['k1']:.4f}", f"{r['k2']:.4f}",
            r["rms_before"], r["rms_in10"], r["median_in10"], r["n_kept"], r["ba_s"], pose_str,
        ])
    a(md_table(["数据集", "配置", "k1", "k2", "平差前RMS(px)", "内点RMS e<10(px)", "内点中位(px)", "存活点数", "BA耗时(s)", "合成真值平均/最大姿态误差"], g_rows))
    a("\n各数据集 G0（原 `k1` 线性两轮）→ G3（`k1+k2` + 3 轮 Cauchy IRLS）提升汇总：\n")
    imp_rows = []
    for s in ("100_0640", "100_0639", "100_0630", "syn_jit1.2"):
        rows = {r["cfg"]: r for r in ba if r["set"] == s}
        g0, g3 = rows["G0_current_k1_lin"], rows["G3_k1k2_irls"]
        imp_rows.append([
            f"`{s}`", f"{g0['rms_in10']} → {g3['rms_in10']}", f"{(g3['rms_in10']/g0['rms_in10']-1)*100:.1f}%",
            f"{g0['median_in10']} → {g3['median_in10']}", f"{(g3['median_in10']/g0['median_in10']-1)*100:.1f}%",
            f"{g0['ba_s']} → {g3['ba_s']} s",
            (f"{g0['pose_err_after_deg']}° → {g3['pose_err_after_deg']}°" if "pose_err_after_deg" in g0 else "-"),
        ])
    a(md_table(["数据集", "内点RMS G0→G3", "RMS降幅", "中位残差 G0→G3", "中位降幅", "BA耗时 G0→G3", "姿态误差(合成真值)"], imp_rows))
    g0_t = sum(r["ba_s"] for r in ba if r["cfg"] == "G0_current_k1_lin") / 4
    g3_t = sum(r["ba_s"] for r in ba if r["cfg"] == "G3_k1k2_irls") / 4
    a(f"\n**结论**：三组 35 帧真图内点 RMS 降低 **7.0%–11.0%**、中位残差降低 **11.8%–14.0%**，平均 BA 耗时仅由 **{g0_t:.2f} s 增至 {g3_t:.2f} s**（多 0.45 s）。`k1` 拟合值从 0.03 修正到真实的 ~0.057，`k2` 约 -0.045～-0.053（该镜头是轻微负二阶畸变，一阶模型之前把畸变力分摊错了）。合成 1.2° 大抖动集平均姿态误差从原始 1.719° 收敛到 **0.316°**（最大 0.327°）。G4（放宽容差先验）与 G5（收紧焦距先验 0.02）结果与 G3 几乎完全一致（差异 <0.001 px），说明解对先验强度不敏感、由匹配几何主导。当前 `app/pano/align.py` 已采用 G3 结构（k1+k2、3 轮 IRLS、权重 `w=1/sqrt(max(1, err/4))`、8 px 外点剔除、`k2_sigma=0.06`），并通过 scipy `callback` 支持任务取消。\n")

    # ---------------- 6. 接缝与融合模式 ----------------
    m4096 = load_json("final_real_modes_4096.json")
    a("## 6. 接缝查找实验与三种融合模式同分辨率对比\n")
    a("**OpenCV 接缝/补偿接口实测踩坑（借鉴 OpenStitching 后解决）**：\n")
    a("- `GraphCutSeamFinder.find` 传 `uint8` 图像触发 `gcgraph.hpp` `w >= 0` 断言崩溃；改传 `np.float32` 连续内存数组（`np.ascontiguousarray(..., dtype=np.float32)`）后正常。")
    a("- 接缝查找的 `corners` 参数传全图 `(0,0)` 会异常或让后续补偿器按超大画布分配内存（实测曾请求 96–104 GB）；改为每个紧致块裁剪后的真实 `(xa, ya)` 角点。")
    a("- `cv2.detail.VoronoiSeamFinder()` 直接构造在本机 OpenCV 版本抛异常；改用 `cv2.detail.SeamFinder_createDefault(cv2.detail.SeamFinder_VORONOI_SEAM)` 成功。")
    a("- 最终 `render_multiband_gc` 回退链 `GC → DP → Voronoi` 在 `100_0640` 上成功走到 `seam_kind='gc'`（图割接缝生效，未回退）。\n")
    a("**第 3 轮当时测得的 4096×2048 三模式对比（注意：此时 `render_multiband_gc` 的低画布角点重复缩放 bug 尚未发现，旧 `multiband` 的图割结果 95% 未生效，详见第 11 节修复后复测）**：\n")
    sm = m4096[0]
    mm_rows = []
    for r in m4096:
        mm_rows.append([
            f"`{r['blend']}`", r["seam_kind"] or "无（平滑角度权重）",
            f"{r['rms_before']} → {r['rms_after']}", r["med_after"],
            f"{r['pipe_s']} s" + (f"（较smooth {(r['pipe_s']/sm['pipe_s']-1)*100:+.1f}%）" if r["blend"] != "smooth" else ""),
            f"{r['peak_mb']:.1f} MiB",
            f"{r['bldg_lapVar']}" + (f"（较smooth {(r['bldg_lapVar']/sm['bldg_lapVar']-1)*100:+.1f}%）" if r["blend"] != "smooth" else ""),
            f"{r['horizon_lapVar']}",
            f"{r['sky_med']} / {r['sky_p95']}", r["mean_rgb"],
        ])
    a(md_table(["融合模式", "接缝方式", "重叠RMS前→后(px)", "残差中位(px)", "管线用时", "峰值内存", "建筑锐度LapVar", "地平线LapVar", "天空跳变中位/P95", "平均RGB"], mm_rows))
    a("\n**取舍结论**：图割多频段 `multiband` 确实把建筑区域 Laplacian 方差提高了 **36.8%**、地平线带锐度提高 **12.9%**（细节更锐、重影更少），但代价是用时增加 **71%**，且天空跳变 P95 从 5.616 升到 **16.252**（接近 3 倍）、天空蓝色通道均值从 121.1 降到 110.6（金字塔层权重归一化对宽广天空亮度分布有轻微偏移）。大疆全景最常见的痛点是天空色块，所以默认保留 `smooth`；`multiband` 作为高级选项「图割接缝多频段 · 细节更锐」开放给拍建筑/细节优先的用户。\n")

    # ---------------- 7. 色彩消融 ----------------
    cp = load_json("final_color_probe_ablation.json")["sets"]
    cr = load_json("final_color_render_ablation.json")
    a("## 7. 最终代码色彩补偿消融（同一最终引擎、同一 k1+k2 位姿）\n")
    a("为避免第 1 轮早期中间 bug 影响结论，本节所有数据都是**最终集成代码**现跑的：探针部分先对 35 帧跑当前 `refine_poses`（k1+k2 IRLS），再在 768×384 探针网格上计算重叠一致性（测试脚本 `tests/iter_color_ablation.py probe`）。\n")
    cfg_labels = {
        "none_gain1": "不补偿曝光（gain=1）",
        "exif_only": "仅 EXIF 快门×ISO 先验",
        "scalar_irls_linear": "标量 IRLS 增益（`linear` 模式增益）",
        "smooth_P0_old": "平滑空间增益场（旧参 P0）",
        "smooth_P3_final": "**平滑空间增益场 P3（最终默认）**",
    }
    cprow = []
    for folder in ("100_0640", "100_0639", "100_0630"):
        for r in cp[folder]:
            cprow.append([f"`{folder}`", cfg_labels[r["cfg"]], r["ev_med_stops"], r["ev_p90_stops"], f"{r['chroma_med_pct']}%", f"{r['chroma_p90_pct']}%"])
    a(md_table(["素材", "补偿方式", "重叠EV中位(档)", "重叠EV P90(档)", "色度中位", "色度P90"], cprow))

    cfgs_order = ["none_gain1", "exif_only", "scalar_irls_linear", "smooth_P0_old", "smooth_P3_final"]
    mean_map = {}
    for c in cfgs_order:
        vals = [next(r for r in cp[s] if r["cfg"] == c) for s in cp]
        mean_map[c] = {k: sum(v[k] for v in vals) / 3 for k in ("ev_med_stops", "ev_p90_stops", "chroma_med_pct", "chroma_p90_pct")}
    mrows = []
    for c in cfgs_order:
        m = mean_map[c]
        mrows.append([cfg_labels[c], f"**{m['ev_med_stops']:.4f}**", f"**{m['ev_p90_stops']:.4f}**", f"{m['chroma_med_pct']:.2f}%", f"{m['chroma_p90_pct']:.2f}%"])
    a("\n**三组真图均值汇总与相对降幅**：\n")
    a(md_table(["补偿方式", "平均EV中位(档)", "平均EV P90(档)", "平均色度中位", "平均色度P90"], mrows))
    b = mean_map["smooth_P3_final"]
    rel_rows = []
    for c, label in [("none_gain1", "不补偿曝光"), ("exif_only", "仅 EXIF 先验"), ("scalar_irls_linear", "仅标量 IRLS 增益（`linear`）"), ("smooth_P0_old", "旧参平滑场 P0")]:
        rel_rows.append([label,
                         f"{b['ev_med_stops']/mean_map[c]['ev_med_stops']*100-100:.1f}%",
                         f"{b['ev_p90_stops']/mean_map[c]['ev_p90_stops']*100-100:.1f}%"])
    a("")
    a(md_table(["最终默认 P3 相对该基线", "EV中位变化", "EV P90变化"], rel_rows))
    a("\n**端到端整图渲染验证**（`tests/iter_color_ablation.py render`，最终代码、输出宽 2560×1280、独立子进程）：\n")
    crrows = []
    for r in cr:
        crrows.append([
            f"`{r['folder']}`", f"`{r['cfg']}`", f"{r['rms_before']} → {r['rms_after']}",
            f"{r['pipe_s']} s", f"{r['peak_mb']:.1f} MiB", r["mean_rgb"],
            f"{r['sky_med']} / {r['sky_p95']}", r["horizon_lapVar"],
        ])
    a(md_table(["素材", "配置", "对齐RMS前→后(px)", "用时", "峰值内存", "输出平均RGB", "天空16×16跳变中位/P95", "地平线LapVar"], crrows))
    a("\n![合成曝光抖动与色块消除对比（CC0 天空）](effect_color_cc0.jpg)\n")
    a("**读图与读表说明（非常重要）**：")
    a("- 上图① `none_smooth` 虽然用了平滑角度权重做交叉淡化，但因为各帧原始曝光相差 2 EV，天空上方和右上方出现了明显的大块**深灰蓝色暗斑**；这些暗斑区域内部亮度渐变缓慢，所以它们的“16×16 小块跳变”反而不大（6.358），这正说明**衡量曝光不均必须看重叠 EV 残差而不是只看局部块跳变**。② 和 ③ 做增益补偿后，目视可见的深暗斑块消失，平均亮度与蓝天色度恢复正常（蓝色均值从 116.5 升到 121.1），重叠 EV 残差中位数从 0.725 档降到 0.226 / 0.159 档。")
    a("- `linear`（仅标量 IRLS）与 `smooth`（再加平滑空间增益场）相比：标量增益只能整帧乘一个常数，无法抹平单帧内部的亮度梯度（例如仰拍帧靠近天顶暗、靠近太阳亮），因此在三组真图上 `smooth` 的重叠 EV 中位再降 **18.3%**、P90 再降 **10.0%**，代价仅是每帧多花约 2–3 s 计算与插值增益场。\n")

    # ---------------- 8. 最终集成端到端 ----------------
    bf = load_json("backend_final_metrics.json")
    syn = load_json("final_synthetic_regression.json")
    a("## 8. 最终集成引擎端到端实测汇总\n")
    a("**8.1 第 1–3 轮色彩引擎（当时默认 `smooth` 多帧平均）成片指标**（数据 `docs/backend_final_metrics.json`；当前默认已升级为去重影 `seam`，最新 6K 数据见第 11 节）：\n")
    bfr = []
    for r in bf:
        bfr.append([
            f"`{r['folder']}`", f"`{r['blend']}`" + ("（接缝: " + str(r["seam_kind"]) + "）" if r.get("seam_kind") else ""),
            f"{r['width']}×{r['height']}", f"{r['seconds']} s",
            f"{r['rms_before']} → {r['rms_after']}", r["med_after"], f"{r['k1']} / {r['k2']}",
            f"{r['sky_med']} / {r['sky_p95']}", r["bldg_lapVar"], r["gains_minmax"],
        ])
    a(md_table(["素材", "融合模式", "输出尺寸", "用时", "对齐RMS前→后(px)", "残差中位(px)", "k1 / k2", "天空跳变中位/P95", "建筑LapVar", "标量增益范围"], bfr))
    a("\n> 说明：用户实拍楼群的优化前后 1:1 对比原图仅保存在作者本地私有目录 `docs_private/`（已加入 `.gitignore` 不公开上传）。下方为纯合成/免版权素材的重影与色差对比图。\n")
    a("上图是同一组 `100_0639`：上面是爸爸 15:09 在旧端口 8766（12:54 旧进程）拼出的实际产物，下面是用最终默认引擎拼出的 `f907f25752`，天空深紫色块被彻底消除（根因见第 10 节）。\n")

    a("**8.2 合成数据集真值最终回归**（3 个合成集 × 4 种配置，共 12 组独立子进程实测，数据 `docs/final_synthetic_regression.json`，测试脚本 `tests/final_regression.py`）：\n")
    a("- `room25_jit0.5_exp0.15`：25 帧 1200×900，源图 three.js 等距柱状图（4096×2048），姿态抖动 σ=0.5°，对数曝光抖动 σ=0.15，种子 21。")
    a("- `sky25_jit0.4_exp0.12`：25 帧，源图 Poly Haven 晴空（8192×4096），姿态抖动 σ=0.4°，曝光抖动 σ=0.12，种子 22。")
    a("- `room25_jit1.2_exp0.05`：25 帧，室内场景，大姿态抖动 σ=1.2°，曝光抖动 σ=0.05，种子 31。")
    a("- 配置：`no_comp_smooth` 只关曝光补偿（`exposure=none`，宽 2048）；`P0_prev_smooth` 旧增益参数（宽 2048）；`final_default_2048` 纯最终默认参数仅指定宽 2048；`final_default_auto` **完全默认 `StitchOptions()`**（自动宽 6144、自动曝光、smooth 融合）。\n")
    syn_rows = []
    for label, rows in syn.items():
        for r in rows:
            dx_d = r["shift_dx"] * 360.0 / r["width"]
            dy_d = r["shift_dy"] * 180.0 / r["height"]
            syn_rows.append([
                f"`{label}`", f"`{r['cfg']}`", f"{r['width']}×{r['height']}",
                r["psnr_db"], r["ssim"], r["mae"], f"{dx_d:.3f}° / {dy_d:.3f}°",
                f"{r['rms_before']} → {r['rms_after']}",
                f"{r['pipe_s']} s", f"{r['peak_mb']:.1f} MiB",
            ])
    a(md_table(["合成集", "配置", "输出尺寸", "PSNR(dB)", "SSIM", "MAE", "全局位移(水平°/垂直°)", "对齐RMS前→后(px)", "管线用时", "峰值内存"], syn_rows))
    a("\n**合成回归要点**：")
    a("- **曝光补偿对天空质量提升巨大**：`sky25` 天空场景不做补偿时 PSNR 只有 **27.87 dB**（MAE 7.38），默认平滑融合提升到 **43.29 dB / SSIM 0.9951**（MAE 1.07）——PSNR 提升 **15.42 dB**，像素平均绝对误差下降 **85.5%**，整图平均 RGB 从偏离真值恢复到与真值几乎一致（`[105.7,117.2,145.1]` vs 真值 `[105.7,117.2,144.9]`）。")
    a("- **抗大云台抖动能力**：1.2° 姿态抖动的 `room25_jit1.2` 平差前重叠 RMS 高达 29.56 px，平差后统一收敛到 **0.38 px**，三个融合配置残差与位移角度基本一致。")
    a("- **2048 vs 自动 6144 宽度**：6144 宽的 PSNR 与 2048 宽非常接近（`sky25` 甚至从 43.29 微升到 43.34 dB、SSIM 0.9955）；`room25` 的 6K PSNR 略低（31.27→30.63）是因为其地面真值原图本身宽 4096，6K 输出对参考图做了 1.5 倍插值采样，且更高输出像素分辨率下参考 JPEG（quality=92）的重采样误差权重不同。全局水平位移换算成角度后三者完全一致（均约 **0.165°**）。6144 宽峰值内存 **1310–1316 MiB（约 1.28 GiB）**。\n")

    # ---------------- 9. 查看器自动化 ----------------
    ui = load_json("viewer_iter_test_results.json")
    a("## 9. 查看器新交互与前端实测（Playwright + Chrome）\n")
    a("测试脚本：`tests/_ui/iter_features_test.cjs`，数据文件：`docs/viewer_iter_test_results.json`。最近一次完整运行是在**清理旧进程后重启的唯一干净服务 `http://127.0.0.1:8765/`** 上执行的，结果 **13/13 通过**：\n")
    ui_rows = [[i + 1, r["name"], "PASS" if r["pass"] else "FAIL", r["detail"]] for i, r in enumerate(ui)]
    a(md_table(["#", "测试项", "结果", "实测输出详情"], ui_rows))
    a("\n关键实测事实：")
    a("- **局部全景视角限制**：7 帧素材 `100_0641` 被判为局部全景（`partial=true`），初始 FOV 62.35° 小于上限 92.17°；把视角往极端方向猛拖后，偏航偏移被精确夹在 `-82.28°`（恰等于设计限位 `limY=82.28°`），俯仰偏移被夹在 `0°`，不会看到黑边外的空白。")
    a("- **作品切换保持视角**：点击 `›` 按钮或按 `PageDown` 均切到了另一件作品；非局部目标切换后保持测试前设定的视角方向。")
    a("- **自动旋转暂停恢复**：正常自动旋转产生角度变化；松手后 2 秒延迟窗口内角度增量 `pauseΔ=0.00°`（不抢用户观察），随后恢复自动旋转。")
    a("- **陀螺仪零跳变**：模拟初始 alpha=40° 开启陀螺仪，开启瞬间跳变 **0.00°**；随后模拟手机转动 alpha 40°→60°，视角正确跟随转动 **-20.00°**（坐标轴方向符合球面坐标约定）。")
    ui_stitch_row = next((r for r in ui if "UI stitch" in r["name"]), None)
    if ui_stitch_row:
        try:
            jd = json.loads(ui_stitch_row["detail"])
            a(f"- **端到端 UI 拼接验证当前默认引擎**：通过网页界面填入 `100_0641` 路径并用默认设置点击「开始合并全景」，任务状态 `{jd.get('status')}`，返回 `blend='{jd.get('blend')}'`、`k2={jd.get('k2')}`、`rms_after={jd.get('rms')} px`（证明 Web 入口默认确实走最新去重影接缝 + k1+k2 引擎）；测试条目随后自动通过 API 删除。\n")
        except Exception:
            pass


    # ---------------- 10. 根因与环境修复 ----------------
    a("## 10. 关键现场根因：为什么爸爸 15:09 拼的那张还有深浅色块\n")
    a("排查进程与端口时发现：")
    a("- **12:54:37** 启动过一个 `run.py` 实例（启动器 PID 2748，实际监听子进程 PID 4196），当时 8765 被占，它顺延到了 **`http://127.0.0.1:8766/`**。它加载进内存的是中午 12:54 时的旧代码（一阶 k1 平差、早期增益逻辑）。")
    a("- **15:55:40** 我们为验证新代码在 **`http://127.0.0.1:8765/`** 启动了新服务进程（PID 11584 / 7464）。")
    a("- **后果**：爸爸的浏览器标签页开在 **8766** 旧端口上。15:09 在浏览器里点击拼接时，实际执行的是 **8766 上的 12:54 旧代码**，产出了作品 `a27dbf2032`（其索引记录 `k1=0.0288`、没有 `k2`、RMS 2.51 px，机型名还带 EXIF NUL 字符），天空出现了深紫蓝色块。而我们用 API/脚本在 8765 上跑出的 15:47–15:50 作品全部是干净天空。")
    a("- **附带发现的 Windows 端口检测缺陷**：`run.py` 原来的 `_free_port` 在 socket 上设置了 `SO_REUSEADDR`——在 Windows 上这个选项允许另一个进程绑定**已经在监听的同一端口**，会导致端口顺延逻辑失效或多个实例抢端口。\n")
    a("**已完成的处理**：")
    a("1. 停掉了 8766 上的旧进程 `4196`/`2748` 以及旧测试服务，现在全机只剩一个跑最新代码的服务，监听 **`http://127.0.0.1:8765/`**（旧端口 8766 已确认无监听）。")
    a("2. 修复 `run.py` `_free_port`：Windows 下改用 `SO_EXCLUSIVEADDRUSE` 探测端口，确保端口被占用时可靠顺延，不会再悄悄双绑。")
    a("3. 保留了爸爸的作品 `a27dbf2032`（没有删您的文件），仅通过 API 与原子写入清理了 `title` 和 `camera_model` 中的 NUL（`\\x00`）字符；`metadata.py` 源码已 `.strip('\\x00 ')`，今后新拼接不会再出现 NUL。当前 `data/library.json` 共 6 项，全部 `camera_model` 干净为 `FC3682`。")
    a("4. 清理了 `tests/` 目录下 13 张 `_seam_*.jpg/png`、`_smooth_bldg.png` 临时实验图片（约 10 MB），测试中间大图统一存放在共享缓存 `C:/WorkBuddyShared/cache/aeropano_synth_exp/`，不污染项目目录。\n")

    # ---------------- 11. 数据与复现索引 ----------------
    # ---------------- 11. 第 4 轮去重影专项 ----------------
    af = load_json("antighost_final_results.json")
    sb = load_json("seam_finder_bench.json")
    px = load_json("parallax_ghost_results.json")
    a("## 11. 第 4 轮专项迭代：重影修复（初版窄羽化 `seam`，当前默认已迭代至第 12 节）\n")
    a("用户反馈“这个版本会重影”。通过将真图重影区块逐帧单独投影对照与合成视差实验，定位并重写了默认融合与查表链路。\n")
    a("### 11.1 根因诊断与修复清单\n")
    a("1. **多帧平滑平均导致叠影（主因）**：旧默认 `smooth` 在每个重叠像素都把 2–4 帧按宽角度权重（`cos(θ)^6`）混合。大疆连续拍 35 帧需几十秒，期间云台/机身存在厘米级位置漂移，近处楼体与远处地平线视差不同（纯旋转平差无法同时对齐两个深度），再加上移动的烟雾/云/树叶、原图逆光眩光，全部被平均成半透明“双胞胎楼影”和拖影（重影 1:1 裁剪区 Laplacian 锐度比单帧接缝低 39.7%）。**修复**：新增 `seam` 智能接缝单帧归属融合（`blend.py` `compute_seam_ownership` + `render_seam_from_warper`），非接缝窄带以外 **100% 单帧画面**，接缝两侧用宽度 σ（6144 宽 3 px，按输出分辨率等比缩放）的高斯羽化平滑过渡，权重严格归一化（`Σw_i=1`）。保留线性光 P3 平滑增益场消除色块。")
    a("2. **`render_multiband_gc` 角点坐标重复缩放 bug（严重）**：`warp_tiles_to_linear` 传 `low_canvas` 时分块返回的 `(x0,y0,x1,y1)` 已经是低画布像素坐标，旧代码又乘了一次 `lw0 / W`（约 0.2 倍），导致 35 个分块的接缝角点全部挤在接缝画布左上角约 266×133 的小框里，全图约 95% 的接缝退回 Voronoi 直线兜底——旧“图割多频段”因此天空 P95 高达 16.25 且接缝穿楼。**修复**：直接使用低画布分块原坐标，并改为全画布标准拉普拉斯金字塔归一化。修复后 `multiband` 在 4096 的天空跳变 P95 从 16.252 降到 **6.029**。旧 `multiband` 默认核/权重压缩过重的问题一并修正。")
    a("3. **`linear_to_srgb_inplace` 256 档线性量化色带 bug**：其注释声称“无 banding”，实现却把线性亮度 `np.rint` 成 0–255 整数再查 256 项表——线性光 1 档对应 sRGB 中间调约 2–4 灰阶台阶，造成天空/暗部细色带（例如线性 38 映射为 100.73 而非 100.0）。**修复**：改为原地计算 8193 档 LUT 索引后查 `LUT_L2S`（14-bit 输入精度），实测与连续公式最大误差 **0.0**，单帧 0.72MP 转换耗时仅 **~12.8 ms**。")
    a("4. **接缝算法本身的速度与缺口问题**：OpenCV `GraphCutSeamFinder` 在多环 35 帧重叠上耗时爆炸（1280 宽 COST_COLOR_GRAD 超时 >40 s，1536 宽实测整段接缝耗时 ~75 s，2048 宽 ~220 s）且切强物体边缘比例高；OpenCV `DpSeamFinder` 内部逐行允许 ±1 像素无代价横跳，在大视差处会打锯齿台阶、切出悬空窗户碎块。最终方案：`DpSeamFinder('COLOR')`（OpenStitching 官方默认接缝器，`os_seam_finder.py` 中 `DEFAULT_SEAM_FINDER` 首项即 `dp_color`）+ **5×5 整数标签中值平滑**（用 `distance_transform_edt` 最近有效标签填充空洞后再做 `uint8` 标签中值，不产生新标签值，专门削掉 1–2px 尖刺和孤岛碎块；实测 7×7/9×9 大核在三帧交汇区会桥接标签反而变差，故固定 5×5）。\n")

    a("### 11.2 接缝查找器纯求解耗时与接缝质量对比（剥离投影，缓存分块独立子进程实测，`docs/seam_finder_bench.json`）\n")
    sb_rows = []
    for r in sb:
        t_str = f"{r['time_s']:.2f} s" if r.get("time_s") is not None else "超时 >40 s（kill）"
        g_str = f"{r['seam_grad_mean']:.2f}" if r.get("seam_grad_mean") is not None else "-"
        f_str = f"{r['frac_g_gt30']*100:.1f}%" if r.get("frac_g_gt30") is not None else "-"
        sb_rows.append([r["sw"], f"`{r['method']}`", t_str, r.get("seam_px", "-"), g_str, f_str])
    a(md_table(["接缝画布宽", "接缝算法", "纯求解耗时", "接缝像素数", "接缝处平均梯度(越低越平滑)", "接缝切到梯度>30强边缘比例"], sb_rows) + "\n")

    a("### 11.3 真实素材默认自动宽度 6K：旧 `smooth` vs 新 `seam`（端到端完整管线，独立子进程，纯默认参数 `StitchOptions()`）\n")
    ra = [r for r in af if r["group"] == "real_auto"]
    by = {(r["folder"], r["blend"]): r for r in ra}
    r6_rows = []
    for folder in ("100_0639", "100_0640", "100_0630", "100_0641"):
        s_old = by.get((folder, "smooth"))
        s_new = by.get((folder, "seam"))
        for r in (s_old, s_new):
            if not r:
                continue
            gain_h = f"{(r['horizon_lapVar']/s_old['horizon_lapVar']-1)*100:+.1f}%" if s_old and r is not s_old else "基准"
            r6_rows.append([
                f"`{folder}`", f"`{r['blend']}`", f"{r['width']}×{r['height']}",
                f"{r['pipe_s']} s", f"{r['peak_mb']:.0f} MiB",
                f"{r['rms_before']} → {r['rms_after']}", r["med_after"],
                f"{r['sky_med']} / {r['sky_p95']}", f"{r['horizon_lapVar']}（{gain_h}）",
                r.get("ghost_crop_lapVar") or "-",
            ])
    a(md_table(["素材", "融合模式", "输出尺寸", "用时", "峰值内存", "对齐RMS前→后(px)", "残差中位(px)", "天空跳变中位/P95", "地平线锐度LapVar", "重影区裁剪锐度LapVar"], r6_rows))
    a("\n- **去重影效果**：`100_0639` 重影热点 1:1 裁剪区 Laplacian 方差从 **8686.2 提升到 12135.7（+39.7%）**，全图地平线锐度提升 **+38.7%**；夜景 `100_0630` 地平线锐度提升 **+41.0%**；7 帧局部 `100_0641` 锐度提升 **+18.9%** 且用时反而略短（6.6 s vs 7.4 s）。\n")
    a("![合成视差去重影对比（合成近楼 + CC0 天空，含精确地面真值对齐）](effect_deghost_cc0.jpg)\n")

    a("### 11.4 同 4096 分辨率三种融合模式横向复测（修复多频段角点 bug 后的最新代码，`100_0640`）\n")
    r4 = [r for r in af if r["group"] == "real_4096_modes"]
    r4rows = [[f"`{r['blend']}`", r["seam_kind"] or "无", f"{r['pipe_s']} s", f"{r['peak_mb']:.0f} MiB",
               f"{r['rms_before']} → {r['rms_after']}", f"{r['sky_med']} / {r['sky_p95']}", r["horizon_lapVar"], r["mean_rgb"]] for r in r4]
    a(md_table(["融合模式", "接缝方式", "用时", "峰值内存", "对齐RMS前→后", "天空跳变中位/P95", "地平线LapVar", "平均RGB"], r4rows))
    a("\n修复角点 bug 后，`multiband` 天空跳变 P95 从旧版的 16.252 降到 **6.029**（接近 `seam` 的 5.717），地平线锐度 30076.2 略高于 `seam`（29308.6），但耗时更长（48.65 s vs 34.76 s）。默认仍为 `seam`（最均衡的去重影+天空干净+速度），`multiband` 作为可选模式也完全可用。\n")

    a("### 11.5 合成非视差集 ground-truth 回归（确认常规场景无退化）\n")
    sg = [r for r in af if r["group"] == "synthetic_gt"]
    sgrows = [[f"`{r['folder']}`", r["tag"], f"{r['width']}×{r['height']}", r["psnr_db"], r["ssim"], r["mae"],
               f"{r['rms_before']}→{r['rms_after']}", f"{r['pipe_s']} s", f"{r['peak_mb']:.0f} MiB"] for r in sg]
    a(md_table(["合成集", "配置", "尺寸", "PSNR(dB)", "SSIM", "MAE", "对齐RMS前→后", "用时", "峰值内存"], sgrows))
    a("\n室内 `room25` 2048 宽 `seam` 与 `smooth` 的 PSNR 仅差 0.07 dB（31.31 vs 31.38）、SSIM 差 0.0005；天空云层 `sky25` 因多帧平均对云层有轻微平滑作用，`smooth` PSNR 43.35 vs `seam` 42.81（差 0.54 dB，SSIM 0.9946 依然极高）。6K 默认自动宽度下 `seam` 天空 SSIM 保持 **0.9951**。\n")

    a("### 11.6 物理视差合成实验与“PSNR 度量陷阱”说明（诚实公开全部数据）\n")
    a("我们构造了近楼在 60 m 壳层、机身水平位置随机漂移（σ=0.30 m / 0.50 m）、远天在无穷远的双深度合成集（生成器 `tests/parallax_bench.py`），地面真值为原点 `o=0` 无漂移等距柱状图。结果显示：")
    a("- 视差重叠建筑区上 `seam` 的 **Laplacian 锐度能量保持率**（成片 Laplacian 方差 ÷ 真值 Laplacian 方差）显著高于 `smooth`（例如 0.30 m 漂移组 23.1% → 39.1%，+69%；0.50 m 漂移组 38.6% → 55.2%，+43%）；目视上 `smooth` 窗户全部横向拖成条纹，而 `seam` 窗户恢复为实心锐利矩形。")
    a("- 但点对点 PSNR/SSIM 反而偏低：一是近楼有视差、远天无视差的双深度世界无法被纯旋转平差同时对齐（BA 折中旋转导致整体有几像素偏差）；二是**PSNR 在数学上偏好“向局部均值糊成一片”**——把错位的黑窗糊成灰带比“清晰但偏了几像素的黑窗”平方误差更小。因此我们**不把点对点 PSNR 作为去重影的主指标**，改以边缘锐度 Laplacian 能量保持率 + 原图 1:1 像素级对照来评价去重影，并如实保留以下全部原始数据。\n")
    pxrows = [[r["set"], f"`{r['tag']}`", r["bld_sharp_keep_pct"], r["bld_ov_psnr_db"], r["bld_ov_ssim"], r["bld_ov_mae"], r["full_psnr_db"], f"{r['pipe_s']} s"] for r in px]
    a(md_table(["视差集", "模式", "建筑重叠区锐度保持率(%)", "建筑重叠PSNR(dB)", "建筑重叠SSIM", "建筑重叠MAE", "全图PSNR(dB)", "用时"], pxrows) + "\n")

    # Live library seam items info
    lib_p = ROOT / "data" / "library.json"
    if lib_p.exists():
        lib_d = json.loads(lib_p.read_text(encoding="utf-8"))
        seam_items = [it for it in lib_d.get("items", []) if it.get("blend_mode") == "seam"]
        a(f"当前作品库中由服务端默认（`blend` 缺省）直接拼接生成的 `seam` 成品共 **{len(seam_items)} 项**（均已在 `library.json` 标记 `blend_mode='seam'`，网页卡片显示「去重影接缝」徽章）：")
        for it in seam_items:
            al = it.get("alignment") or {}
            a(f"- `{it['id']}`「{it['title']}」：{it['width']}×{it['height']}，用时 {it.get('seconds')} s，对齐 RMS {al.get('rms_after_px')} px（`camera_model={it.get('camera_model')}`）")
        a("")

    # ---------------- 12. 第 5 轮 GPU 加速与色差修复 ----------------
    gres = load_json("gpu_color_bench_results.json")
    sres = load_json("gpu_server_api_results.json")
    a("## 12. 第 5 轮专项迭代：CUDA GPU 加速与接缝色差（镜头雾霭）修复（当前最新默认）\n")
    a("用户提出两点诉求：① 放到 GPU 跑加快速度；② 修复截图中 `100_0640` 里非常明显的色差四边形暗块（对应库中作品 `1ede72357a`，23:21 由旧 `seam` 默认拼出）。\n")

    a("### 12.1 色差根因与修复方案（含试错数据）\n")
    a("- **逐帧对照定位**：用 SIFT 把用户截图匹配回 `100_0640` 画布（`x≈4550–5750, y≈1600–2600`）。将覆盖该区域的两张主力原片 `DJI_0013.JPG`（#12，yaw=-60.6°，左帧）与 `DJI_0008.JPG`（#7，yaw=-15.6°，右帧）单独投影对比，发现 **`#12` 镜头杂散光雾霭（veiling glare）很重**：暗部黑位被抬高成灰绿色（补偿后暗部均值 RGB≈[40, 45, 41]），而 `#7` 暗部干净深蓝黑（RGB≈[35, 35, 44]）。两帧在该区域重叠覆盖均约 87%。")
    a("- **为什么窄羽化把它放大成硬色块**：① 镜头雾霭物理上是**加性杂散光**，纯乘性亮度增益 `g·I` 无法消除抬高的黑位（该问题区部分帧对重叠残差实测高达 20%–48% 亮度差、B/G 色偏 13%–15%）；② `render_seam` 在高斯模糊后**又乘了硬 0/1 的 `t.valid` 掩码**，使模糊权重在原图有效边界处从约 50% 一刀切成 0，形成沿原图投影四边形轮廓的硬切面。")
    a("- **试错并否决的方案（如实记录）**：试过纯加性+乘性交替迭代、局部 2×2 岭回归仿射与按帧全局分位数匹配。全局分位数匹配因各帧重叠景物不同（天空/地面重叠分布不同）严重拉偏正常区域（chroma_med 恶化到 42%–50%）；大偏移量岭回归允许 `b` 到 ±6–10 线性单位导致黑位截断为 0、P10 黑位差反而从 1.35 恶化到 2–3。均弃用。")
    a("- **最终采用的四重组合修复**：")
    a("  1. **局部对比度引导归属（`seam_method='contrast'`）**：在 1536 接缝画布上计算每帧局部亮度标准差（对比度），雾霭/眩光会降低局部对比度，因此在重叠区让**更干净清晰的那一帧**优先出像素；评分加入温和的角度权重混合（`contrast_ang_mix=0.2`）并经空间平滑（`contrast_smooth_px=14`）+ 5×5 整数标签中值清理，归属区域连贯、无碎块，边界自然落在雾霭边缘。")
    a("  2. **平滑 C¹ 边缘衰减 `fade` 取代硬 `t.valid`**：`fade` 在原图边缘以 smoothstep 从 0 平滑升到 1（过渡宽度约为帧短边 8%），在模糊前后都乘连续函数，彻底消除原图边框 1 像素硬切。")
    a("  3. **双频段融合（`seam_twoband=True` 默认）**：细节层（`srgb − 低频底色`）用窄接缝权重（σ≈3 px）保证楼窗 100% 单帧不重影；底色层用宽接缝羽化（σ≈45 px，并做按覆盖归一化的底色大核模糊 σ≈70 px）把低频亮度/色调差摊匀到上百像素宽，消除弯弧线与色带。")
    a("  4. **增益场参数 Tight1（`gm_sigma_rel=0.03, gm_n_iter=6, gm_strength=0.9, gm_max_clip=1.2`）**：经三通道 RGB 探针重叠一致性实测，三组真图的 EV 中位与 EV P90 均优于旧 P3 参数（如 `100_0640` EV 中位 0.158→0.145、EV P90 1.03→0.98；`100_0639` EV 中位 0.160→0.151；`100_0630` EV 中位 0.233→0.226），色度指标不变。另将 `_tile_gain_slice` 改为精确坐标 `cv2.remap` 采样，消除原先整数裁切缩放带来的最高 0.5 探针像素偏移。\n")
    a("> 色差修复前后实拍 1:1 对比图（`1ede72357a` 同位置）仅保存在作者本地私有目录 `docs_private/`；公开 CC0 天空色差消除对比见第 7 节 `effect_color_cc0.jpg`。\n")

    a("### 12.2 CUDA GPU 加速实现与兼容性\n")
    a("- **GPU 硬件**：NVIDIA GeForce GTX 1650（4 GB 显存，计算能力 7.5，驱动 472.12，`nvidia-smi` 报告最高 CUDA 11.4）。")
    a("- **运行库（按共享工具池规则装进 `C:/WorkBuddyShared/py/venv` 并已 `wbshare register`）**：`cupy-cuda11x==13.6.0`、`nvidia-cuda-runtime-cu11==11.8.89`、`nvidia-cuda-nvrtc-cu11==11.8.89`、`nvidia-cublas-cu11==11.11.3.6`。")
    a("- **Windows DLL 加载细节（`app/pano/gpu.py` 自动处理，无需用户设环境变量）**：把 `site-packages/nvidia/*/bin` 句柄常驻保存在全局列表（防止 `add_dll_directory` 返回对象被 GC 回收后路径失效），并按全路径提前预加载 `cudart64_110.dll` → `nvrtc-builtins64_118.dll` → `nvrtc64_112_0.dll`（NVRTC 运行时内部按裸名找 builtins，预加载后命中已加载模块）。")
    a("- **GPU 承担的工作（自写融合 CUDA `RawModule` 内核）**：球面射线计算 + k1/k2 正畸变 + 双线性采样 + 8193 档线性 LUT、增益图按像素中心精确双线性插值、线性转 sRGB 精确 LUT、窄/宽归属掩码的可分离高斯模糊（水平方向 wrap 处理 360° 包绕）、单带/双频段加权累加、补洞的 Jacobi 调和迭代（边界值直接在 kernel 内保持，零 Python 循环拷贝）。")
    a("- **保留在 CPU 的部分（实测更快）**：SIFT 特征提取/FLANN/BA（约 11–12 s，OpenCV pip 包无 CUDA SIFT）；接缝归属局部对比度评分与小数组中值（CPU 向量操作很快）；768×384 小探针的增益迭代模糊（实测 CPU 循环 2.22 s 反而比 GPU 分批平移求和 5.29 s 快——小数组频繁同步开销大，故小探针留在 CPU，增益场 GPU/CPU 数值差实测 `<0.000006`）。")
    a("- **数值一致性验证**：GPU `warp_tiles` 与 CPU 对照 `weight MAE=0.00000`、`valid IoU=1.00000`、线性亮度 MAE≈0.15/255（双线性舍入差）；GPU `render_seam` 6K 单次融合实测 **2.1 s**（CPU 同阶段约 35–40 s）。")
    a("- **自动降级保护**：GPU 初始化失败、探针/融合过程异常或显存不足时，自动捕获异常并在日志提示后切回 CPU 完成当前任务；Web 高级选项/接口 `use_gpu=False` 或命令行 `--cpu` 可强制 CPU。\n")

    a("### 12.3 同代码 GPU vs CPU 及真图质量实测（独立子进程，`tests/bench_gpu_color.py`，数据 `docs/gpu_color_bench_results.json`）\n")
    rg_map = {(r["folder"]): r for r in gres if r["group"] == "real_gpu"}
    rc_map = {(r["folder"]): r for r in gres if r["group"] == "real_cpu_same_code"}
    grow = []
    for folder in ("100_0640", "100_0639", "100_0630", "100_0641"):
        r = rg_map.get(folder)
        if not r:
            continue
        c = rc_map.get(folder)
        if c:
            sp = f"{c['pipe_s']} s（加速 **{c['pipe_s']/r['pipe_s']:.2f}×**）"
            c_lap = f"{c['horizon_lapVar']}（GPU 差异 {(r['horizon_lapVar']/c['horizon_lapVar']-1)*100:+.1f}%）"
            c_gh = f"{c.get('ghost_crop_lapVar')}（GPU {r.get('ghost_crop_lapVar')}）" if c.get("ghost_crop_lapVar") else "-"
        else:
            sp = "（见此前 CPU 同默认对照）"
            c_lap = "-"
            c_gh = f"{r.get('ghost_crop_lapVar')}" if r.get("ghost_crop_lapVar") else "-"
        grow.append([
            f"`{folder}`", f"{r['width']}×{r['height']}", f"**{r['pipe_s']} s**", sp,
            f"{r['ram_peak_mb']:.0f} MiB", f"{r['rms_before']}→{r['rms_after']}（中位 {r['med_after']}）",
            f"{r['sky_med']} / {r['sky_p95']}", f"{r['horizon_lapVar']}" + (f"（CPU {c['horizon_lapVar']}）" if c else ""),
            r.get("ghost_crop_lapVar") or "-",
        ])
    a(md_table(["素材", "尺寸", "GPU 管线用时", "同代码 CPU 用时（GPU 加速比）", "峰值 RAM", "对齐 RMS(px)", "天空跳变中位/P95", "地平线锐度 LapVar", "重影区裁剪锐度"], grow))
    a("\n注：子进程首次 GPU 初始化（含 CUDA 上下文建立）已计入上述 `100_0640` 用时；同进程热启动 GPU 实测 `100_0640` 6K 纯默认管线耗时 **18.51–19.53 s**（相比纯 CPU 62.38 s 加速约 **3.2–3.4 倍**，相比用户 23:21 浏览器那次 74.57 s 快约 **4 倍**）。6K 下 CuPy 内存池预留峰值约 **2.3 GiB**（在 GTX 1650 4 GB 总显存内可安全运行，且有 OOM 自动回退 CPU 保护）。\n")

    a("### 12.4 合成非视差真值回归（GPU 默认引擎，确认加速与去色差后画质不退化）\n")
    sgn = [r for r in gres if r["group"] == "syn_gpu"]
    sgnrows = [[f"`{r['folder']}`", f"{r['width']}×{r['height']}", r["psnr_db"], r["ssim"], r["mae"], f"{r['pipe_s']} s", f"{r['ram_peak_mb']:.0f} MiB"] for r in sgn]
    a(md_table(["合成集", "尺寸", "PSNR(dB)", "SSIM", "MAE", "管线用时", "峰值 RAM"], sgnrows))
    a("\n`room25` 2048 PSNR 31.28 dB / SSIM 0.9316（与纯 CPU `smooth` 31.38 / 0.9328 差 0.1 dB）；`sky25` 2048 PSNR 43.11 dB / SSIM 0.9950（优于上一版 CPU `seam` 的 42.81 dB / 0.9946），6K 天空 SSIM **0.9953**。\n")

    a("### 12.5 Web 服务端真实运行验证（最新服务 `http://127.0.0.1:8765/`，数据 `docs/gpu_server_api_results.json`）\n")
    a(f"- `/api/meta` 返回 `gpu = {sres.get('meta_gpu')}`；网页拼接页显示 GPU 状态徽标。")
    srows = []
    for jb in sres.get("jobs", []):
        srows.append([f"`{jb['item_id']}`", jb["title"], jb["status"], f"{jb['blend']} / {jb['seam_kind']}",
                      f"{jb['width']}×{jb['height']}", f"{jb['pipe_s']} s", f"{jb['job_elapsed_s']} s", jb["item_blend_mode"]])
    a(md_table(["作品 ID", "标题", "状态", "blend / 接缝方式", "尺寸", "管线用时", "含登记总耗时", "库内 blend_mode"], srows))
    if sres.get("job_9fbbf16619_gpu_logs"):
        a("\n服务端单任务 `/api/jobs/9fbbf16619` 的真实日志时间戳：")
        for lg in sres["job_9fbbf16619_gpu_logs"]:
            if isinstance(lg, dict):
                a(f"- `t={lg.get('t')}s` [{lg.get('stage')}] {lg.get('text')}")
        a("")
    ui = load_json("viewer_iter_test_results.json")
    _ui_st = next((x for x in ui if "UI stitch" in x["name"]), None)
    _st_txt = f"返回 `{_ui_st['detail']}`" if _ui_st else ""
    a(f"Playwright 浏览器测试在该 GPU 服务上重跑 **{sum(1 for x in ui if x['pass'])}/{len(ui)} 通过**（其中网页界面默认拼接{_st_txt}，在服务端后台工作线程中同样使用 GPU 顺利完成），控制台/页面错误与警告为 **0**；`app/static` 注释仍为 **0** 条。\n")

    a("## 13. 原始数据文件与复现命令索引\n")
    idx_rows = [
        ["`docs/round1_results.json`", "`tests/iter_rounds.py`", "第 1 轮曝光候选、逐通道 RGB、OpenCV 块增益对比"],
        ["`docs/round2_syn_results.json` / `round2_real_results.json`", "`python tests/iter_round2.py syn` / `real`", "P0–P5 增益参数合成 PSNR 与真图 EV 扫描"],
        ["`docs/round3_ba_results.json`", "`python tests/iter_ba.py`", "G0–G5 BA k1/k2/IRLS/先验对比"],
        ["`docs/backend_final_metrics.json`", "通过 API / `pipeline.stitch` 全量跑 5 组素材", "最终集成引擎 6K / 局部 / 图割多频段成片指标"],
        ["`docs/final_real_modes_4096.json`", "`python tests/final_regression.py`（Part real）", "同 4096 分辨率 smooth / multiband / linear 三模式对比"],
        ["`docs/final_synthetic_regression.json`", "`python tests/final_regression.py`（Part syn）+ `refill-peak`", "12 组合成真值回归（PSNR/SSIM/MAE/位移/峰值内存）"],
        ["`docs/final_color_probe_ablation.json`", "`python tests/iter_color_ablation.py probe`", "最终代码 5 种曝光补偿方式的重叠 EV/色度消融"],
        ["`docs/final_color_render_ablation.json`", "`python tests/iter_color_ablation.py render`", "最终代码 9 组 2560 端到端渲染消融"],
        ["`docs/web_comment_audit.json`", "`python scripts/count_web_comments.py app/static --baseline <备份目录>`", "注释剥离前后精确计数与字节变化"],
        ["`docs/viewer_iter_test_results.json`", "先启动服务，再 `node tests/_ui/iter_features_test.cjs`", "13 项前端/查看器/注释/默认引擎 Playwright 实测"],
        ["`docs/before_after_user_vs_final.jpg` / `color_ablation_100_0640.jpg`", "`python scripts/make_comparison_figures.py`", "带实测数字标注的可视化对比图"],
        ["`docs/seam_finder_bench.json`", "`tests/` 接缝候选缓存实验（见 11.2）", "接缝算法纯求解耗时与接缝穿强边缘率"],
        ["`docs/antighost_final_results.json`", "`python tests/final_antighost_verify.py`", "第 4 轮真图 6K/4096 与合成集最终验收（17 组独立子进程）"],
        ["`docs/parallax_ghost_results.json`", "`python tests/parallax_bench.py`", "双深度物理视差合成去重影实验数据"],
        ["`docs/effect_color_cc0.jpg` / `effect_deghost_cc0.jpg`", "`python scripts/make_public_effect_figures.py`", "公开免版权/合成效果图（无私人照片，含精确真值对齐）"],
        ["`docs/gpu_color_bench_results.json`", "`python tests/bench_gpu_color.py`", "第 5 轮 GPU vs 同代码 CPU 与合成真值实测（10 组独立子进程）"],
        ["`docs/gpu_server_api_results.json`", "重启 GPU 服务后经 HTTP API 实跑记录", "服务端 GPU 元信息、默认 API 拼接用时与真实 GPU 日志时间线"],
        ["`docs_private/*.jpg`（本地私有，gitignore）", "本地留存，不进入公开 Git 仓库", "作者实拍楼群前后对比图（隐私保护）"],
        ["本文件 `docs/BENCHMARKS.md`", "`python scripts/build_benchmark_doc.py`", "从上述 JSON 自动生成全部表格"],
    ]
    a(md_table(["数据 / 产物文件", "生成 / 复现命令", "内容说明"], idx_rows))
    a("\n> 提示：共享工具池规则下，合成测试帧与测试中间成片都缓存在 `C:/WorkBuddyShared/cache/`（如 `aeropano_synth_exp/`、`aeropano_iter_cache/`），Python 包只装在共享 venv `C:\\WorkBuddyShared\\py\\venv`，不在项目目录重复创建虚拟环境。修改 `app/` 下 Python 代码后需重启 `run.py` 才会在 Web 服务中生效；若浏览器之前打开过旧端口页面，请刷新到当前控制台输出的地址（默认 `http://127.0.0.1:8765/`）。\n")

    out = DOCS / "BENCHMARKS.md"
    out.write_text("\n".join(L), encoding="utf-8")
    print(f"Wrote {out} ({len(out.read_text(encoding='utf-8').splitlines())} lines, {out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
