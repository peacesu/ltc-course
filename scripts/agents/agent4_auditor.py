#!/usr/bin/env python3
"""
Agent 4｜品質隔離區、人工覆寫鎖定與智慧斷路器（Auditor & Override Guard）
1. 欄位驗證：缺必填欄位或非 https:// 連結送入隔離區（data/quarantine.json）
2. 黑名單過濾：data/blacklist_ids.json 內之 ID 永久不回流前台
3. 人工覆寫鎖定：套用 data/manual_overrides.json，確保站長於 admin.html 手動修改／隱藏／置頂的設定永不被排程覆蓋
4. 智慧斷路器：排除「合理過期封存」與「重複合併」後，若仍出現 >25% 不明筆數驟降才觸發熔斷
5. 歷史趨勢記錄：追加至 reports/qa_history.json（保留最近 14 次），供後台多代理人監控中心顯示
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib.parse import urlparse

TZ_TW = timezone(timedelta(hours=8))
REQUIRED_FIELDS = ["id", "title", "category", "funding", "city", "month", "sortDate", "organizer", "url"]

_IMAGE_EXT_RE = re.compile(r"\.(?:jpe?g|png|gif|webp|bmp|svg|ico|avif|tiff?)$", re.IGNORECASE)


def classify_disallowed_url(url: str) -> Tuple[str | None, str]:
    """
    檢查網址是否屬於禁止直接上架的兩類錯誤網址：
    1. 臨時轉址網址（如 Gemini Grounding API redirect、Google /url 轉址）
    2. 圖片網址／圖片端點（如 .jpg/.png/.webp 或 app_show_course_picture.php）
    回傳 (reason_code_or_none, reason_label)。
    """
    raw = str(url or "").strip()
    if not raw:
        return "invalid_fields", "缺少課程網址"
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()

    if (
        "vertexaisearch.cloud.google.com" in host
        or "grounding-api-redirect" in path
        or ((host == "google.com" or host.endswith(".google.com")) and path == "/url")
    ):
        return "broken_url", "連結為臨時轉址網址（非官方課程頁）"

    if _IMAGE_EXT_RE.search(path) or "app_show_course_picture" in path:
        return "broken_url", "連結為圖片網址（非官方課程頁）"

    return None, ""


def validate_required_fields(item: Dict[str, Any]) -> Tuple[bool, str]:
    missing = [f for f in REQUIRED_FIELDS if not item.get(f)]
    if missing:
        return False, f"缺少必填欄位：{', '.join(missing)}"
    if not str(item.get("url", "")).startswith("https://"):
        return False, "連結非合法 https:// 網址"
    return True, ""


def load_json_or_default(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def apply_manual_overrides(items: List[Dict[str, Any]], overrides: Dict[str, Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """套用 manual_overrides.json 鎖定欄位，回傳 (updated_items, applied_count)。"""
    applied = 0
    result: List[Dict[str, Any]] = []
    for it in items:
        cid = str(it.get("id", ""))
        ov = overrides.get(cid)
        if ov and isinstance(ov, dict):
            merged = dict(it)
            for k, v in ov.items():
                if not k.startswith("_"):
                    merged[k] = v
            merged["_override_locked"] = True
            result.append(merged)
            applied += 1
        else:
            result.append(it)
    return result, applied


def build_quarantine_records(raw_candidates: List[Dict[str, Any]], now_iso: str) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    seen = set()
    for c in raw_candidates:
        it = c.get("item") or {}
        key = f"{c.get('reason')}:{it.get('id') or it.get('title')}"
        if key in seen:
            continue
        seen.add(key)
        qid = "q-" + hashlib.md5(key.encode("utf-8")).hexdigest()[:10]
        rec = {
            "quarantine_id": qid,
            "reason": c.get("reason", "unknown"),
            "reason_label": c.get("reason_label", "待人工確認"),
            "detected_at": now_iso,
            "item": it,
        }
        if "matched_with" in c:
            rec["matched_with"] = c["matched_with"]
        if "similarity" in c:
            rec["similarity"] = c["similarity"]
        records.append(rec)
    return records


def run_auditor_gate(
    candidate_items: List[Dict[str, Any]],
    prev_count: int,
    staging_raw_count: int,
    agent2_stats: Dict[str, Any],
    agent3_stats: Dict[str, Any],
    quarantine_raw: List[Dict[str, Any]],
    data_dir: Path,
    reports_dir: Path,
    force: bool = False,
    today_str: str | None = None,
    grace_days: int = 7,
) -> Tuple[int, Dict[str, Any]]:
    """
    執行最終稽核、覆寫鎖定、隔離區寫入與斷路器判斷。
    回傳：(exit_code, qa_report)
    """
    from agents.agent3_lifecycle import is_course_expired

    now_dt = datetime.now(TZ_TW)
    now_iso = now_dt.isoformat(timespec="seconds")
    effective_today = today_str or now_dt.strftime("%Y-%m-%d")

    overrides_path = data_dir / "manual_overrides.json"
    blacklist_path = data_dir / "blacklist_ids.json"
    quarantine_path = data_dir / "quarantine.json"
    auto_path = data_dir / "auto_courses.json"
    acad_path = data_dir / "auto_academic.json"
    manual_path = data_dir / "manual_courses.json"
    manifest_path = data_dir / "manifest.json"
    qa_report_path = reports_dir / "qa_report.json"
    qa_history_path = reports_dir / "qa_history.json"

    overrides = load_json_or_default(overrides_path, {})
    blacklist = set(load_json_or_default(blacklist_path, []))
    existing_quarantine = load_json_or_default(quarantine_path, [])
    if not isinstance(existing_quarantine, list):
        existing_quarantine = []

    # 確保初始化設定檔存在，方便後台直接讀寫
    if not overrides_path.exists():
        overrides_path.write_text("{}\n", encoding="utf-8")
    if not blacklist_path.exists():
        blacklist_path.write_text("[]\n", encoding="utf-8")

    # 過濾黑名單並套用人工覆寫鎖定
    after_blacklist = [it for it in candidate_items if str(it.get("id", "")) not in blacklist]
    blocked_by_blacklist = len(candidate_items) - len(after_blacklist)
    merged_items, overrides_applied = apply_manual_overrides(after_blacklist, overrides)

    # 最終防線：即使套用覆寫後，仍不可讓臨時轉址或圖片網址上架前台
    final_items: List[Dict[str, Any]] = []
    extra_quarantine: List[Dict[str, Any]] = list(quarantine_raw)
    for it in merged_items:
        bad_reason, bad_label = classify_disallowed_url(str(it.get("url", "")))
        if bad_reason:
            extra_quarantine.append({
                "reason": bad_reason,
                "reason_label": bad_label,
                "item": it,
            })
            continue
        final_items.append(it)

    # 計算「非合理清理造成」的不明降幅（排除已正常合併的重複與已正常封存的過期項目）
    new_count = len(final_items)
    expected_reduction = agent2_stats.get("merged_duplicates", 0) + agent3_stats.get("expired_removed", 0) + blocked_by_blacklist
    effective_prev = max(prev_count - expected_reduction, 0)
    unexplained_drop_ratio = ((effective_prev - new_count) / effective_prev) if effective_prev > 0 else 0.0
    raw_drop_ratio = ((prev_count - new_count) / prev_count) if prev_count > 0 else 0.0

    circuit_tripped = (effective_prev >= 10) and (unexplained_drop_ratio > 0.25) and (not force)

    # 合併本次隔離與尚未處理且未過期的既有隔離項目（已上架或已拉黑者自動移出）
    live_ids = {str(it.get("id", "")).strip() for it in final_items if it.get("id")}
    fresh_records = build_quarantine_records(extra_quarantine, now_iso)
    fresh_keys = {
        f"{r.get('reason')}:{(r.get('item') or {}).get('id') or (r.get('item') or {}).get('title')}"
        for r in fresh_records
    }
    fresh_item_ids = {
        str((r.get("item") or {}).get("id", "")).strip()
        for r in fresh_records
        if (r.get("item") or {}).get("id")
    }
    quarantine_records = list(fresh_records)
    for prev_rec in existing_quarantine:
        if not isinstance(prev_rec, dict):
            continue
        pit = prev_rec.get("item") or {}
        pid = str(pit.get("id", "")).strip()
        if pid and (pid in blacklist or pid in live_ids or pid in fresh_item_ids):
            continue
        exp, _ = is_course_expired(pit, effective_today, grace_days=grace_days)
        if exp:
            continue
        pkey = f"{prev_rec.get('reason')}:{pid or pit.get('title')}"
        if pkey in fresh_keys:
            continue
        fresh_keys.add(pkey)
        quarantine_records.append(prev_rec)

    quarantine_path.write_text(json.dumps(quarantine_records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    qa_report = {
        "checked_at": now_iso,
        "pipeline_version": "multi-agent-v2.0",
        "prev_count": prev_count,
        "staging_input": staging_raw_count,
        "new_count": new_count,
        "merged_duplicates": agent2_stats.get("merged_duplicates", 0),
        "corrected_categories": agent2_stats.get("corrected_categories", 0),
        "dropped_expired": agent3_stats.get("expired_removed", 0),
        "links_checked": agent3_stats.get("links_checked", 0),
        "broken_links": agent3_stats.get("broken_quarantined", 0),
        "quarantined_count": len(quarantine_records),
        "overrides_applied": overrides_applied,
        "blocked_by_blacklist": blocked_by_blacklist,
        "drop_ratio": round(raw_drop_ratio, 4),
        "unexplained_drop_ratio": round(unexplained_drop_ratio, 4),
        "circuit_tripped": circuit_tripped,
        "status": "BLOCKED" if circuit_tripped else "PASS",
    }

    reports_dir.mkdir(parents=True, exist_ok=True)
    qa_report_path.write_text(json.dumps(qa_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 追加歷史趨勢（保留近 14 次）
    history = load_json_or_default(qa_history_path, [])
    if not isinstance(history, list):
        history = []
    history.append({
        "checked_at": now_iso,
        "new_count": new_count,
        "merged_duplicates": qa_report["merged_duplicates"],
        "dropped_expired": qa_report["dropped_expired"],
        "quarantined_count": qa_report["quarantined_count"],
        "status": qa_report["status"],
    })
    qa_history_path.write_text(json.dumps(history[-14:], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if circuit_tripped:
        return 2, qa_report

    auto_path.write_text(json.dumps(final_items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    acad_count = len(load_json_or_default(acad_path, []))
    manual_count = len(load_json_or_default(manual_path, []))
    manifest = load_json_or_default(manifest_path, {})
    manifest.update({
        "updated_at": now_iso,
        "training_count": new_count,
        "academic_count": acad_count,
        "manual_count": manual_count,
        "quarantine_count": len(quarantine_records),
        "qa_status": "PASS",
        "pipeline_version": "multi-agent-v2.0",
    })
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0, qa_report
