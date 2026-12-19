#!/usr/bin/env python3
"""
銀家長照課程自動蒐集腳本（對齊 ltc-daily 的 Gemini 結構化抽取架構）
支援透過 GEMINI_API_KEY + Google Search Grounding 擷取最新台灣長照職訓、120點積分、特殊訓練與單一級檢定資訊。
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGING_PATH = ROOT / "data" / "staging_courses.json"
CURRENT_PATH = ROOT / "data" / "auto_courses.json"
TZ_TW = timezone(timedelta(hours=8))

DEFAULT_MODELS = ("gemini-3.5-flash-lite", "gemini-3.8-flash")

PROMPT_TEMPLATE = """你是台灣長照教育資料工程師。請根據今天日期（{today}），利用搜尋工具蒐集未來 6 個月內台灣最新、真實且附帶可驗證官方網址的長照課程與考試資訊，涵蓋：
1. 照服員資格訓練（公費補助／自費／隨班附讀，特別是六都與台灣就業通）
2. 長照小卡 120 點繼續教育積分（實體／線上同步直播／衛福部免費網路積分，含四項必修與原民多元文化）
3. 特殊訓練加給（失智20h、身障20h、足部照護10h、口腔抽吸16h）
4. 照顧服務員單一級技術士技能檢定（全國梯次、即測即評與術科衝刺班）

請只輸出純 JSON 陣列（不要加 markdown 圍欄），每筆物件必須包含以下欄位：
id, section("training"), title, category, funding, city, district, month(YYYY-MM或YEAR_ROUND), sortDate(YYYY-MM-DD), dateText, deadline, deadline_date(YYYY-MM-DD或null), feeNum(整數), feeText, hoursOrCredits, organizer, institution_id(null), mode, status, sourceType("auto"), pinned(false), hidden(false), tags(字串陣列), summary, url(必須為真實 https:// 網址), last_verified_at("{today}").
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
    # Truncation recovery: find last complete object '}'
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


def call_gemini_model(api_key: str, model: str, today: str):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": PROMPT_TEMPLATE.format(today=today)}]}],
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


def fetch_via_gemini(api_key: str):
    today = datetime.now(TZ_TW).strftime("%Y-%m-%d")
    override = os.environ.get("GEMINI_MODEL", "").strip()
    models = (override,) + DEFAULT_MODELS if override else DEFAULT_MODELS

    last_err = None
    for model in dict.fromkeys(models):
        try:
            print(f"[fetch_sources] 嘗試呼叫模型：{model}")
            return call_gemini_model(api_key, model, today)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
            print(f"[fetch_sources] 模型 {model} 失敗 (HTTP {exc.code}): {err_body}", file=sys.stderr)
            last_err = exc
            if exc.code in (404, 429, 503):
                continue
            raise
        except Exception as exc:
            print(f"[fetch_sources] 模型 {model} 例外：{exc}", file=sys.stderr)
            last_err = exc
            continue
    raise RuntimeError(f"所有候選模型皆呼叫失敗，最後錯誤：{last_err}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="僅驗證環境，不呼叫外部 API")
    args = parser.parse_args()

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if args.dry_run or not api_key:
        print("[fetch_sources] dry-run 或未設定 GEMINI_API_KEY，沿用現有 auto_courses.json 至 staging。")
        if CURRENT_PATH.exists():
            STAGING_PATH.write_text(CURRENT_PATH.read_text(encoding="utf-8"), encoding="utf-8")
        return 0

    try:
        items = fetch_via_gemini(api_key)
        STAGING_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[fetch_sources] 成功抽取 {len(items)} 筆課程至 {STAGING_PATH}")
        return 0
    except Exception as exc:
        print(f"[fetch_sources] 擷取失敗：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
