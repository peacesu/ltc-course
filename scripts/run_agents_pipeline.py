#!/usr/bin/env python3
"""
銀家長照課程 多代理人管線總控（scripts/run_agents_pipeline.py）
串接：
  Agent 2（正規化與雙階段語意去重）
  → Agent 3（雙重過期封存與連結健檢）
  → Agent 4（品質隔離區、人工覆寫鎖定與智慧斷路器）
並輸出 reports/agents_status.json 與 reports/dedup_log.json 供 admin.html v2 監控中心顯示。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from agents.agent2_normalizer import run_normalizer_and_dedup
from agents.agent3_lifecycle import run_lifecycle_and_link_guard
from agents.agent4_auditor import (
    classify_disallowed_url,
    load_json_or_default,
    run_auditor_gate,
    validate_required_fields,
)

TZ_TW = timezone(timedelta(hours=8))


def main() -> int:
    parser = argparse.ArgumentParser(description="銀家長照課程 多代理人自動化 QA 與清洗管線")
    parser.add_argument("--force", action="store_true", help="忽略斷路器強制寫入")
    parser.add_argument("--check-links", action="store_true", help="啟用 Agent 3 官方簡章連結存活巡檢")
    parser.add_argument("--max-link-checks", type=int, default=60, help="單次連結巡檢上限（分批輪巡所有網址，0 表示全部）")
    parser.add_argument("--grace-days", type=int, default=7, help="過期寬限天數（預設 7 天）")
    args = parser.parse_args()

    data_dir = ROOT / "data"
    reports_dir = ROOT / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    today_str = datetime.now(TZ_TW).strftime("%Y-%m-%d")
    now_iso = datetime.now(TZ_TW).isoformat(timespec="seconds")

    current_items = load_json_or_default(data_dir / "auto_courses.json", [])
    staging_items = load_json_or_default(data_dir / "staging_courses.json", [])

    # 合併 staging（最新優先）與既有資料，先篩出必填欄位缺漏或錯誤網址（臨時轉址／圖片網址）送隔離區
    quarantine_raw = []
    valid_pool = []
    seen_pool_ids = set()
    for src_tag, batch in (("staging", staging_items), ("existing", current_items)):
        for it in batch:
            iid = str(it.get("id", "")).strip()
            if iid and iid in seen_pool_ids:
                continue
            ok, reason = validate_required_fields(it)
            if not ok:
                if src_tag == "staging":
                    quarantine_raw.append({
                        "reason": "invalid_fields",
                        "reason_label": reason,
                        "item": it,
                    })
                continue
            bad_reason, bad_label = classify_disallowed_url(str(it.get("url", "")))
            if bad_reason:
                if iid:
                    seen_pool_ids.add(iid)
                quarantine_raw.append({
                    "reason": bad_reason,
                    "reason_label": bad_label,
                    "item": it,
                })
                continue
            if iid:
                seen_pool_ids.add(iid)
            valid_pool.append(it)

    # ── Agent 2: Normalizer & Semantic Deduplicator ──
    deduped_items, dedup_log, q_agent2, a2_stats = run_normalizer_and_dedup(valid_pool)
    quarantine_raw.extend(q_agent2)
    (reports_dir / "dedup_log.json").write_text(
        json.dumps({"checked_at": now_iso, "merged_count": len(dedup_log), "records": dedup_log}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # ── Agent 3: Lifecycle & Link Guard ──
    active_items, expired_items, q_agent3, a3_stats = run_lifecycle_and_link_guard(
        deduped_items,
        archive_dir=data_dir / "archive",
        link_health_path=reports_dir / "link_health.json",
        today_str=today_str,
        grace_days=args.grace_days,
        check_links=args.check_links,
        max_link_checks=args.max_link_checks,
    )
    quarantine_raw.extend(q_agent3)

    # ── Agent 4: Auditor, Quarantine, Overrides & Circuit Breaker ──
    exit_code, qa_report = run_auditor_gate(
        candidate_items=active_items,
        prev_count=len(current_items),
        staging_raw_count=len(staging_items),
        agent2_stats=a2_stats,
        agent3_stats=a3_stats,
        quarantine_raw=quarantine_raw,
        data_dir=data_dir,
        reports_dir=reports_dir,
        force=args.force,
        today_str=today_str,
        grace_days=args.grace_days,
    )

    # 產出 5 位 Agent 整合狀態（供 admin.html v2 多代理人監控中心顯示）
    videos = load_json_or_default(data_dir / "auto_videos.json", [])
    academic = load_json_or_default(data_dir / "auto_academic.json", [])
    link_metric = (
        f"巡檢連結 {a3_stats['links_checked']} 條（已輪巡 {a3_stats['covered_urls']}/{a3_stats['total_unique_urls']}）"
        if a3_stats.get("total_unique_urls")
        else f"巡檢連結 {a3_stats['links_checked']} 條"
    )
    agents_status = {
        "updated_at": now_iso,
        "pipeline_version": "multi-agent-v2.0",
        "agents": [
            {
                "id": "agent1_scout",
                "name": "Agent 1｜Scout 情報偵察員",
                "role": "10 桶職訓抓課 ＋ 白名單教學影音蒐集",
                "status": "ok" if (len(staging_items) > 0 or len(current_items) > 0) else "warn",
                "metric": f"暫存 {len(staging_items)} 筆｜學歷 {len(academic)} 筆｜影音 {len(videos)} 部",
                "last_run": now_iso,
            },
            {
                "id": "agent2_normalizer",
                "name": "Agent 2｜正規化與語意去重專員",
                "role": "全國檢定標準鍵 ＋ 雙階段相似度去重 ＋ 分類校正",
                "status": "ok",
                "metric": f"合併重複 {a2_stats['merged_duplicates']} 筆｜校正分類 {a2_stats['corrected_categories']} 筆",
                "last_run": now_iso,
            },
            {
                "id": "agent3_lifecycle",
                "name": "Agent 3｜過期封存與連結健檢員",
                "role": "deadline / sortDate 雙重過期封存 ＋ 分批輪巡簡章連結",
                "status": "warn" if a3_stats["broken_quarantined"] > 0 else "ok",
                "metric": f"封存過期 {a3_stats['expired_removed']} 筆｜{link_metric}",
                "last_run": now_iso,
            },
            {
                "id": "agent4_auditor",
                "name": "Agent 4｜稽核、隔離區與斷路器",
                "role": "人工覆寫鎖定保護 ＋ 隔離區分流 ＋ 異常驟降熔斷",
                "status": "error" if qa_report["circuit_tripped"] else ("warn" if qa_report["quarantined_count"] > 0 else "ok"),
                "metric": f"上架 {qa_report['new_count']} 筆｜待審隔離 {qa_report['quarantined_count']} 筆｜鎖定 {qa_report['overrides_applied']} 筆",
                "last_run": now_iso,
            },
            {
                "id": "agent5_curator",
                "name": "Agent 5｜週報與社群策展員",
                "role": "每週精選 Top 5 公費／免費與檢定週報產出",
                "status": "ok",
                "metric": "對接 LINE 社群與電子報文案",
                "last_run": now_iso,
            },
        ],
    }
    (reports_dir / "agents_status.json").write_text(
        json.dumps(agents_status, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    if exit_code != 0:
        print(f"[run_agents_pipeline] 斷路器觸發：{qa_report}", file=sys.stderr)
    else:
        print(
            f"[run_agents_pipeline] PASS｜上架 {qa_report['new_count']} 筆 "
            f"（原 {qa_report['prev_count']} 筆｜去重合併 {qa_report['merged_duplicates']} 筆｜"
            f"過期封存 {qa_report['dropped_expired']} 筆｜分類校正 {qa_report['corrected_categories']} 筆｜"
            f"待審隔離 {qa_report['quarantined_count']} 筆）"
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
