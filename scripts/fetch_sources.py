#!/usr/bin/env python3
"""
銀家長照課程自動蒐集腳本 v2（10 桶分區分題精準抓課版）
- 透過 GEMINI_API_KEY + Google Search Grounding 分 10 個專題桶並行蒐集台灣最新長照課程
- 自動去重、產生防碰撞穩定 ID、正規化分類／縣市／費用欄位，確保與 index.html 及 merge_and_qa.py 100% 相容
- 單次執行僅耗 10 次 Search Grounding 額度（遠低於付費層級每月 5,000 次免費額度）
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
from agents.agent4_auditor import classify_disallowed_url

STAGING_PATH = ROOT / "data" / "staging_courses.json"
CURRENT_PATH = ROOT / "data" / "auto_courses.json"
TZ_TW = timezone(timedelta(hours=8))

DEFAULT_MODELS = ("gemini-3.5-flash-lite", "gemini-3.8-flash")

VALID_CATEGORIES = {
    "照服員資格訓練",
    "長照小卡120點積分",
    "特殊訓練加給",
    "技能檢定與衝刺班",
}

VALID_FUNDINGS = {"公費補助", "免費", "自費", "隨班附讀", "官方檢定"}

# 10 個分區分題精準查詢桶（每桶目標 10–15 筆，單次執行預期產出 80–120+ 筆不重複真實課程）
SEARCH_BUCKETS = [
    {
        "code": "b01_north_caregiver",
        "label": "北北基桃・照服員資格訓練（公費／自費）",
        "default_category": "照服員資格訓練",
        "focus": (
            "請聚焦【台北市、新北市、基隆市、桃園市、新竹縣市】未來 6 個月內最新開辦的「照顧服務員訓練班（90小時實體或核心50h+實習40h）」，"
            "優先搜尋台灣就業通（ojt.wda.gov.tw / its.taiwanjobs.gov.tw）、各縣市勞工局／職訓中心委訓班、紅十字會、醫院與長照協會簡章。"
        ),
    },
    {
        "code": "b02_central_caregiver",
        "label": "中彰投苗・照服員資格訓練（公費／自費）",
        "default_category": "照服員資格訓練",
        "focus": (
            "請聚焦【台中市、彰化縣、南投縣、苗栗縣、雲林縣】未來 6 個月內最新開辦的「照顧服務員訓練班（公費補助80%-100%或自費專班）」，"
            "優先搜尋台灣就業通、台中／彰化／南投勞工局委訓與中部醫院／大學推廣部簡章。"
        ),
    },
    {
        "code": "b03_south_east_caregiver",
        "label": "南高屏嘉花東・照服員資格訓練",
        "default_category": "照服員資格訓練",
        "focus": (
            "請聚焦【嘉義縣市、台南市、高雄市、屏東縣、宜蘭縣、花蓮縣、台東縣】未來 6 個月內最新開辦的「照顧服務員訓練班（公費／自費／隨班附讀）」，"
            "優先搜尋台灣就業通、南部與東部勞工局／衛生局委訓單位與醫院簡章。"
        ),
    },
    {
        "code": "b04_beclass_credits",
        "label": "BeClass 高密度・120點長照繼續教育積分課",
        "default_category": "長照小卡120點積分",
        "focus": (
            "請優先搜尋 beclass.com 上未來 6 個月內最新開放報名的「長照積分／長照人員繼續教育課程」（實體或線上同步直播），"
            "涵蓋專業課程、品質、倫理、法規與綜合積分班，務必附上真實 beclass.com 報名網址。"
        ),
    },
    {
        "code": "b05_live_online_credits",
        "label": "線上同步直播 ＆ 協會常駐 120 點積分課",
        "default_category": "長照小卡120點積分",
        "focus": (
            "請聚焦未來 6 個月內全台各長照協會、護理師公會、居服聯盟或 KKTIX／Accupass 開辦的「線上同步視訊直播（視同實體，不占80點網路上限）」"
            "以及衛福部長照專業人員數位學習平臺（ltc-learning.org）免費網路積分課程。"
        ),
    },
    {
        "code": "b06_mandatory_culture",
        "label": "原住民族／多元族群文化 ＆ 四項必修積分專班",
        "default_category": "長照小卡120點積分",
        "focus": (
            "請專攻未來 6 個月內台灣開辦的「原住民族文化安全（原民積分）」、「多元族群文化敏感度（多元積分）」及「四項必修（消防安全、緊急應變、感染管制、性別敏感度）」長照繼續教育積分課程（實體與線上皆可）。"
        ),
    },
    {
        "code": "b07_dementia_disability",
        "label": "失智症 20h ＆ 身心障礙 20h 特殊訓練",
        "default_category": "特殊訓練加給",
        "focus": (
            "請聚焦未來 6 個月內全台各縣市失智共照中心、醫院、台灣失智症協會、伊甸／育成／心路等單位開辦的「失智症照顧服務 20 小時訓練課程」與「身心障礙支持服務核心課程 20 小時（身障特殊訓）」。"
        ),
    },
    {
        "code": "b08_ba08_specialty",
        "label": "BA08 足部照護・口腔抽吸・安寧／預防延緩失能",
        "default_category": "特殊訓練加給",
        "focus": (
            "請聚焦未來 6 個月內台灣開辦的長照進階與特殊訓練：BA08 足部照護（10h）、口腔照護／氣切抽吸、安寧緩和照護、預防及延緩失能照護指導員（10-12h）師資培訓班。"
        ),
    },
    {
        "code": "b09_supervisor_casemanager",
        "label": "居督 20h・A 個管 26h・照專・Level I 專業訓練",
        "default_category": "特殊訓練加給",
        "focus": (
            "請聚焦未來 6 個月內各縣市衛生局、大學推廣部、KKTIX 與長照協會開辦的「居家服務督導員資格訓練（20小時）」、「社區整合型服務中心 A 個管人員資格訓練（26小時）」、「照顧管理專員訓練」及「Level I 共同訓練課程」。"
        ),
    },
    {
        "code": "b10_certification_exam",
        "label": "單一級照服員技術士檢定・即測即評・術科衝刺班",
        "default_category": "技能檢定與衝刺班",
        "focus": (
            "請聚焦未來 6 個月內勞動部「照顧服務員單一級技術士」全國技能檢定梯次、各縣市「即測即評及發證」檢定梯次，以及全台各協會／大學開辦的「照服員單一級術科衝刺班／考照加強班」。"
        ),
    },
]

BUCKET_PROMPT_TEMPLATE = """你是台灣長照教育資料工程師。今天日期為 {today}。
請使用 Google Search 搜尋工具，針對以下主題蒐集 **10 至 15 筆** 未來 6 個月內（或全年度常態開放）台灣最新、真實存在且附帶可驗證官方／報名網址（必須是 https:// 開頭，嚴禁捏造網址）的課程或檢定資訊：

