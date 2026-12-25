#!/usr/bin/env python3
"""
Agent 3｜生命週期封存與連結健檢守門員（Lifecycle & Link Guard）
1. 雙重過期判定（根治無 deadline_date 的舊課永遠不過期的漏洞）：
   - 排除 YEAR_ROUND / SEMESTER 常態課程
   - 優先檢查 deadline_date；若缺漏則自動退回檢查 sortDate
   - 凡結束超過 grace_days（預設 7 天）自動移出前台清單，封存至 data/archive/expired_YYYY.json
2. 輕量連結存活巡檢（--check-links 啟用）：
   - 對官方簡章連結發送輕量 HEAD（退回 GET）請求，僅將明確 404/410 或網域解析失敗的連結記錄至 reports/link_health.json
   - 連續失效 >= 2 次者自動送入隔離區供站長於 admin.html 修正
"""
from __future__ import annotations

import concurrent.futures
import json
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

TZ_TW = timezone(timedelta(hours=8))
USER_AGENT = "Mozilla/5.0 (compatible; EnjoyCare-CourseBot/2.0; +https://course.enjoycare.tw/)"


def determine_expiry_date(item: Dict[str, Any]) -> Tuple[str | None, str]:
    """回傳 (用來判斷過期的 YYYY-MM-DD 日期, 來源欄位名)。"""
    month = str(item.get("month", "")).strip()
    if month in ("YEAR_ROUND", "SEMESTER"):
        return None, "evergreen"

    dl = str(item.get("deadline_date") or "").strip()
    if dl and len(dl) >= 10:
        return dl[:10], "deadline_date"

    sd = str(item.get("sortDate") or "").strip()
    if sd and len(sd) >= 10:
        return sd[:10], "sortDate"

    return None, "none"


def is_course_expired(item: Dict[str, Any], today_str: str, grace_days: int = 7) -> Tuple[bool, str]:
    ref_date, source_field = determine_expiry_date(item)
    if not ref_date:
        return False, ""
    try:
        ref_dt = datetime.strptime(ref_date, "%Y-%m-%d").date()
        today_dt = datetime.strptime(today_str, "%Y-%m-%d").date()
        if ref_dt < (today_dt - timedelta(days=grace_days)):
            return True, f"{source_field}={ref_date} 已過期超過 {grace_days} 天"
    except ValueError:
        return False, ""
    return False, ""


def archive_expired_items(expired_items: List[Dict[str, Any]], archive_dir: Path, today_str: str) -> int:
    if not expired_items:
        return 0
    archive_dir.mkdir(parents=True, exist_ok=True)
    by_year: Dict[str, List[Dict[str, Any]]] = {}
    for it in expired_items:
        ref = str(it.get("deadline_date") or it.get("sortDate") or today_str)[:4]
        year = ref if ref.isdigit() else today_str[:4]
        by_year.setdefault(year, []).append(it)

    total_written = 0
    for year, batch in by_year.items():
        arch_path = archive_dir / f"expired_{year}.json"
        existing = json.loads(arch_path.read_text(encoding="utf-8")) if arch_path.exists() else []
        existing_ids = {str(x.get("id")) for x in existing}
        for it in batch:
            if str(it.get("id")) not in existing_ids:
                rec = dict(it)
                rec["archived_at"] = today_str
                existing.append(rec)
                existing_ids.add(str(it.get("id")))
                total_written += 1
        arch_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return total_written


def _probe_url(url: str, timeout: int = 6) -> Tuple[str, int | None, str]:
    """回傳 (url, http_status_or_none, status_tag)。"""
    from agents.agent4_auditor import classify_disallowed_url

    bad_reason, _ = classify_disallowed_url(url)
    if bad_reason == "broken_url":
        return url, None, "disallowed_url"

    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                code = resp.getcode()
                content_type = str(resp.headers.get("Content-Type", "")).lower().split(";")[0].strip()
                if content_type.startswith("image/"):
                    return url, code, "image_url"
                final_url = resp.geturl() or url
                final_bad, final_label = classify_disallowed_url(final_url)
                if final_bad == "broken_url":
                    return url, code, "image_url" if "圖片" in final_label else "disallowed_url"
                return url, code, "ok" if code < 400 else "broken"
        except urllib.error.HTTPError as e:
            if e.code in (405, 403, 400) and method == "HEAD":
                continue
            # 403 常見於政府/防爬牆，不誤判為死連結；僅 404 / 410 視為明確失效
            if e.code in (404, 410):
                return url, e.code, "broken"
            return url, e.code, "warn"
        except Exception as e:
            if method == "HEAD":
                continue
            return url, None, f"error:{type(e).__name__}"
    return url, None, "warn"


