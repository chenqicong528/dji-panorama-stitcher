"""Generate labeled before/after comparison figures from real measured outputs.

Outputs:
  docs/before_after_user_vs_final.jpg  (15:09 pre-iteration stitch vs final engine on 100_0639)
  docs/color_ablation_100_0640.jpg     (none vs scalar-only vs default smooth on 100_0640)

Usage:
  python scripts/make_comparison_figures.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/arial.ttf"):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def make_panel(img_path: str, target_w: int, header: str, sub: str, badge: str, badge_color: tuple) -> Image.Image:
    im = Image.open(img_path).convert("RGB")
    th = int(round(im.height * target_w / im.width))
    im = im.resize((target_w, th), Image.LANCZOS)
    header_h = 104
    panel = Image.new("RGB", (target_w, th + header_h), (20, 24, 32))
    panel.paste(im, (0, header_h))
    d = ImageDraw.Draw(panel)
    f_title = load_font(26)
    f_sub = load_font(19)
    d.text((20, 14), header, font=f_title, fill=(245, 247, 250))
    d.text((20, 56), sub, font=f_sub, fill=(180, 192, 210))
    bb = d.textbbox((0, 0), badge, font=f_sub)
    bw = bb[2] - bb[0] + 28
    d.rounded_rectangle((target_w - bw - 18, 18, target_w - 18, 18 + 42), radius=21, fill=badge_color)
    d.text((target_w - bw - 4, 24), badge, font=f_sub, fill=(255, 255, 255))
    return panel


def save_vertical(panels: list[Image.Image], out_path: Path, gap: int = 10) -> None:
    w = max(p.width for p in panels)
    h = sum(p.height for p in panels) + gap * (len(panels) - 1)
    canvas = Image.new("RGB", (w, h), (10, 12, 16))
    y = 0
    for p in panels:
        canvas.paste(p, (0, y))
        y += p.height + gap
    canvas.save(out_path, "JPEG", quality=92, subsampling=0)
    print("Saved", out_path)


def main() -> None:
    docs = ROOT / "docs"
    p_old = ROOT / "data" / "outputs" / "pano_20261224_150805_1f38.jpg"
    p_new = ROOT / "data" / "outputs" / "100_0639_final.jpg"
    if p_old.exists() and p_new.exists():
        pan_a = make_panel(
            str(p_old), 2048,
            "优化前：15:09 旧服务进程拼接（100_0639 同一组 35 帧）",
            "一阶 k1 模型 + 早期增益逻辑 ｜ 对齐 RMS 41.81→2.51 px（中位 1.71 px），无 k2",
            "天空深紫块",
            (178, 52, 52),
        )
        pan_b = make_panel(
            str(p_new), 2048,
            "优化后：最终默认引擎（k1+k2 IRLS + P3 平滑增益场）",
            "对齐 RMS 37.04→2.00 px（中位 1.30 px），k2=-0.045 ｜ 同场景重叠亮度残差中位 0.643→0.161 档（-75.0%）",
            "天空均匀",
            (34, 139, 84),
        )
        save_vertical([pan_a, pan_b], docs / "before_after_user_vs_final.jpg")

    out_root = Path("C:/WorkBuddyShared/cache/aeropano_synth_exp/final_regression_out")
    f_none = out_root / "abl_100_0640_2560_none_smooth.jpg"
    f_lin = out_root / "abl_100_0640_2560_linear_scalar.jpg"
    f_sm = out_root / "abl_100_0640_2560_final_smooth.jpg"
    if all(p.exists() for p in (f_none, f_lin, f_sm)):
        p1 = make_panel(
            str(f_none), 1800,
            "① 不补偿曝光（exposure=none，同样平滑角度权重融合）",
            "重叠亮度残差中位 0.725 档 / P90 2.221 档 ｜ 用时 19.6 s",
            "暗斑明显",
            (178, 52, 52),
        )
        p2 = make_panel(
            str(f_lin), 1800,
            "② 仅单帧标量增益（blend=linear，P3 标量 IRLS）",
            "重叠亮度残差中位 0.226 档 / P90 1.205 档 ｜ 用时 21.0 s",
            "色块基本消除",
            (176, 120, 32),
        )
        p3 = make_panel(
            str(f_sm), 1800,
            "③ 默认平滑色彩融合（blend=smooth，P3 平滑空间增益场）",
            "重叠亮度残差中位 0.159 档 / P90 1.022 档（较① -78.1%，较② -29.5%）｜ 用时 23.0 s",
            "默认推荐",
            (34, 139, 84),
        )
        save_vertical([p1, p2, p3], docs / "color_ablation_100_0640.jpg")


if __name__ == "__main__":
    main()
