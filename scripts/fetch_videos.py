#!/usr/bin/env python3
"""
銀家長照課程「精選教學影音 ＆ 大學公開課」自動化蒐集與繁中摘要腳本（v5.6）
- 讀取 data/video_channels.json 精選國內外白名單頻道與官方大學／學會播放清單（playlistId）
- 透過 YouTube Data API v3 (YOUTUBE_API_KEY) 抓取高觀看、非 Shorts (>=180秒) 之教學影片
- 播放清單模式支援：自動排除宣傳片、優先 4–25 分鐘精華長度、兼顧站上較缺主題（吞嚥管灌／高齡評估／失智照護）與觀看數排序
- 透過 Gemini 3.5 Flash-Lite (GEMINI_API_KEY，純文字模式，不占 Search Grounding 額度) 產出繁中結構化摘要與實務提醒
- 增量合併寫入 data/auto_videos.json，並完整保留所有非 YouTube 之大學公開課（OCW）外部導流卡片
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
MANIFEST_PATH = ROOT / "data" / "manifest.json"
TZ_TW = timezone(timedelta(hours=8))

DEFAULT_MODELS = ("gemini-3.5-flash-lite", "gemini-3.8-flash")
VALID_TOPICS = {
    "移位與輔具",
    "失智照護",
    "吞嚥與管灌",
    "翻身與基礎照護",
    "高齡評估與老年學",
    "政策法規與安寧支持",
    "機構經營與 AI 轉型",
    "日本／歐美介護新知",
}

PROMO_KEYWORDS = ("宣傳片", "預告", "片頭", "teaser", "trailer", "promo", "開幕致詞")
# 站上較稀缺、優先補強之長照議題關鍵字
GAP_TOPIC_HINTS = {
    "吞嚥與管灌": ("吞嚥", "管灌", "鼻胃管", "嗆咳", "飲食", "進食", "營養", "口腔"),
    "高齡評估與老年學": ("衰弱", "評估", "處方", "ICOPE", "高齡", "老化", "老年", "復能", "運動處方"),
    "失智照護": ("失智", "譫妄", "認知", "躁動", "幻覺", "溝通", "記憶"),
    "政策法規與安寧支持": ("長照3.0", "長照2.0", "病主法", "ACP", "安寧", "法律", "糾紛", "照顧者壓力", "保護"),
    "機構經營與 AI 轉型": ("AI", "數位轉型", "智慧照護", "機構經營", "會計", "稅務", "併購", "AgeTech", "AIoT"),
}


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


def score_playlist_candidate(title: str, dur_sec: int, views: int, topic_counts: dict) -> float:
    """
    針對大學／學會播放清單進行綜合評分（用於精選前 N 支）：
    1. 影片時長：4–20 分鐘最適合手機與碎片時間學習 (+25)，20–35 分鐘次之 (+10)，超過 45 分鐘略降 (-10)
    2. 議題缺口補位：標題命中目前站上較少之主題（吞嚥管灌／高齡評估／失智照護）加分 (+30)
    3. 觀看熱度：以對數尺度平滑納入觀看數，避免單一熱門集數壓過實用主題
    """
    import math
    score = math.log10(max(views, 10)) * 12.0
    if 240 <= dur_sec <= 1200:
        score += 25.0
    elif 1200 < dur_sec <= 2100:
        score += 10.0
    elif dur_sec > 2700:
        score -= 10.0

    for tp, kws in GAP_TOPIC_HINTS.items():
        if any(k in title for k in kws):
            # 該主題目前收錄越少，加權越高
            cur = topic_counts.get(tp, 0)
            score += max(8.0, 32.0 - cur * 2.5)
            break
    return score


def resolve_playlist_videos(ch: dict, yt_key: str, topic_counts: dict):
    playlist_id = ch["playlistId"]
    vid_ids = []
    page_token = None
    while len(vid_ids) < 50:
        params = {
            "part": "contentDetails",
            "playlistId": playlist_id,
            "maxResults": 50,
        }
        if page_token:
            params["pageToken"] = page_token
        p_res = yt_api_get("playlistItems", params, yt_key)
        for it in p_res.get("items", []):
            vid = it.get("contentDetails", {}).get("videoId")
            if vid and vid not in vid_ids:
                vid_ids.append(vid)
        page_token = p_res.get("nextPageToken")
        if not page_token:
            break

    if not vid_ids:
        return []

    v_res = yt_api_get("videos", {
        "part": "snippet,statistics,contentDetails",
        "id": ",".join(vid_ids[:50]),
    }, yt_key)

    min_views = int(ch.get("minViews", 0))
    min_dur = int(ch.get("minDurationSec", 180))
    qualified = []
    for v in v_res.get("items", []):
        vid = v.get("id")
        snip = v.get("snippet", {})
        title = snip.get("title", "").strip()
        if not title or title in ("Private video", "Deleted video"):
            continue
        if any(pk in title.lower() for pk in PROMO_KEYWORDS):
            continue
        stats = v.get("statistics", {})
        dur_sec = parse_iso8601_duration(v.get("contentDetails", {}).get("duration", ""))
        views = int(stats.get("viewCount", 0) or 0)
        if dur_sec < min_dur or views < min_views:
            continue

        qualified.append({
            "videoId": vid,
            "title": title,
            "description": snip.get("description", "")[:1200],
            "channel": ch["name"],
            "region": ch.get("region", "OCW"),
            "langLabel": ch.get("langLabel", "大學公開課"),
            "defaultTopic": ch.get("defaultTopic", "高齡評估與老年學"),
            "views": views,
            "viewsText": fmt_views_zh(views),
            "publishedAt": (snip.get("publishedAt") or "")[:10],
            "url": f"https://www.youtube.com/watch?v={vid}&list={playlist_id}",
            "_score": score_playlist_candidate(title, dur_sec, views, topic_counts),
        })

    # 依綜合評分（時長適中＋議題缺口＋觀看數）排序
    qualified.sort(key=lambda x: x["_score"], reverse=True)
    return qualified


def resolve_channel_videos(ch: dict, yt_key: str, max_results: int = 6):
    search_params = {
        "part": "snippet",
        "type": "video",
        "order": "viewCount",
        "videoDuration": "medium",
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
- topic: 只能從「移位與輔具」、「失智照護」、「吞嚥與管灌」、「翻身與基礎照護」、「高齡評估與老年學」、「日本／歐美介護新知」擇一（建議：{video['defaultTopic']}）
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


def update_manifest_video_count(video_count: int, manifest_path: Path | None = None) -> bool:
    """在影片清單成功更新後，同步寫入 data/manifest.json 的 video_count（不改動其他欄位）。"""
    target_path = manifest_path if manifest_path is not None else MANIFEST_PATH
    if video_count <= 0 or not target_path.exists():
        return False
    try:
        manifest = json.loads(target_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            return False
    except Exception as exc:
        print(f"[fetch_videos] 讀取 manifest.json 失敗，保留原值：{exc}", file=sys.stderr)
        return False

    manifest["video_count"] = video_count
    if "videos_count" in manifest:
        manifest["videos_count"] = video_count
    target_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True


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

    # 保留所有非 YouTube 的大學公開課／外部導流卡片（mediaType == "ocw" 或無 videoId）
    non_yt_by_id = {}
    by_vid = {}
    topic_counts = {}
    for v in existing:
        tp = v.get("topic")
        if tp:
            topic_counts[tp] = topic_counts.get(tp, 0) + 1
        if v.get("videoId"):
            by_vid[v["videoId"]] = v
        else:
            key = v.get("id") or v.get("url") or v.get("title")
            if key:
                non_yt_by_id[key] = v

    added_cnt = 0
    updated_cnt = 0
    succeeded_sources = 0
    replaced_ocw_ids = set()

    for ch in channels:
        is_playlist = bool(ch.get("playlistId"))
        max_pick = int(ch.get("maxPick", args.max_per_channel))
        try:
            if is_playlist:
                candidates = resolve_playlist_videos(ch, yt_key, topic_counts)
            else:
                candidates = resolve_channel_videos(ch, yt_key, max_results=6)
        except Exception as exc:
            print(f"[fetch_videos] 來源 {ch['name']} 抓取失敗：{exc}", file=sys.stderr)
            continue
        succeeded_sources += 1

        picked = 0
        for v in candidates:
            vid = v["videoId"]
            if vid in by_vid:
                by_vid[vid]["views"] = v["views"]
                by_vid[vid]["viewsText"] = v["viewsText"]
                updated_cnt += 1
                continue
            if picked >= max_pick:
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
            topic_counts[ai_data["topic"]] = topic_counts.get(ai_data["topic"], 0) + 1
            added_cnt += 1
            picked += 1
            time.sleep(0.8)

        # 若該播放清單已成功展開成逐支影片，移除原本的整包佔位卡片避免重複
        if is_playlist and (picked > 0 or any(v.get("channel") == ch["name"] for v in by_vid.values())):
            if ch.get("replacesOcwId"):
                replaced_ocw_ids.add(ch["replacesOcwId"])

    if channels and succeeded_sources == 0:
        print(
            f"[fetch_videos] 所有 {len(channels)} 個影片來源皆抓取失敗，保留現有 data/auto_videos.json 與 manifest.json 的 video_count。",
            file=sys.stderr,
        )
        return 1

    kept_non_yt = [v for k, v in non_yt_by_id.items() if k not in replaced_ocw_ids]
    yt_sorted = sorted(by_vid.values(), key=lambda x: x.get("views", 0), reverse=True)
    merged = yt_sorted + kept_non_yt
    VIDEOS_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest_updated = update_manifest_video_count(len(merged))
    manifest_note = f"；manifest.json video_count 已更新為 {len(merged)}" if manifest_updated else "；manifest.json 未更動（保留原值）"
    print(
        f"[fetch_videos] 完成！共 {len(merged)} 筆（YouTube {len(yt_sorted)} 支 + 公開課外連 {len(kept_non_yt)} 筆；"
        f"本次新增 {added_cnt}、更新觀看數 {updated_cnt}、來源成功 {succeeded_sources}/{len(channels)}）{manifest_note}。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
