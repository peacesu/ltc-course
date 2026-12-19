#!/usr/bin/env python3
"""
產出每週精選 Top 5 免費／公費長照課程文案（供 LINE 社群或電子報貼文使用）
"""
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUTO_PATH = ROOT / "data" / "auto_courses.json"
OUT_PATH = ROOT / "reports" / "weekly_digest.txt"
TZ_TW = timezone(timedelta(hours=8))


def main():
    items = json.loads(AUTO_PATH.read_text(encoding="utf-8")) if AUTO_PATH.exists() else []
    priority = [c for c in items if c.get("funding") in ("公費補助", "免費", "官方檢定")]
    top5 = (priority + [c for c in items if c not in priority])[:5]

    today = datetime.now(TZ_TW).strftime("%Y/%m/%d")
    lines = [
        f"【銀家長照課程週報｜{today}】",
        "本週精選全台公費／免費長照訓、120點積分與技能檢定檔期：",
        "",
    ]
    for i, c in enumerate(top5, 1):
        lines.append(f"{i}. [{c['funding']}｜{c['city']}] {c['title']}")
        lines.append(f"   時間：{c['dateText']}｜主辦：{c['organizer']}")
        lines.append(f"   簡章：{c['url']}")
    lines.append("")
    lines.append("完整全台課程與學歷進修看板：https://course.enjoycare.tw/")

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[export_weekly_digest] 已產出週報文案至 {OUT_PATH}")


if __name__ == "__main__":
    main()
