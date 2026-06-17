from __future__ import annotations

import os
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.pdfmetrics import registerFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

from release_config import APP_NAME, RELEASE_VERSION


VERSION = RELEASE_VERSION
RELEASE_ARCH = os.environ.get("IPSC_RELEASE_ARCH", "arm64")
RELEASE_TRUST = os.environ.get("IPSC_RELEASE_TRUST", "unsigned")


def first_open_message() -> str:
    if RELEASE_TRUST == "notarized":
        return "正常情况下，macOS 不会再弹出 “damaged” 或 “身份不明开发者” 提示。"
    return (
        "如果 macOS 提示“is damaged and can't be opened”或“来自身份不明的开发者”，"
        "说明你拿到的不是正式签名公证版，请联系发送者重新提供 notarized build。"
    )


def architecture_message() -> str:
    if RELEASE_ARCH == "universal2":
        return "这个包同时支持 Apple Silicon 和 Intel Mac。"
    if RELEASE_ARCH == "x86_64":
        return "这个包只支持 Intel Mac。"
    return "这个包只支持 Apple Silicon Mac（M1 / M2 / M3 / M4）。"


TXT_CONTENT = f"""iPSC Plate Tracker 用户指南 {VERSION}

这是什么
- 这是一个给细胞培养使用的 plate 追踪和换液计算工具。
- 你不需要安装 Python，也不需要打开 Terminal。
- 解压后，双击 `iPSC Plate Tracker.app` 就能用。

你会看到的文件
- iPSC Plate Tracker.app：主程序
- 用户指南.pdf：完整说明
- 请先阅读.txt：最快速说明

第一次打开
1. 解压 zip。
2. 双击 `iPSC Plate Tracker.app`。
3. 如果浏览器没有自动弹出，等 5 到 10 秒，再看 Dock 或默认浏览器。
4. {first_open_message()}

每天最常用
1. 打开 app
2. 进入 `Dashboard`
3. 看 `Today Action List`
4. 看 `Batch Recipe For Today`
5. 做完后，在 `Mark Today Done` 里把完成项标记为 done

新建一个 plate group
1. 进入 `Plates`
2. 选择 protocol
3. 填 plate group name
4. 选择开始日期和时间
5. 选择 `24-well` 或 `6-well`
6. 点击 `Create plate group`

苹果日历同步
1. 进入 `Calendar`
2. 点击 `Request / refresh Calendar access`
3. 点击 `Create / reuse iPSC Plates calendar`
4. 点击 `One-click sync full tracks to Apple Calendar`

删除旧 plate
- 只想从苹果日历移除：去 `Calendar Tracks`
- 想连 app 里的记录一起删掉：点击 `Delete this plate group completely`
- 想批量删除已完成 plate：点击 `Delete all completed plate groups from the app`

重要说明
- 24-well 默认按 500 uL / well 计算
- 6-well 默认按 2 mL / well 计算
- 每个 plate 默认整板 media mix 都按 12 mL 计算

常见问题
Q: 点开 app 没反应？
A:
- 先等 10 秒
- 再看浏览器是否已经打开新页面
- 如果还是没有，右键 app 选择“打开”

Q: 苹果日历不同步？
A:
- 先去 `Calendar`
- 重新点 `Request / refresh Calendar access`
- 再点一次 `One-click sync full tracks to Apple Calendar`

Q: 我删掉了 calendar 事件，为什么 plate 还在？
A:
- 去 `Calendar Tracks` 或 `Plates`
- 点击 `Delete this plate group completely`

数据保存在哪里
- 程序会自动把数据保存在这台 Mac 的：
  `~/Library/Application Support/iPSC Plate Tracker/`
- 你不需要手动处理这个文件夹。

兼容性
- {architecture_message()}
- 终端用户不需要自己安装 Python、pip 或任何 package。
"""