【本次搜尋主題】
{focus}

【嚴格輸出規範】
1. 只輸出純 JSON 陣列（不要加 ```json 或任何解釋文字）。
2. 每筆物件必須包含以下所有欄位：
   - title: 課程／檢定完整名稱（精確含期別或縣市）
   - category: 只能從以下 4 個值擇一：「照服員資格訓練」、「長照小卡120點積分」、「特殊訓練加給」、「技能檢定與衝刺班」（本主題建議用「{default_category}」）
   - funding: 只能從以下 5 個值擇一：「公費補助」、「免費」、「自費」、「隨班附讀」、「官方檢定」
   - city: 台灣縣市名稱（請統一用「台」字如「台北市」「新北市」「台中市」「台南市」「高雄市」「桃園市」「線上／不限」「全台各考區」）
   - district: 區／地點或線上平台說明
   - month: 開課或報名月份，格式 YYYY-MM（例如 "2027-01"）或 "YEAR_ROUND"
   - sortDate: 排序用日期 YYYY-MM-DD（全年度常駐可填 "{today}"）
   - dateText: 簡明開課／檢定日期文字
   - deadline: 報名截止說明文字
   - deadline_date: YYYY-MM-DD 格式之報名截止日，若無明確截止日填 null
   - feeNum: 數字費用（免費填 0，自費填整數新台幣金額）
   - feeText: 費用與補助簡明說明
   - hoursOrCredits: 時數、積分點數或證照說明（例如 "90小時"、"長照積分 12 點"、"失智特殊訓 20 小時"）
   - organizer: 主辦／辦訓單位完整名稱
   - mode: 授課型態（例如 "實體訓練"、"線上同步直播"、"網路預錄課"、"全國檢定"）
   - status: 狀態（"報名中"、"即將開始"、"常態開放"、"即將截止"、"官方公告"）
   - tags: 2–4 個簡短關鍵字陣列
   - summary: 1–2 句課程亮點摘要
   - url: 真實可開啟之 https:// 官方簡章或報名網址（嚴禁填寫 vertexaisearch.cloud.google.com/grounding-api-redirect 等臨時轉址網址，亦不可填寫 .jpg/.png/.webp 或 app_show_course_picture.php 等圖片網址；找不到官方頁請略過該筆，不可猜測網址）
"""


def recover_json_array(raw_text: str):
    text = raw_text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return data
    except json.JSONDecodeError:
        pass
    start = text.find("[")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidate = text[start : end + 1] + "]"
        try:
            data = json.loads(candidate)
            if isinstance(data, list):
                return data
        except json.JSONDecodeError:
            pass
    raise ValueError("無法解析 Gemini 回傳之 JSON 陣列")


def normalize_city(raw_city: str) -> str:
    c = str(raw_city or "").strip().replace("臺", "台")
    if not c:
        return "線上／不限"
    if any(k in c for k in ("線上", "網路", "不限", "數位")):
        return "線上／不限"
    if any(k in c for k in ("全台", "全國", "各考區")):
        return "全台各考區"
    return c


def normalize_category(raw_cat: str, default_cat: str) -> str:
    c = str(raw_cat or "").strip()
    if c in VALID_CATEGORIES:
        return c
    if "照服員" in c and "檢定" not in c:
        return "照服員資格訓練"
    if "積分" in c or "120" in c or "繼續教育" in c:
        return "長照小卡120點積分"
    if "檢定" in c or "技術士" in c or "衝刺" in c:
        return "技能檢定與衝刺班"
    if any(k in c for k in ("失智", "身障", "居督", "個管", "照專", "特殊", "足部", "失能")):
        return "特殊訓練加給"
    return default_cat


def normalize_funding(raw_funding: str) -> str:
    f = str(raw_funding or "").strip()
    if f in VALID_FUNDINGS:
        return f
    if "免費" in f or "0元" in f:
        return "免費"
    if "補助" in f or "公費" in f:
        return "公費補助"
    if "隨班" in f:
        return "隨班附讀"
    if "檢定" in f or "官方" in f:
        return "官方檢定"
    return "自費"


def clean_item(raw: dict, bucket_code: str, default_cat: str, today: str):
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()
    organizer = str(raw.get("organizer") or "").strip()
    url = str(raw.get("url") or "").strip()
    if not title or not organizer or not url.startswith("https://"):
        return None
    bad_reason, bad_label = classify_disallowed_url(url)
    if bad_reason:
        print(f"[fetch_sources][{bucket_code}] 擋下異常網址（{bad_label}）：{title} -> {url[:100]}", file=sys.stderr)
        return None

    sort_date = str(raw.get("sortDate") or today).strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", sort_date):
        sort_date = today

    month = str(raw.get("month") or "").strip()
    if not (month == "YEAR_ROUND" or re.match(r"^\d{4}-\d{2}$", month)):
        month = sort_date[:7]

    dl_date = raw.get("deadline_date")
    if dl_date and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(dl_date).strip()):
        dl_date = None

    try:
        fee_num = int(float(raw.get("feeNum") or 0))
    except (TypeError, ValueError):
        fee_num = 0

    sig = f"{title}|{organizer}|{sort_date}".encode("utf-8")
    stable_id = f"auto-{bucket_code[:3]}-{hashlib.sha1(sig).hexdigest()[:8]}"

    tags = raw.get("tags")
    if not isinstance(tags, list):
        tags = []
    tags = [str(t).strip() for t in tags if str(t).strip()][:5]

    return {
        "id": stable_id,
        "section": "training",
        "title": title,
        "category": normalize_category(raw.get("category"), default_cat),
        "funding": normalize_funding(raw.get("funding")),
        "city": normalize_city(raw.get("city")),
        "district": str(raw.get("district") or "詳見簡章").strip(),
        "month": month,
        "sortDate": sort_date,
        "dateText": str(raw.get("dateText") or sort_date).strip(),
        "deadline": str(raw.get("deadline") or "額滿為止／依簡章公告").strip(),
        "deadline_date": dl_date,
        "feeNum": max(0, fee_num),
        "feeText": str(raw.get("feeText") or ("免費" if fee_num == 0 else f"NT${fee_num:,}")).strip(),
        "hoursOrCredits": str(raw.get("hoursOrCredits") or "依簡章公告").strip(),
        "organizer": organizer,
        "institution_id": None,
        "mode": str(raw.get("mode") or "實體／線上詳見簡章").strip(),
        "status": str(raw.get("status") or "報名中").strip(),
        "sourceType": "auto",
        "pinned": False,
        "hidden": False,
        "tags": tags,
        "summary": str(raw.get("summary") or f"{organizer} 開辦之{title}，詳情請見官方報名簡章。").strip(),
        "url": url,
        "last_verified_at": today,
    }


def call_gemini_model(api_key: str, model: str, prompt: str):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"maxOutputTokens": 16384},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    parts = body.get("candidates", [{}])[0].get("content", {}).get("parts", [])
    full_text = "".join(p.get("text", "") for p in parts if "text" in p)
    return recover_json_array(full_text)


def fetch_bucket(api_key: str, bucket: dict, today: str, models: tuple):
    prompt = BUCKET_PROMPT_TEMPLATE.format(
        today=today,
        focus=bucket["focus"],
        default_category=bucket["default_category"],
    )
    last_err = None
    for model in models:
        try:
            raw_list = call_gemini_model(api_key, model, prompt)
            cleaned = []
            for raw in raw_list:
                item = clean_item(raw, bucket["code"], bucket["default_category"], today)
                if item:
                    cleaned.append(item)
            return cleaned, model
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:400]
            print(f"[fetch_sources][{bucket['code']}] 模型 {model} HTTP {exc.code}: {err_body}", file=sys.stderr)
            last_err = exc
            if exc.code in (404, 429, 503):
                continue
            break
        except Exception as exc:
            print(f"[fetch_sources][{bucket['code']}] 模型 {model} 例外：{exc}", file=sys.stderr)
            last_err = exc
            continue
    print(f"[fetch_sources][{bucket['code']}] 略過此桶，最後錯誤：{last_err}", file=sys.stderr)
    return [], None


def fetch_all_buckets(api_key: str, max_buckets: int = 0, sleep_sec: float = 2.5):
    today = datetime.now(TZ_TW).strftime("%Y-%m-%d")
    override = os.environ.get("GEMINI_MODEL", "").strip()
    models = tuple(dict.fromkeys(((override,) + DEFAULT_MODELS) if override else DEFAULT_MODELS))

    buckets = SEARCH_BUCKETS[:max_buckets] if max_buckets > 0 else SEARCH_BUCKETS
    all_items = []
    seen_keys = set()
    seen_urls = set()
    succeeded_buckets = 0

    for idx, bucket in enumerate(buckets, 1):
        print(f"[fetch_sources] ({idx}/{len(buckets)}) 執行查詢桶：{bucket['label']}...")
        items, used_model = fetch_bucket(api_key, bucket, today, models)
        if used_model:
            succeeded_buckets += 1
        added = 0
        for item in items:
            key = (item["title"], item["organizer"], item["sortDate"])
            url_key = item["url"].split("?utm_")[0].rstrip("/")
            if key in seen_keys or url_key in seen_urls:
                continue
            seen_keys.add(key)
            seen_urls.add(url_key)
            all_items.append(item)
            added += 1
        print(f"[fetch_sources]   → 取得 {len(items)} 筆，去重後新增 {added} 筆（模型：{used_model or '失敗'}）")
        if idx < len(buckets) and sleep_sec > 0:
            time.sleep(sleep_sec)

    if succeeded_buckets == 0:
        raise RuntimeError("所有查詢桶皆呼叫失敗，無法更新課程資料")
    return all_items, succeeded_buckets, len(buckets)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="僅驗證環境，不呼叫外部 API")
    parser.add_argument("--buckets", type=int, default=0, help="限制執行前 N 個查詢桶（0 表示全部 10 桶）")
    parser.add_argument("--sleep", type=float, default=2.5, help="每桶間隔秒數，避免觸發頻率限制")
    args = parser.parse_args()

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if args.dry_run or not api_key:
        print(f"[fetch_sources] dry-run 或未設定 GEMINI_API_KEY（已定義 {len(SEARCH_BUCKETS)} 個查詢桶），沿用現有 auto_courses.json 至 staging。")
        if CURRENT_PATH.exists():
            STAGING_PATH.write_text(CURRENT_PATH.read_text(encoding="utf-8"), encoding="utf-8")
        return 0

    try:
        items, ok_cnt, total_cnt = fetch_all_buckets(api_key, max_buckets=args.buckets, sleep_sec=args.sleep)
        STAGING_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[fetch_sources] 完成！成功執行 {ok_cnt}/{total_cnt} 桶，共抽取 {len(items)} 筆不重複課程至 {STAGING_PATH}")
        return 0
    except Exception as exc:
        print(f"[fetch_sources] 擷取失敗：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
