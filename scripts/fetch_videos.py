#!/usr/bin/env python3
"""
銀家長照課程「精選教學影音」自動化蒐集與繁中摘要腳本
- 讀取 data/video_channels.json 精選國內外白名單頻道
- 透過 YouTube Data API v3 (YOUTUBE_API_KEY) 篩選高觀看、高按讚率且非 Shorts (>=180秒) 之教學影片
- 透過 Gemini 3.5 Flash-Lite (GEMINI_API_KEY，純文字模式，不占 Search Grounding 額度) 產出繁中結構化摘要與實務提醒
- 增量合併寫入 data/auto_videos.json（保留既有精選並更新觀看數）
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANNELS_PATH = ROOT / "data" / "video_channels.json"
VIDEOS_PATH = ROOT / "data" / "auto_videos.json"
TZ_TW = timezone(timedelta(hours=8))

DEFAULT_MODELS = ("gemini-3.5-flash-lite", "gemini-3.8-flash")
VALID_TOPICS = {"移位與輔具", "失智照護", "吞嚥與管灌", "翻身與基礎照護", "日本／歐美介護新知"}


def yt_api_get(endpoint: str, params: dict, api_key: str) -> dict:
    params = dict(params)
    params["key"] = api_key
    qs = urllib.parse.urlencode(params)
    url = f"https://www.googleapis.com/youtube/v3/{endpoint}?{qs}"
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_iso8601_duration(dur: str) -> int:
    m = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", dur or "")
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mi = int(m.group(2) or 0)
    s = int(m.group(3) or 0)
    return h * 3600 + mi * 60 + s


def fmt_views_zh(n: int) -> str:
    if n >= 10000:
        return f"{n / 10000:.1f}萬次觀看".replace(".0萬", "萬")
    if n >= 1000:
        return f"{n / 1000:.1f}千次觀看".replace(".0千", "千")
    return f"{n}次觀看"


def resolve_channel_videos(ch: dict, yt_key: str, max_results: int = 6):
    # 若有 @handle，先查頻道 ID；否則直接用 query 搜尋
    search_params = {
        "part": "snippet",
        "type": "video",
        "order": "viewCount",
        "videoDuration": "medium",  # 4-20 分鐘為主（排除 Shorts）
        "maxResults": max_results,
    }
    if ch.get("handle"):
        handle = ch["handle"].lstrip("@")
        try:
            c_res = yt_api_get("channels", {"part": "id", "forHandle": handle}, yt_key)
            items = c_res.get("items") or []
            if items:
                search_params["channelId"] = items[0]["id"]
            else:
                search_params["q"] = ch.get("query") or ch["name"]
        except Exception:
            search_params["q"] = ch.get("query") or ch["name"]
    else:
        search_params["q"] = ch.get("query") or ch["name"]

    s_res = yt_api_get("search", search_params, yt_key)
    vid_ids = [it["id"]["videoId"] for it in s_res.get("items", []) if it.get("id", {}).get("videoId")]
    if not vid_ids:
        return []

    v_res = yt_api_get("videos", {
        "part": "snippet,statistics,contentDetails",
        "id": ",".join(vid_ids),
    }, yt_key)

    min_views = int(ch.get("minViews", 5000))
    qualified = []
    for v in v_res.get("items", []):
        vid = v.get("id")
        snip = v.get("snippet", {})
        stats = v.get("statistics", {})
        dur_sec = parse_iso8601_duration(v.get("contentDetails", {}).get("duration", ""))
        views = int(stats.get("viewCount", 0) or 0)
        likes = int(stats.get("likeCount", 0) or 0)
        like_rate = (likes / views) if views > 0 else 0.0

        # 過濾規則：>= 180 秒（排除 Shorts）、達觀看門檻、按讚率 >= 0.8%（若有公開按讚數）
        if dur_sec < 180 or views < min_views:
            continue
        if likes > 0 and like_rate < 0.008:
            continue

        qualified.append({
            "videoId": vid,
            "title": snip.get("title", "").strip(),
            "description": snip.get("description", "")[:1200],
            "channel": ch["name"],
            "region": ch.get("region", "TW"),
            "langLabel": ch.get("langLabel", "台灣繁中"),
            "defaultTopic": ch.get("defaultTopic", "翻身與基礎照護"),
            "views": views,
            "viewsText": fmt_views_zh(views),
            "publishedAt": (snip.get("publishedAt") or "")[:10],
            "url": f"https://www.youtube.com/watch?v={vid}",
        })
    return qualified


def summarize_with_gemini(video: dict, gemini_key: str) -> dict:
    prompt = f"""你是台灣長照教育總編輯。請根據以下 YouTube 長照教學影片資訊，以繁體中文產出專業、精簡、可直接給照服員與家庭照顧者閱讀的重點摘要。