def pdf_story() -> list:
    registerFont(UnicodeCIDFont("STSong-Light"))

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "TitleCN",
        parent=styles["Title"],
        fontName="STSong-Light",
        fontSize=22,
        leading=28,
        alignment=TA_CENTER,
        textColor=HexColor("#1f2937"),
        spaceAfter=8,
    )
    subtitle_style = ParagraphStyle(
        "SubtitleCN",
        parent=styles["BodyText"],
        fontName="STSong-Light",
        fontSize=10.5,
        leading=16,
        alignment=TA_CENTER,
        textColor=HexColor("#4b5563"),
        spaceAfter=16,
    )
    heading_style = ParagraphStyle(
        "HeadingCN",
        parent=styles["Heading2"],
        fontName="STSong-Light",
        fontSize=14,
        leading=20,
        textColor=HexColor("#111827"),
        spaceBefore=10,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "BodyCN",
        parent=styles["BodyText"],
        fontName="STSong-Light",
        fontSize=11,
        leading=18,
        textColor=HexColor("#1f2937"),
        wordWrap="CJK",
        spaceAfter=5,
    )

    sections = [
        (
            "这是什么",
            [
                "这是一个给细胞培养使用的 plate 追踪和换液计算工具。",
                "你不需要安装 Python，也不需要打开 Terminal。",
                "解压后，双击 <b>iPSC Plate Tracker.app</b> 就能用。",
            ],
        ),
        (
            "你会看到的文件",
            [
                "<b>iPSC Plate Tracker.app</b>：主程序",
                "<b>用户指南.pdf</b>：完整说明",
                "<b>请先阅读.txt</b>：最快速说明",
            ],
        ),
        (
            "第一次打开",
            [
                "1. 解压 zip。",
                "2. 双击 <b>iPSC Plate Tracker.app</b>。",
                "3. 如果浏览器没有自动弹出，等 5 到 10 秒，再看 Dock 或默认浏览器。",
                f"4. {first_open_message()}",
            ],
        ),
        (
            "每天只要这样用",
            [
                "1. 打开 app。",
                "2. 进入 <b>Dashboard</b>。",
                "3. 看 <b>Today Action List</b>，确认今天哪些 plate 要换液。",
                "4. 看 <b>Batch Recipe For Today</b>，确认今天这批 12 mL media mix 里要加哪些 cytokine。",
                "5. 做完后，在 <b>Mark Today Done</b> 里把完成项标记为 done。",
            ],
        ),
        (
            "新建一个 plate group",
            [
                "1. 进入 <b>Plates</b>。",
                "2. 选择 protocol。",
                "3. 填写 plate group name。",
                "4. 选择开始日期和时间。",
                "5. 选择 <b>24-well</b> 或 <b>6-well</b>。",
                "6. 点击 <b>Create plate group</b>。",
            ],
        ),
        (
            "苹果日历同步",
            [
                "1. 进入 <b>Calendar</b>。",
                "2. 点击 <b>Request / refresh Calendar access</b>。",
                "3. 点击 <b>Create / reuse iPSC Plates calendar</b>。",
                "4. 点击 <b>One-click sync full tracks to Apple Calendar</b>。",
            ],
        ),
        (
            "删除旧 plate",
            [
                "只想从苹果日历移除：去 <b>Calendar Tracks</b>。",
                "想连 app 里的记录一起删掉：点击 <b>Delete this plate group completely</b>。",
                "想批量删除已完成 plate：点击 <b>Delete all completed plate groups from the app</b>。",
            ],
        ),
        (
            "默认计算规则",
            [
                "24-well 默认按 <b>500 uL / well</b> 计算。",
                "6-well 默认按 <b>2 mL / well</b> 计算。",
                "每个 plate 默认整板 media mix 都按 <b>12 mL</b> 计算。",
            ],
        ),
        (
            "常见问题",
            [
                "<b>Q: 点开 app 没反应？</b>",
                "A: 先等 10 秒，再看浏览器是否已经打开新页面；如果还是没有，右键 app 选择“打开”。",
                "<b>Q: 苹果日历不同步？</b>",
                "A: 去 <b>Calendar</b> 重新点 <b>Request / refresh Calendar access</b>，再点一次 <b>One-click sync full tracks to Apple Calendar</b>。",
                "<b>Q: 我删掉了 calendar 事件，为什么 plate 还在？</b>",
                "A: 去 <b>Calendar Tracks</b> 或 <b>Plates</b>，点击 <b>Delete this plate group completely</b>。",
            ],
        ),
        (
            "数据保存位置",
            [
                "程序会自动把数据保存在这台 Mac 的：",
                "<b>~/Library/Application Support/iPSC Plate Tracker/</b>",
                "你不需要手动处理这个文件夹。",
            ],
        ),
        (
            "兼容性",
            [
                architecture_message(),
                "终端用户不需要自己安装 Python、pip 或任何 package。",
            ],
        ),
    ]

    story = [
        Paragraph(f"{APP_NAME} 用户指南", title_style),
        Paragraph(f"版本 {VERSION} | 解压后双击即可使用 | 不需要 Terminal", subtitle_style),
    ]
    for heading, paragraphs in sections:
        story.append(Paragraph(heading, heading_style))
        for text in paragraphs:
            story.append(Paragraph(text, body_style))
        story.append(Spacer(1, 4))
    return story


def build_pdf(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=f"{APP_NAME} 用户指南",
        author="OpenAI Codex",
    )
    doc.build(pdf_story())


def build_txt(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(TXT_CONTENT, encoding="utf-8")


def main() -> None:
    output_dir = Path("release_assets")
    build_pdf(output_dir / "用户指南.pdf")
    build_txt(output_dir / "请先阅读.txt")


if __name__ == "__main__":
    main()
