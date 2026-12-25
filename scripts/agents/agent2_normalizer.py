#!/usr/bin/env python3
"""
Agent 2｜正規化與雙階段語意去重專員（Normalizer & Deduplicator）
1. 欄位正規化：
   - 強制導正 4 大合法分類（防止「照顧服務員單一級技術士技能檢定」等漂移分類污染前台）
   - 正規化費用類型、縣市（臺→台）、月份格式（YYYY-MM / YEAR_ROUND）與金額顯示
2. 雙階段去重：
   - 第一階段（結構指紋）：
     * 全國技能檢定專屬標準鍵（年度＋梯次＋職類，徹底合併「116年第一梯次」與「116年度全國第 1 梯次」等重複項）
     * 同主辦單位＋同開課日（或 3 天內）高相似度分群
     * 同縣市＋同開課日高相似度分群
   - 第二階段（品質擇優與疑似重複隔離）：
     * 高度重複（sim >= 0.55 或同檢定鍵）：自動擇優保留資訊最完整的一筆，並寫入去重日誌
     * 中度疑似重複（0.40 <= sim < 0.55）：送入隔離區供站長於 admin.html 審核
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Dict, List, Tuple, Any

VALID_CATEGORIES = (
    "照服員資格訓練",
    "長照小卡120點積分",
    "特殊訓練加給",
    "技能檢定與衝刺班",
)

VALID_FUNDINGS = ("公費補助", "免費", "自費", "隨班附讀", "官方檢定")

CN_NUM_MAP = {
    "一": "1", "二": "2", "三": "3", "四": "4", "五": "5",
    "六": "6", "七": "7", "八": "8", "九": "9", "十": "10",
    "１": "1", "２": "2", "３": "3", "４": "4", "５": "5",
    "６": "6", "７": "7", "８": "8", "９": "9", "０": "0",
}


def normalize_text_for_match(s: str) -> str:
    if not s:
        return ""
    out = s.strip().lower()
    out = out.replace("臺", "台").replace("年度", "年")
    for k, v in CN_NUM_MAP.items():
        out = out.replace(k, v)
    out = re.sub(r"第\s*(\d+)\s*梯次?", r"第\1梯", out)
    out = re.sub(r"第\s*(\d+)\s*期", r"第\1期", out)
    out = re.sub(r"[\s\-_/（）()【】\[\]：:・·、，,。!！?？~～]+", "", out)
    return out


def normalize_category(item: Dict[str, Any]) -> Tuple[str, bool]:
    """回傳 (合法分類, 是否經過自動校正)。"""
    raw = str(item.get("category", "")).strip()
    if raw in VALID_CATEGORIES:
        return raw, False

    hay = f"{raw} {item.get('title', '')} {' '.join(item.get('tags') or [])}"
    if any(k in hay for k in ("技能檢定", "技術士", "衝刺班", "即測即評", "術科")):
        return "技能檢定與衝刺班", True
    if any(k in hay for k in ("120", "積分", "繼續教育", "換證", "長照小卡")):
        return "長照小卡120點積分", True
    if any(k in hay for k in ("失智", "身心障礙", "BA08", "足部", "特殊訓練", "加給", "原民", "多元族群", "居督", "個管")):
        return "特殊訓練加給", True
    if any(k in hay for k in ("照服員", "照顧服務員", "資格訓練", "核心課程", "核心班")):
        return "照服員資格訓練", True
    return raw, False


def normalize_funding(item: Dict[str, Any]) -> str:
    raw = str(item.get("funding", "")).strip()
    if raw in VALID_FUNDINGS:
        return raw
    hay = f"{raw} {item.get('feeText', '')} {item.get('title', '')}"
    if "檢定" in hay and ("勞動部" in str(item.get("organizer", "")) or "官方" in raw):
        return "官方檢定"
    if "公費" in hay or "補助" in hay or "職前" in hay:
        return "公費補助"
    if "免費" in hay or item.get("feeNum") == 0:
        return "免費"
    if "隨班附讀" in hay:
        return "隨班附讀"
    return "自費"


def normalize_city(city: str) -> str:
    c = str(city or "").strip().replace("臺", "台")
    if not c:
        return "線上／不限"
    return c


def normalize_fee_text(fee_text: str) -> str:
    if not fee_text:
        return ""
    s = str(fee_text).strip()
    # 統一「新台幣 2,600 元」→「NT$2,600」風格（僅替換明確金額格式，不破壞說明）
    s = re.sub(r"新台幣\s*([0-9,]+)\s*元", r"NT$\1", s)
    s = re.sub(r"NT\$\s+([0-9,]+)", r"NT$\1", s)
    return s


CREDIT_RANGE_RE = re.compile(r"\d+(?:\.\d+)?\s*[-~～–—至到、/／]\s*\d+(?:\.\d+)?\s*(?:點|積分)")
CREDIT_CANDIDATE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:點|積分)")
CREDIT_BAD_AFTER_RE = re.compile(
    r"^\s*(?:以上|以下|上限|起|左右|不等|以內|內|申請中|[+＋](?=\s*(?:$|[/／,，;；)）]))|[（(][^）)]*(?:申請中|預計|預估)[^）)]*[）)])"
)
CREDIT_BAD_BEFORE_SEG_RE = re.compile(
    r"(?:上限|不占|不佔|最多|最高|至少|超過|未滿|約|預計|預估|申請中)|達\s*$"
)
CREDIT_SEG_SPLIT_RE = re.compile(r"[/／,，;；(（)）]")


def extract_credit_points(hours_or_credits: Any) -> int | float | None:
    """
    由 hoursOrCredits 擷取明確單一積分數值（數字或 None）。
    與前端 index.html extractCreditPoints() 維持完全一致規則：
    - 明確單一數字（例：長照積分 1.54 點、長照積分 10 點（視同實體不占80點上限））→ 數值
    - 範圍、以上／以下、上限、申請中／預計、純時數、無數字或多組數字 → None（寧可不顯示，不可猜）
    """
    if hours_or_credits is None:
        return None
    s = str(hours_or_credits).strip()
    if not s or CREDIT_RANGE_RE.search(s):
        return None

    found: List[int | float] = []
    for m in CREDIT_CANDIDATE_RE.finditer(s):
        start, end = m.start(), m.end()
        if start > 0 and s[start - 1] in ".0123456789":
            continue
        if CREDIT_BAD_AFTER_RE.match(s[end:]):
            continue
        seg_before = CREDIT_SEG_SPLIT_RE.split(s[:start])[-1]
        if CREDIT_BAD_BEFORE_SEG_RE.search(seg_before):
            continue
        try:
            val = float(m.group(1))
        except ValueError:
            continue
        if val <= 0:
            continue
        found.append(int(val) if val.is_integer() else val)

    return found[0] if len(found) == 1 else None


def normalize_item(item: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """正規化單筆課程，回傳 (normalized_item, notes)。"""
    it = dict(item)
    notes: List[str] = []

    cat, corrected = normalize_category(it)
    if corrected:
        notes.append(f"分類自動校正：{it.get('category')} → {cat}")
    it["category"] = cat
    it["funding"] = normalize_funding(it)
    it["city"] = normalize_city(it.get("city", ""))
    if it.get("feeText"):
        it["feeText"] = normalize_fee_text(it["feeText"])

    # 確保 month 格式正確
    month = str(it.get("month", "")).strip()
    sort_date = str(it.get("sortDate", "")).strip()
    if month != "YEAR_ROUND" and not re.match(r"^\d{4}-\d{2}$", month):
        if re.match(r"^\d{4}-\d{2}-\d{2}$", sort_date):
            it["month"] = sort_date[:7]
            notes.append(f"月份由 sortDate 補齊：{it['month']}")

    it["creditPoints"] = extract_credit_points(it.get("hoursOrCredits"))

    it.setdefault("section", "training")
    it.setdefault("institution_id", None)
    it.setdefault("sourceType", "auto")
    it.setdefault("pinned", False)
    it.setdefault("hidden", False)
    it.setdefault("tags", [])
    return it, notes


def extract_national_exam_key(item: Dict[str, Any]) -> str | None:
    """
    辨識「勞動部全國技術士技能檢定（照顧服務員單一級）」標準鍵。
    避免因標題寫法差異（116年/116年度、第1梯次/第一梯次）造成同一場考試重複收錄。
    """
    title_norm = normalize_text_for_match(str(item.get("title", "")))
    org_norm = normalize_text_for_match(str(item.get("organizer", "")))
    funding = str(item.get("funding", ""))

    # 僅針對官方全國技能檢定（不含各單位自辦衝刺班或即測即評常態班）
    if "衝刺" in title_norm or "加強班" in title_norm or "即測即評" in title_norm:
        return None
    if not ("技能檢定" in title_norm and ("照顧服務員" in title_norm or "照服員" in title_norm)):
        return None
    if not (funding == "官方檢定" or "技能檢定中心" in org_norm or "勞動部" in org_norm):
        return None

    m_year = re.search(r"(11\d|202\d)年", title_norm)
    m_batch = re.search(r"第([1-3])梯", title_norm)
    if m_year and m_batch:
        year = m_year.group(1)
        if year.startswith("20"):
            year = str(int(year) - 1911)
        return f"national-exam:{year}:batch-{m_batch.group(1)}"
    return None


def char_bigrams(s: str) -> set:
    if len(s) < 2:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def title_similarity(t1: str, t2: str) -> float:
    n1 = normalize_text_for_match(t1)
    n2 = normalize_text_for_match(t2)
    if not n1 or not n2:
        return 0.0
    if n1 == n2:
        return 1.0
    b1, b2 = char_bigrams(n1), char_bigrams(n2)
    union = b1 | b2
    return len(b1 & b2) / len(union) if union else 0.0


def date_diff_days(d1: str, d2: str) -> int | None:
    try:
        dt1 = datetime.strptime(d1[:10], "%Y-%m-%d").date()
        dt2 = datetime.strptime(d2[:10], "%Y-%m-%d").date()
        return abs((dt1 - dt2).days)
    except Exception:
        return None


def quality_score(item: Dict[str, Any]) -> Tuple[int, int, int, int]:
    """
    同群組重複課程擇優評分（越高越優先保留為主筆）：
    1. 精選/人工維護 ID (c- / m-) 優先
    2. 具備 deadline_date 與 hoursOrCredits
    3. summary 長度較完整
    4. URL 長度較具體（非僅首頁）
    """
    iid = str(item.get("id", ""))
    curated = 2 if (iid.startswith("c-") or iid.startswith("m-") or item.get("sourceType") == "manual") else 0
    has_fields = int(bool(item.get("deadline_date"))) + int(bool(item.get("hoursOrCredits"))) + int(bool(item.get("feeText")))
    summary_len = len(str(item.get("summary", "")))
    url_len = len(str(item.get("url", "")))
    return (curated, has_fields, summary_len, url_len)


def run_normalizer_and_dedup(
    items: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """
    執行正規化與雙階段去重。
    回傳：(kept_items, dedup_log, quarantine_candidates, stats)
    """
    normalized_items: List[Dict[str, Any]] = []
    quarantine_candidates: List[Dict[str, Any]] = []
    corrected_categories = 0

    for raw in items:
        it, notes = normalize_item(raw)
        if any("分類自動校正" in n for n in notes):
            corrected_categories += 1
        if it.get("category") not in VALID_CATEGORIES:
            quarantine_candidates.append({
                "reason": "invalid_category",
                "reason_label": f"無法辨識的課程分類（{it.get('category')}）",
                "item": it,
            })
            continue
        normalized_items.append(it)

    # 先依品質分數排序，確保保留最完整的主筆
    ranked = sorted(normalized_items, key=quality_score, reverse=True)

    kept: List[Dict[str, Any]] = []
    dedup_log: List[Dict[str, Any]] = []
    seen_ids = set()
    seen_exam_keys: Dict[str, Dict[str, Any]] = {}

    for cand in ranked:
        cid = str(cand.get("id", "")).strip()
        if cid in seen_ids:
            continue

        # 1) 全國技能檢定標準鍵去重
        exam_key = extract_national_exam_key(cand)
        if exam_key and exam_key in seen_exam_keys:
            master = seen_exam_keys[exam_key]
            dedup_log.append({
                "rule": "national_exam_key",
                "key": exam_key,
                "kept_id": master["id"],
                "kept_title": master["title"],
                "dropped_id": cid,
                "dropped_title": cand["title"],
            })
            continue

        # 2) 結構＋語意雙層比對
        merged_into = None
        merge_rule = ""
        merge_sim = 0.0
        suspected_match = None
        suspected_sim = 0.0

        c_org = normalize_text_for_match(str(cand.get("organizer", "")))
        c_city = normalize_city(cand.get("city", ""))
        c_date = str(cand.get("sortDate", ""))
        c_title = str(cand.get("title", ""))

        for existing in kept:
            e_org = normalize_text_for_match(str(existing.get("organizer", "")))
            e_city = normalize_city(existing.get("city", ""))
            e_date = str(existing.get("sortDate", ""))
            e_title = str(existing.get("title", ""))

            sim = title_similarity(c_title, e_title)
            ddiff = date_diff_days(c_date, e_date)
            same_org = bool(c_org and e_org and (c_org == e_org or c_org in e_org or e_org in c_org))
            same_city = (c_city == e_city)

            # 明確重複條件
            if sim >= 0.86 and (ddiff is None or ddiff <= 7):
                merged_into, merge_rule, merge_sim = existing, "high_title_similarity", sim
                break
            if same_org and (ddiff is not None and ddiff <= 3) and sim >= 0.50:
                merged_into, merge_rule, merge_sim = existing, "same_org_and_date", sim
                break
            if same_city and (ddiff is not None and ddiff == 0) and sim >= 0.58:
                merged_into, merge_rule, merge_sim = existing, "same_city_and_date", sim
                break

            # 中度疑似重複：記錄下來送隔離區由站長確認（不自動刪除，避免誤殺不同梯次）
            if same_org and (ddiff is not None and ddiff <= 3) and 0.38 <= sim < 0.50:
                if sim > suspected_sim:
                    suspected_match, suspected_sim = existing, sim

        if merged_into is not None:
            dedup_log.append({
                "rule": merge_rule,
                "similarity": round(merge_sim, 3),
                "kept_id": merged_into["id"],
                "kept_title": merged_into["title"],
                "dropped_id": cid,
                "dropped_title": cand["title"],
            })
            continue

        if suspected_match is not None:
            quarantine_candidates.append({
                "reason": "suspected_duplicate",
                "reason_label": f"疑似重複課程（相似度 {int(suspected_sim * 100)}%）",
                "similarity": round(suspected_sim, 3),
                "matched_with": {
                    "id": suspected_match["id"],
                    "title": suspected_match["title"],
                    "organizer": suspected_match["organizer"],
                    "sortDate": suspected_match["sortDate"],
                    "url": suspected_match["url"],
                },
                "item": cand,
            })
            # 疑似重複項目暫不直接下架或暫先隔離：這裡送入隔離區待審核，避免前台髒亂
            continue

        seen_ids.add(cid)
        if exam_key:
            seen_exam_keys[exam_key] = cand
        kept.append(cand)

    # 最後依 sortDate 排序保持穩定輸出
    kept.sort(key=lambda x: (x.get("month") == "YEAR_ROUND", str(x.get("sortDate", "9999-12-31")), str(x.get("id", ""))))

    stats = {
        "input_count": len(items),
        "output_count": len(kept),
        "merged_duplicates": len(dedup_log),
        "corrected_categories": corrected_categories,
        "quarantined_by_agent2": len(quarantine_candidates),
    }
    return kept, dedup_log, quarantine_candidates, stats