影片標題：{video['title']}
頻道名稱：{video['channel']}（{video['langLabel']}）
影片簡介：{video['description']}

請只輸出純 JSON 物件（不要加 markdown 圍欄），包含以下欄位：
- topic: 只能從「移位與輔具」、「失智照護」、「吞嚥與管灌」、「翻身與基礎照護」、「日本／歐美介護新知」擇一（建議：{video['defaultTopic']}）
- summary: 1–2 句精簡摘要（若為外語影片，開頭加上【繁中摘要】）
- keyPoints: 恰好 3 條實務操作重點（字串陣列，每條 18–45 字）
- practicalTip: 1 句台灣照護現場安全提醒或輔具建議
- targetAudience: 適合對象（例如「照服員・家庭照顧者」）
"""
    for model in DEFAULT_MODELS:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"maxOutputTokens": 1024},
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "x-goog-api-key": gemini_key},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            parts = body.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            txt = "".join(p.get("text", "") for p in parts if "text" in p).strip()
            txt = re.sub(r"^```(?:json)?\s*", "", txt)
            txt = re.sub(r"\s*```$", "", txt)
            parsed = json.loads(txt)
            topic = parsed.get("topic") if parsed.get("topic") in VALID_TOPICS else video["defaultTopic"]
            return {
                "topic": topic,
                "summary": str(parsed.get("summary") or video["title"]).strip(),
                "keyPoints": [str(x).strip() for x in (parsed.get("keyPoints") or [])[:3]],
                "practicalTip": str(parsed.get("practicalTip") or "實務操作請依長輩失能狀況調整並注意移位安全。").strip(),
                "targetAudience": str(parsed.get("targetAudience") or "照服員・家庭照顧者").strip(),
            }
        except Exception as exc:
            print(f"[fetch_videos] Gemini {model} 摘要失敗：{exc}", file=sys.stderr)
            continue
    return {
        "topic": video["defaultTopic"],
        "summary": video["title"],
        "keyPoints": ["點開影片觀看完整實務示範", "操作前請確認環境與長輩安全", "如有醫療疑問請諮詢專業人員"],
        "practicalTip": "本影片為免費實務教學參考，不計入長照 120 點繼續教育積分。",
        "targetAudience": "照服員・家庭照顧者",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--max-per-channel", type=int, default=2)
    args = parser.parse_args()

    yt_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

    if args.dry_run or not yt_key:
        print("[fetch_videos] dry-run 或未設定 YOUTUBE_API_KEY，保留現有 data/auto_videos.json。")
        return 0

    channels = json.loads(CHANNELS_PATH.read_text(encoding="utf-8"))
    existing = json.loads(VIDEOS_PATH.read_text(encoding="utf-8")) if VIDEOS_PATH.exists() else []
    by_vid = {v["videoId"]: v for v in existing if v.get("videoId")}

    added_cnt = 0
    updated_cnt = 0

    for ch in channels:
        try:
            candidates = resolve_channel_videos(ch, yt_key, max_results=6)
        except Exception as exc:
            print(f"[fetch_videos] 頻道 {ch['name']} 抓取失敗：{exc}", file=sys.stderr)
            continue

        picked = 0
        for v in candidates:
            vid = v["videoId"]
            if vid in by_vid:
                by_vid[vid]["views"] = v["views"]
                by_vid[vid]["viewsText"] = v["viewsText"]
                updated_cnt += 1
                continue
            if picked >= args.max_per_channel:
                continue
            ai_data = summarize_with_gemini(v, gemini_key) if gemini_key else {
                "topic": v["defaultTopic"],
                "summary": v["title"],
                "keyPoints": [],
                "practicalTip": "本影片為實務教學參考，不計入長照 120 點積分。",
                "targetAudience": "照服員・家庭照顧者",
            }
            by_vid[vid] = {
                "id": f"yt-{vid}",
                "videoId": vid,
                "title": v["title"],
                "channel": v["channel"],
                "region": v["region"],
                "langLabel": v["langLabel"],
                "topic": ai_data["topic"],
                "views": v["views"],
                "viewsText": v["viewsText"],
                "publishedAt": v["publishedAt"],
                "summary": ai_data["summary"],
                "keyPoints": ai_data["keyPoints"],
                "practicalTip": ai_data["practicalTip"],
                "targetAudience": ai_data["targetAudience"],
                "url": v["url"],
            }
            added_cnt += 1
            picked += 1
            time.sleep(0.8)

    merged = sorted(by_vid.values(), key=lambda x: x.get("views", 0), reverse=True)
    VIDEOS_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[fetch_videos] 完成！共 {len(merged)} 部影片（本次新增 {added_cnt}、更新觀看數 {updated_cnt}）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
