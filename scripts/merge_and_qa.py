#!/usr/bin/env python3
"""
銀家長照課程 QA 閘門與斷路器（增量合併版，對齊 ltc-map 的 qa_gate.py 機制）
1. 驗證必填欄位與合法 https:// 連結
2. 增量合併：新抓到的 staging 課程優先寫入／更新，再保留既有 auto_courses 中尚未逾期且未重複的課程
3. 自動封存逾期超過 7 天之課程
4. 斷路器：合併後總筆數若較既有資料驟降超過 25%，自動中止覆寫並輸出 QA 報告
"""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGING_PATH = ROOT / "data" / "staging_courses.json"
AUTO_PATH = ROOT / "data" / "auto_courses.json"
ACAD_PATH = ROOT / "data" / "auto_academic.json"
MANUAL_PATH = ROOT / "data" / "manual_courses.json"
MANIFEST_PATH = ROOT / "data" / "manifest.json"
REPORT_PATH = ROOT / "reports" / "qa_report.json"

TZ_TW = timezone(timedelta(hours=8))
REQUIRED_FIELDS = ["id", "title", "category", "funding", "city", "month", "sortDate", "organizer", "url"]


def is_valid_item(item: dict) -> bool:
    for f in REQUIRED_FIELDS:
        if not item.get(f):
            return False
    if not str(item["url"]).startswith("https://"):
        return False
    return True


def is_expired(item: dict, today_str: str) -> bool:
    dl = item.get("deadline_date")
    if not dl:
        return False
    try:
        dl_dt = datetime.strptime(dl, "%Y-%m-%d").date()
        today_dt = datetime.strptime(today_str, "%Y-%m-%d").date()
        return dl_dt < (today_dt - timedelta(days=7))
    except ValueError:
        return False


def normalize_item(item: dict) -> dict:
    item.setdefault("section", "training")
    item.setdefault("institution_id", None)
    item.setdefault("sourceType", "auto")
    item.setdefault("pinned", False)
    item.setdefault("hidden", False)
    return item


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="忽略斷路器強制寫入")
    args = parser.parse_args()

    today_str = datetime.now(TZ_TW).strftime("%Y-%m-%d")
    now_iso = datetime.now(TZ_TW).isoformat(timespec="seconds")

    current_items = json.loads(AUTO_PATH.read_text(encoding="utf-8")) if AUTO_PATH.exists() else []
    staging_items = json.loads(STAGING_PATH.read_text(encoding="utf-8")) if STAGING_PATH.exists() else []

    seen_keys = set()
    seen_ids = set()
    cleaned = []
    dropped_invalid = 0
    dropped_expired = 0
    staging_valid = 0

    # 1. 新抓到的 staging 課程優先（有同 key 或同 id 時以最新抓到的為準）
    for item in staging_items:
        if not is_valid_item(item):
            dropped_invalid += 1
            continue
        if is_expired(item, today_str):
            dropped_expired += 1
            continue
        key = (item["title"].strip(), item["organizer"].strip(), item["sortDate"].strip())
        item_id = str(item["id"]).strip()
        if key in seen_keys or item_id in seen_ids:
            continue
        seen_keys.add(key)
        seen_ids.add(item_id)
        cleaned.append(normalize_item(item))
        staging_valid += 1

    # 2. 合併保留既有 auto_courses 中尚未逾期且未重複的課程
    kept_existing = 0
    for item in current_items:
        if not is_valid_item(item):
            continue
        if is_expired(item, today_str):
            dropped_expired += 1
            continue
        key = (item["title"].strip(), item["organizer"].strip(), item["sortDate"].strip())
        item_id = str(item["id"]).strip()
        if key in seen_keys or item_id in seen_ids:
            continue
        seen_keys.add(key)
        seen_ids.add(item_id)
        cleaned.append(normalize_item(item))
        kept_existing += 1

    prev_count = len(current_items)
    new_count = len(cleaned)
    drop_ratio = ((prev_count - new_count) / prev_count) if prev_count > 0 else 0.0
    circuit_tripped = (prev_count >= 10) and (drop_ratio > 0.25) and (not args.force)

    report = {
        "checked_at": now_iso,
        "prev_count": prev_count,
        "staging_valid": staging_valid,
        "kept_existing": kept_existing,
        "new_count": new_count,
        "dropped_invalid": dropped_invalid,
        "dropped_expired": dropped_expired,
        "drop_ratio": round(drop_ratio, 4),
        "circuit_tripped": circuit_tripped,
        "status": "BLOCKED" if circuit_tripped else "PASS",
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if circuit_tripped:
        print(f"[merge_and_qa] 斷路器觸發：筆數自 {prev_count} 降至 {new_count}（降幅 {drop_ratio:.1%}），中止覆寫！", file=sys.stderr)
        return 2

    AUTO_PATH.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    acad_count = len(json.loads(ACAD_PATH.read_text(encoding="utf-8"))) if ACAD_PATH.exists() else 0
    manual_count = len(json.loads(MANUAL_PATH.read_text(encoding="utf-8"))) if MANUAL_PATH.exists() else 0
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8")) if MANIFEST_PATH.exists() else {}
    manifest.update({
        "updated_at": now_iso,
        "training_count": new_count,
        "academic_count": acad_count,
        "manual_count": manual_count,
        "qa_status": "PASS",
    })
    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[merge_and_qa] QA 通過：寫入 {new_count} 筆課程（本次新抓 {staging_valid}、保留既有 {kept_existing}、移除無效 {dropped_invalid}、過期 {dropped_expired}）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