def select_round_robin_urls(
    active_urls: List[str],
    last_checked_at: Dict[str, str],
    max_link_checks: int = 60,
) -> List[str]:
    """
    依最久未檢優先（未檢過優先，其次依 last_checked_at 由舊到新）挑選本批次巡檢網址，
    確保所有課程網址都能分批輪巡完畢，不再只固定檢查前 60 條。
    """
    unique_urls = list(dict.fromkeys(active_urls))
    indexed = list(enumerate(unique_urls))
    indexed.sort(key=lambda pair: (str(last_checked_at.get(pair[1], "")), pair[0]))
    ordered = [u for _, u in indexed]
    if max_link_checks and max_link_checks > 0:
        return ordered[:max_link_checks]
    return ordered


def run_lifecycle_and_link_guard(
    items: List[Dict[str, Any]],
    archive_dir: Path,
    link_health_path: Path,
    today_str: str,
    grace_days: int = 7,
    check_links: bool = False,
    max_link_checks: int = 60,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """
    執行過期封存與選擇性連結巡檢（分批輪完所有網址）。
    回傳：(active_items, expired_items, broken_quarantine, stats)
    """
    from agents.agent4_auditor import classify_disallowed_url

    active: List[Dict[str, Any]] = []
    expired: List[Dict[str, Any]] = []
    broken_quarantine: List[Dict[str, Any]] = []
    broken_count = 0

    for it in items:
        exp, reason = is_course_expired(it, today_str, grace_days=grace_days)
        if exp:
            rec = dict(it)
            rec["_expired_reason"] = reason
            expired.append(rec)
            continue
        bad_reason, bad_label = classify_disallowed_url(str(it.get("url", "")))
        if bad_reason:
            broken_quarantine.append({
                "reason": bad_reason,
                "reason_label": bad_label,
                "item": it,
            })
            broken_count += 1
            continue
        active.append(it)

    newly_archived = archive_expired_items(expired, archive_dir, today_str)

    checked_count = 0
    total_unique_urls = 0
    covered_urls = 0

    if check_links and active:
        prev_health = json.loads(link_health_path.read_text(encoding="utf-8")) if link_health_path.exists() else {}
        fail_counts: Dict[str, int] = dict(prev_health.get("fail_counts", {}))
        prev_last_checked: Dict[str, str] = dict(prev_health.get("last_checked_at", {}))

        all_unique_urls = list(dict.fromkeys(str(it["url"]) for it in active if str(it.get("url", "")).startswith("https://")))
        total_unique_urls = len(all_unique_urls)
        active_url_set = set(all_unique_urls)
        last_checked_at = {u: ts for u, ts in prev_last_checked.items() if u in active_url_set}

        batch_urls = select_round_robin_urls(all_unique_urls, last_checked_at, max_link_checks=max_link_checks)
        checked_at_iso = datetime.now(TZ_TW).isoformat(timespec="seconds")

        results: Dict[str, Tuple[int | None, str]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            for url, code, tag in ex.map(_probe_url, batch_urls):
                results[url] = (code, tag)
                checked_count += 1
                last_checked_at[url] = checked_at_iso
                if tag == "broken":
                    fail_counts[url] = fail_counts.get(url, 0) + 1
                elif tag == "ok":
                    fail_counts.pop(url, None)

        still_active: List[Dict[str, Any]] = []
        for it in active:
            u = str(it.get("url", ""))
            code, tag = results.get(u, (None, ""))
            if tag == "image_url":
                broken_quarantine.append({
                    "reason": "broken_url",
                    "reason_label": "官方連結指向圖片檔（非課程頁）",
                    "item": it,
                })
                broken_count += 1
                last_checked_at.pop(u, None)
            elif tag == "disallowed_url":
                broken_quarantine.append({
                    "reason": "broken_url",
                    "reason_label": "連結為臨時轉址網址（非官方課程頁）",
                    "item": it,
                })
                broken_count += 1
                last_checked_at.pop(u, None)
            elif fail_counts.get(u, 0) >= 2:
                broken_quarantine.append({
                    "reason": "broken_url",
                    "reason_label": f"官方連結連續失效（HTTP {code or 404}）",
                    "item": it,
                })
                broken_count += 1
            else:
                still_active.append(it)
        active = still_active

        # 僅保留仍存在於前台或失敗追蹤中的網址，避免健康檔案無限膨脹
        remaining_url_set = {str(it.get("url", "")) for it in active}
        last_checked_at = {u: ts for u, ts in last_checked_at.items() if u in remaining_url_set}
        fail_counts = {u: cnt for u, cnt in fail_counts.items() if u in remaining_url_set or cnt >= 2}
        covered_urls = len(last_checked_at)

        link_health_path.parent.mkdir(parents=True, exist_ok=True)
        link_health_path.write_text(json.dumps({
            "checked_at": checked_at_iso,
            "checked_urls": checked_count,
            "total_unique_urls": len(remaining_url_set),
            "covered_urls": covered_urls,
            "broken_flagged": broken_count,
            "fail_counts": fail_counts,
            "last_checked_at": last_checked_at,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    stats = {
        "expired_removed": len(expired),
        "newly_archived": newly_archived,
        "links_checked": checked_count,
        "total_unique_urls": total_unique_urls,
        "covered_urls": covered_urls,
        "broken_quarantined": broken_count,
    }
    return active, expired, broken_quarantine, stats
