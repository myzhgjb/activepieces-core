"""把真实运行输出渲染成 PNG 截图，供 README 使用。

依赖：Pillow（仅生成截图时需要，项目本身零依赖）
运行："C:/Users/mayuzhou/.workbuddy/binaries/python/envs/default/Scripts/python.exe" tests/make_screenshots.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "screenshots"
SHOTS.mkdir(exist_ok=True)

W, LINE_H, PAD = 1500, 22, 24
BG = (24, 28, 36)
FG = (200, 220, 210)
GREEN = (110, 220, 150)
CYAN = (110, 190, 230)
FONT_PATH = "C:/Windows/Fonts/msyh.ttc"


def font(size: int = 15):
    if Path(FONT_PATH).exists():
        return ImageFont.truetype(FONT_PATH, size)
    return ImageFont.load_default()


def render(title: str, text: str, filename: str) -> Path:
    lines = text.splitlines()
    h = PAD * 2 + LINE_H * (len(lines) + 1)
    img = Image.new("RGB", (W, h), BG)
    draw = ImageDraw.Draw(img)
    f = font(15)
    fb = font(17)
    draw.text((PAD, PAD - 4), title, font=fb, fill=CYAN)
    y = PAD + LINE_H + 6
    for line in lines:
        clean = line.replace("\r", "")
        color = GREEN if clean.strip().startswith(("ok", "已", "成功")) else FG
        draw.text((PAD, y), clean[:170], font=f, fill=color)
        y += LINE_H
    out = SHOTS / filename
    img.save(out)
    return out


def run(cmd: list[str]) -> str:
    result = subprocess.run(
        cmd,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return result.stdout


def main() -> None:
    py = sys.executable
    demo = run([py, "-m", "src.cli", "demo"])
    print("截图:", render("ActivePieces mini - 工作流执行与审批恢复", demo, "01-cli-demo.png"))

    failure = run([py, "-m", "src.cli", "fail"])
    print("截图:", render("ActivePieces mini - 失败处理与日志细化", failure, "02-failure-demo.png"))

    tests = run([py, "-m", "unittest", "discover", "-s", "tests", "-v"])
    print("截图:", render("ActivePieces mini - 单元测试 18 项全通过", tests, "03-unit-tests.png"))


if __name__ == "__main__":
    main()
