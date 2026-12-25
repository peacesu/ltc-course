#!/usr/bin/env python3
"""
銀家長照課程（course.enjoycare.tw）程式化 SEO 靜態落地頁生成器（v6.8）
- 僅使用 Python 3 標準函式庫（零外部套件依賴）
- 讀取 data/auto_courses.json、data/auto_academic.json、data/auto_videos.json、data/manual_courses.json
- 產出常青網址（Evergreen URL）靜態 HTML 至 seo/，以及 sitemap.xml 與 robots.txt
- 防薄內容保護：縣市有效開課 < 3 筆時自動補上「全台線上 120 點積分課推薦」區塊
- 穩定標題原則：<title> 固定核心關鍵字不隨每週加減 1 筆跳動，即時筆數與日期呈現於 description 與內文
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
try:
    from zoneinfo import ZoneInfo
    TZ_TW = ZoneInfo("Asia/Taipei")
except Exception:
    TZ_TW = timezone(timedelta(hours=8))

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SEO_DIR = ROOT / "seo"
SITE_URL = "https://course.enjoycare.tw"

CITY_SLUGS = {
    "台北市": "tpe",
    "新北市": "ntp",
    "基隆市": "kee",
    "桃園市": "tao",
    "新竹市": "hsz",
    "新竹縣": "hsq",
    "苗栗縣": "mia",
    "台中市": "txg",
    "彰化縣": "cha",
    "南投縣": "nan",
    "雲林縣": "yun",
    "嘉義市": "cyi",
    "嘉義縣": "cyq",
    "台南市": "tnn",
    "高雄市": "khh",
    "屏東縣": "pif",
    "宜蘭縣": "ila",
    "花蓮縣": "hua",
    "台東縣": "ttt",
    "澎湖縣": "pen",
    "金門縣": "kin",
    "連江縣": "lie",
}

CITY_ORDER = list(CITY_SLUGS.keys())

VIDEO_TOPIC_SLUGS = {
    "移位與輔具": "transfer-assistive",
    "失智照護": "dementia-care",
    "吞嚥與管灌": "swallowing-tube",
    "翻身與基礎照護": "basic-care",
    "高齡評估與老年學": "geriatric-assessment",
    "政策法規與安寧支持": "policy-hospice",
    "機構經營與 AI 轉型": "management-ai",
    "日本／歐美介護新知": "international-care",
}

SKIP_CITIES = {"線上／不限", "全台各考區", "全國", "不限", ""}


def esc(s: object) -> str:
    return html.escape(str(s or ""), quote=True)


def norm_city(c: str) -> str:
    return (c or "").strip().replace("臺", "台")


def infer_authority(v: dict) -> tuple[str, str, str]:
    lvl = str(v.get("authorityLevel") or "").upper()
    if lvl not in ("A", "B", "C"):
        ch = str(v.get("channel") or "")
        is_ocw = v.get("mediaType") == "ocw" or v.get("region") == "OCW" or not v.get("videoId")
        if is_ocw or re.search(
            r"衛生福利部|國民健康署|國健署|疾管署|勞動部|消防局|厚勞省|厚生労働省|醫院|大學|科大|學院|AGE-WELL|ewant|OpenEdu|Harvard|Stanford|Johns Hopkins|WHO",
            ch,
            re.I,
        ):
            lvl = "A"
        elif re.search(
            r"協會|學會|基金會|家總|失智症|老人福祉|公視|大愛|台視|元照|Digital Care Hub|Teepa Snow|Bob & Brad|介護|福祉|祥全",
            ch,
            re.I,
        ):
            lvl = "B"
        else:
            lvl = "C"
    if lvl == "A":
        return "A", v.get("authorityLabel") or "A 級・官方／學界", "badge-a"
    if lvl == "B":
        return "B", v.get("authorityLabel") or "B 級・專業團體", "badge-b"
    return "C", v.get("authorityLabel") or "C 級・產業實務", "badge-c"


def load_json(name: str) -> list:
    p = DATA_DIR / name
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def normalize_iso_date(val: object) -> str:
    s = str(val or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return ""
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return s
    except ValueError:
        return ""


def is_course_expired(item: dict, today_date: str) -> bool:
    exp = normalize_iso_date(item.get("expires_at"))
    return bool(exp and exp < today_date)


def merge_with_manual(auto_items: list[dict], manual_items: list[dict], section_name: str, today_date: str) -> list[dict]:
    manual_by_id = {str(m.get("id")): m for m in manual_items if isinstance(m, dict) and m.get("id")}
    consumed_ids = set()
    merged: list[dict] = []

    for item in auto_items:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "")
        ov = manual_by_id.get(cid)
        if ov is not None:
            consumed_ids.add(cid)
            combined = {**item, **ov}
            if not combined.get("hidden") and not is_course_expired(combined, today_date):
                merged.append(combined)
        elif not item.get("hidden") and not is_course_expired(item, today_date):
            merged.append(item)

    for m in manual_items:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "")
        if mid and mid in consumed_ids:
            continue
        m_sec = m.get("section") or "training"
        is_match = (m_sec == "academic") if section_name == "academic" else (m_sec != "academic")
        if is_match and not m.get("hidden") and not is_course_expired(m, today_date):
            merged.append(m)

    return dedupe_by_id_title(merged)


def dedupe_by_id_title(items: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for it in items:
        if it.get("hidden"):
            continue
        key = it.get("id") or (it.get("title"), it.get("organizer"), it.get("dateText"))
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
    return out


SHARED_CSS = """
:root {
  --brand: #0E7490;
  --brand-light: #06B6D4;
  --brand-bg: #ECFEFF;
  --brand-border: #A5F3FC;
  --text: #1C1917;
  --muted: #57534E;
  --line: #E7E5E4;
  --surface: #FFFFFF;
  --bg: #FAFAF9;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Noto Sans TC", "PingFang TC", "Microsoft JhengHei", sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.65;
}
a { color: var(--brand); text-decoration: none; }
a:hover { text-decoration: underline; }
.eco-bar {
  background: #0C2D3E;
  color: #E2E8F0;
  font-size: 13px;
  padding: 8px 16px;
}
.eco-bar .wrap {
  max-width: 1080px;
  margin: 0 auto;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.eco-links { display: flex; gap: 14px; flex-wrap: wrap; }
.eco-links a { color: #CBD5E1; font-weight: 600; }
.eco-links a.active { color: #67E8F9; }
header.hero {
  background: linear-gradient(135deg, #0E7490 0%, #0891B2 60%, #06B6D4 100%);
  color: #FFFFFF;
  padding: 28px 16px 32px;
}
header.hero .wrap { max-width: 1080px; margin: 0 auto; }
.breadcrumb { font-size: 13px; color: #CFFAFE; margin-bottom: 10px; }
.breadcrumb a { color: #FFFFFF; }
h1 { margin: 0 0 10px; font-size: clamp(24px, 4vw, 34px); line-height: 1.25; }
.lead { margin: 0 0 18px; color: #ECFEFF; font-size: 15px; max-width: 780px; }
.stats-row { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 18px; }
.stat-pill {
  background: rgba(255,255,255,0.16);
  border: 1px solid rgba(255,255,255,0.28);
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 700;
}
.cta-btn {
  display: inline-block;
  background: #FFFFFF;
  color: #0E7490;
  font-weight: 800;
  font-size: 14px;
  padding: 10px 18px;
  border-radius: 12px;
  box-shadow: 0 4px 12px rgba(0,0,0,0.12);
}
.cta-btn:hover { background: #ECFEFF; text-decoration: none; }
main { max-width: 1080px; margin: 0 auto; padding: 24px 16px 40px; }
h2 {
  font-size: 20px;
  margin: 28px 0 14px;
  padding-bottom: 6px;
  border-bottom: 2px solid var(--brand-border);
  color: #164E63;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 14px;
}
.card {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 16px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 10px;
  box-shadow: 0 1px 2px rgba(0,0,0,0.03);
}
.card h3 { margin: 0; font-size: 16px; line-height: 1.4; }
.card p { margin: 0; font-size: 13px; color: var(--muted); }
.meta { font-size: 12.5px; color: #44403C; display: grid; gap: 3px; }
.badges { display: flex; flex-wrap: wrap; gap: 6px; }
.badge {
  display: inline-block;
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--brand-bg);
  color: var(--brand);
  border: 1px solid var(--brand-border);
}
.badge-free { background: #ECFDF5; color: #065F46; border-color: #A7F3D0; }
.badge-a { background: #ECFDF5; color: #065F46; border-color: #A7F3D0; }
.badge-b { background: #F0F9FF; color: #075985; border-color: #BAE6FD; }
.badge-c { background: #FFFBEB; color: #92400E; border-color: #FDE68A; }
.card-link {
  display: inline-block;
  font-size: 13px;
  font-weight: 700;
  color: var(--brand);
}
.chip-grid { display: flex; flex-wrap: wrap; gap: 8px; }
.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: #FFFFFF;
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 8px 12px;
  font-size: 13.5px;
  font-weight: 700;
  color: var(--text);
}
.chip:hover { border-color: var(--brand-light); background: var(--brand-bg); text-decoration: none; }
.chip span {
  background: var(--brand-bg);
  color: var(--brand);
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11.5px;
}
.notice {
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  color: #78350F;
  border-radius: 12px;
  padding: 12px 14px;
  font-size: 13px;
  margin-top: 14px;
}
footer {
  background: #FFFFFF;
  border-top: 1px solid var(--line);
  padding: 20px 16px;
  font-size: 12.5px;
  color: var(--muted);
}
footer .wrap {
  max-width: 1080px;
  margin: 0 auto;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 10px;
}
footer .links { display: flex; flex-wrap: wrap; gap: 14px; }
"""


# 【請保留】SEO 靜態頁的 Google Analytics；刪掉的話，下次自動更新時所有靜態頁的 GA 都會消失
GA_SNIPPET = """<!-- 【請保留】GA4（enjoy-casual 資源 / ltc-course 串流，和課程首頁同一個編號）；只在正式站送資料 -->
<script>
(function(){if(location.hostname!=='course.enjoycare.tw')return;
var s=document.createElement('script');s.async=true;s.src='https://www.googletagmanager.com/gtag/js?id=G-393PNESDFJ';document.head.appendChild(s);
window.dataLayer=window.dataLayer||[];window.gtag=function(){dataLayer.push(arguments);};gtag('js',new Date());gtag('config','G-393PNESDFJ');})();
</script>
"""


def render_page(
    *,
    filename: str,
    title: str,
    description: str,
    h1: str,
    lead: str,
    breadcrumb_label: str,
    stats_html: str,
    cta_url: str,
    cta_label: str,
    body_html: str,
    schema_obj: dict,
    updated_iso: str,
) -> str:
    canonical = f"{SITE_URL}/seo/" if filename == "index.html" else f"{SITE_URL}/seo/{filename}"
    updated_date = updated_iso[:10]
    schema_json = json.dumps(schema_obj, ensure_ascii=False)
    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}" />
  <link rel="canonical" href="{esc(canonical)}" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="銀家長照課程" />
  <meta property="og:title" content="{esc(title)}" />
  <meta property="og:description" content="{esc(description)}" />
  <meta property="og:url" content="{esc(canonical)}" />
  <meta name="twitter:card" content="summary" />
  <style>{SHARED_CSS}</style>
  <script type="application/ld+json">{schema_json}</script>
{GA_SNIPPET}</head>
<body>
  <div class="eco-bar">
    <div class="wrap">
      <div><strong>銀家 EnJoy</strong>｜台灣長照資源生態系</div>
      <nav class="eco-links" aria-label="銀家跨站導覽">
        <a href="https://play.enjoycare.tw/">樂活小鎮</a>
        <a href="https://news.enjoycare.tw/">長照日報</a>
        <a href="https://map.enjoycare.tw/seo/">長照地圖</a>
        <a href="{SITE_URL}/" class="active">長照課程</a>
      </nav>
    </div>
  </div>

  <header class="hero">
    <div class="wrap">
      <div class="breadcrumb"><a href="{SITE_URL}/">首頁</a> › <a href="{SITE_URL}/seo/">課程與公開課索引</a>{"" if filename == "index.html" else f" › {esc(breadcrumb_label)}"}</div>
      <h1>{esc(h1)}</h1>
      <p class="lead">{esc(lead)}</p>
      <div class="stats-row">{stats_html}<span class="stat-pill">更新日期：<time datetime="{esc(updated_iso)}">{esc(updated_date)}</time></span></div>
      <a class="cta-btn" href="{esc(cta_url)}">{esc(cta_label)} →</a>
    </div>
  </header>

  <main>
    {body_html}
    <p class="notice">資訊提醒：各班次開課時間、費用、補助資格與報名期限請以主辦單位或衛福部／勞動部最新公告為準；點擊「前往官方報名」將導向原始來源網站。</p>
  </main>

  <footer>
    <div class="wrap">
      <div>© 2026 銀家 EnJoy 長照課程（course.enjoycare.tw）</div>
      <div class="links">
        <a href="{SITE_URL}/seo/">課程索引總覽</a>
        <a href="https://map.enjoycare.tw/seo/">全台長照機構地圖</a>
        <a href="https://news.enjoycare.tw/">長照日報政策動態</a>
      </div>
    </div>
  </footer>
</body>
</html>
"""


def course_card_html(c: dict) -> str:
    funding = c.get("funding") or "請洽主辦"
    f_cls = "badge badge-free" if funding in ("免費", "公費補助") else "badge"
    city = c.get("city") or "全台／線上"
    url = c.get("url") or f"{SITE_URL}/"
    summary = (c.get("summary") or "").strip()
    if len(summary) > 85:
        summary = summary[:85] + "…"
    return f"""
      <article class="card">
        <div>
          <div class="badges" style="margin-bottom:8px;">
            <span class="{f_cls}">{esc(funding)}</span>
            <span class="badge">{esc(c.get("category") or "長照課程")}</span>
            <span class="badge">{esc(city)}</span>
          </div>
          <h3><a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(c.get("title"))}</a></h3>
          {f'<p style="margin-top:6px;">{esc(summary)}</p>' if summary else ""}
        </div>
        <div class="meta">
          <div>主辦：{esc(c.get("organizer") or "請洽公告")}</div>
          <div>時間：{esc(c.get("dateText") or c.get("sortDate") or "依公告為準")}</div>
          <div>費用：{esc(c.get("feeText") or funding)}</div>
          <a class="card-link" href="{esc(url)}" target="_blank" rel="noopener noreferrer" style="margin-top:6px;">前往官方報名／簡章 →</a>
        </div>
      </article>"""


def video_card_html(v: dict) -> str:
    _, auth_label, auth_cls = infer_authority(v)
    is_ocw = v.get("mediaType") == "ocw" or v.get("region") == "OCW" or not v.get("videoId")
    url = v.get("url") or f"{SITE_URL}/#videos"
    summary = (v.get("summary") or "").strip()
    if len(summary) > 95:
        summary = summary[:95] + "…"
    return f"""
      <article class="card">
        <div>
          <div class="badges" style="margin-bottom:8px;">
            <span class="badge {auth_cls}">{esc(auth_label)}</span>
            <span class="badge">{esc("大學公開課" if is_ocw else (v.get("langLabel") or "精選影音"))}</span>
          </div>
          <h3><a href="{esc(url)}" target="_blank" rel="noopener noreferrer">{esc(v.get("title"))}</a></h3>
          {f'<p style="margin-top:6px;">{esc(summary)}</p>' if summary else ""}
        </div>
        <div class="meta">
          <div>來源：{esc(v.get("channel") or "精選頻道")}</div>
          <div>對象：{esc(v.get("targetAudience") or "照服員・家庭照顧者")}</div>
          <a class="card-link" href="{esc(url)}" target="_blank" rel="noopener noreferrer" style="margin-top:6px;">{"前往大學平台免費修課" if is_ocw else "觀看原頻道教學"} →</a>
        </div>
      </article>"""


def make_breadcrumb_itemlist_schema(page_url: str, page_name: str, items: list[dict]) -> dict:
    list_elems = []
    for i, it in enumerate(items[:20], start=1):
        list_elems.append({
            "@type": "ListItem",
            "position": i,
            "name": it.get("title") or "",
            "url": it.get("url") or SITE_URL,
        })
    return {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": 1, "name": "銀家長照課程", "item": f"{SITE_URL}/"},
                    {"@type": "ListItem", "position": 2, "name": "課程與公開課索引", "item": f"{SITE_URL}/seo/"},
                    {"@type": "ListItem", "position": 3, "name": page_name, "item": page_url},
                ],
            },
            {
                "@type": "ItemList",
                "name": page_name,
                "numberOfItems": len(list_elems),
                "itemListElement": list_elems,
            },
        ],
    }


def sort_courses(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda x: (0 if x.get("pinned") else 1, str(x.get("sortDate") or "9999-99-99"), str(x.get("title") or "")))


def main() -> None:
    SEO_DIR.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(TZ_TW).strftime("%Y-%m-%dT%H:%M:%S+08:00")
    today_date = now_iso[:10]

    manual = load_json("manual_courses.json")
    training = merge_with_manual(load_json("auto_courses.json"), manual, "training", today_date)
    academic = merge_with_manual(load_json("auto_academic.json"), manual, "academic", today_date)
    videos = dedupe_by_id_title(load_json("auto_videos.json"))

    # Online 120-credit recommendations (used to enrich sparse counties < 3 courses)
    online_credit_courses = sort_courses(
        [c for c in training if c.get("category") == "長照小卡120點積分" and "線上" in str(c.get("city") or c.get("mode") or "")]
    )

    generated: list[tuple[str, str]] = []  # (rel_url, priority)

    def write_seo(filename: str, content: str, priority: str = "0.8") -> None:
        (SEO_DIR / filename).write_text(content, encoding="utf-8")
        rel = "seo/" if filename == "index.html" else f"seo/{filename}"
        generated.append((rel, priority))

    # 1. Evergreen High-Demand Pages (5)
    free_list = sort_courses([c for c in training if c.get("funding") in ("免費", "公費補助")])
    cg_list = sort_courses([c for c in training if c.get("category") == "照服員資格訓練"])
    credit_list = sort_courses([c for c in training if c.get("category") == "長照小卡120點積分"])
    dementia_list = sort_courses([
        c for c in training
        if "失智" in (str(c.get("title") or "") + str(c.get("summary") or "") + " ".join(c.get("tags") or []))
    ])
    acad_sorted = sort_courses(academic)

    evergreen_defs = [
        (
            "free-courses.html",
            "公費與免費長照課程、照服員訓練補助總整理｜銀家長照課程",
            f"彙整全台 {len(free_list)} 筆公費補助與免費長照職訓、照服員資格訓練及線上積分課程，快速掌握開課時間與報名連結。",
            "公費／免費長照與照服員課程",
            "精選勞動部、各縣市職訓中心及官方免費學習資源，降低轉職與在職進修門檻。",
            "公費／免費課程",
            free_list,
            f"{SITE_URL}/?tab=training&free=1",
            "在互動看板篩選全部免費／公費課",
            course_card_html,
            f"共 {len(free_list)} 筆公費／免費",
        ),
        (
            "caregiver-training.html",
            "全台照顧服務員資格訓練班（核心課程與實習）｜銀家長照課程",
            f"收錄全台 {len(cg_list)} 筆照服員資格訓練專班（含公費補助與自費班），協助新手快速取得照服員結業證書。",
            "全台照服員資格訓練班",
            "依開課日期整理各縣市核定照服員核心課程與實習專班，適合轉職與新手入門查詢。",
            "照服員資格訓練",
            cg_list,
            f"{SITE_URL}/?tab=training&cat={quote('照服員資格訓練')}",
            "在互動看板篩選照服員訓練",
            course_card_html,
            f"共 {len(cg_list)} 筆班次",
        ),
        (
            "ltc-credits-120.html",
            "115 新制長照小卡 120 點積分換證與線上課程｜銀家長照課程",
            f"整理最新 {len(credit_list)} 筆長照人員繼續教育 120 點積分課程（含免費線上數位學習與實體工作坊），輕鬆完成換證。",
            "115 新制 120 點積分換證課程",
            "彙整專業課程、品質、倫理、法規與消防感染控制積分課，協助照服員與專業人員準時換證。",
            "120 點積分換證",
            credit_list,
            f"{SITE_URL}/?tab=training&cat={quote('長照小卡120點積分')}",
            "在互動看板篩選 120 點積分課",
            course_card_html,
            f"共 {len(credit_list)} 筆積分課",
        ),
        (
            "ltc-degrees.html",
            "全台長照科系、二技、碩士在職專班與學分班｜銀家長照課程",
            f"收錄全台 {len(acad_sorted)} 所大專校院長照相關系所、在職專班與隨班附讀學分班，掌握最新招生簡章。",
            "全台長照學歷、專班與學分班",
            "涵蓋五專、四技／二技、碩士在職專班與推廣教育學分班，支援在職進修與專業升級。",
            "學歷與學分班",
            acad_sorted,
            f"{SITE_URL}/?tab=degree",
            "前往正規學歷專區篩選",
            course_card_html,
            f"共 {len(acad_sorted)} 筆招生資訊",
        ),
        (
            "dementia-courses.html",
            "失智照護專門課程、特殊訓練與積分進修｜銀家長照課程",
            f"彙整 {len(dementia_list)} 筆失智症照護 20 小時特殊訓練、失智據點人員培訓與繼續教育積分課程。",
            "失智照護專門課程與訓練",
            "精選失智照護核心訓練與進階工作坊，另可搭配失智照護影音主題頁免費預習。",
            "失智照護課程",
            dementia_list,
            f"{SITE_URL}/?tab=training&q={quote('失智')}",
            "在互動看板搜尋失智課程",
            course_card_html,
            f"共 {len(dementia_list)} 筆失智課",
        ),
    ]

    for fname, ttl, desc, h1, lead, bc, items, cta_url, cta_lbl, card_fn, stat_lbl in evergreen_defs:
        cards = "".join(card_fn(x) for x in items[:24])
        extra = ""
        if fname == "dementia-courses.html":
            extra = f'<h2>延伸免費教學影音</h2><div class="chip-grid"><a class="chip" href="./video-dementia-care.html">失智照護精選影音與公開課 <span>前往</span></a></div>'
        body = f'<h2>精選清單（顯示前 {min(len(items), 24)} 筆，共 {len(items)} 筆）</h2><div class="grid">{cards}</div>{extra}'
        schema = make_breadcrumb_itemlist_schema(f"{SITE_URL}/seo/{fname}", h1, items)
        write_seo(
            fname,
            render_page(
                filename=fname,
                title=ttl,
                description=desc,
                h1=h1,
                lead=lead,
                breadcrumb_label=bc,
                stats_html=f'<span class="stat-pill">{esc(stat_lbl)}</span>',
                cta_url=cta_url,
                cta_label=cta_lbl,
                body_html=body,
                schema_obj=schema,
                updated_iso=now_iso,
            ),
            priority="0.9",
        )

    # 2. County × 職訓／積分 pages (thin-content protection: enrich < 3 with online 120-credit courses)
    city_buckets: dict[str, list[dict]] = {}
    for c in training:
        cn = norm_city(c.get("city") or "")
        if cn in SKIP_CITIES or cn not in CITY_SLUGS:
            continue
        city_buckets.setdefault(cn, []).append(c)

    county_chips = []
    for city in CITY_ORDER:
        items = sort_courses(city_buckets.get(city, []))
        if not items:
            continue
        slug = CITY_SLUGS[city]
        fname = f"{slug}-courses.html"
        free_cnt = sum(1 for x in items if x.get("funding") in ("免費", "公費補助"))
        cards = "".join(course_card_html(x) for x in items[:24])
        enrich_html = ""
        if len(items) < 3 and online_credit_courses:
            enrich_cards = "".join(course_card_html(x) for x in online_credit_courses[:6])
            enrich_html = f"""
            <h2>{esc(city)}學員也可修讀：全台線上 120 點積分課推薦</h2>
            <p style="font-size:13.5px;color:#57534E;margin-top:0;">目前 {esc(city)} 實體開課檔期較少，同步推薦免通勤的線上繼續教育課程補足時數：</p>
            <div class="grid">{enrich_cards}</div>"""

        body = f"""
          <h2>{esc(city)}近期職訓與積分班次（共 {len(items)} 筆）</h2>
          <div class="grid">{cards}</div>
          {enrich_html}
          <h2>跨站查在地機構</h2>
          <div class="chip-grid">
            <a class="chip" href="https://map.enjoycare.tw/seo/">前往銀家長照地圖查詢全台機構 <span>跨站</span></a>
            <a class="chip" href="./free-courses.html">全台公費／免費長照課程 <span>{len(free_list)}</span></a>
            <a class="chip" href="./ltc-credits-120.html">全台 120 點積分換證課 <span>{len(credit_list)}</span></a>
          </div>"""

        title = f"{city}照服員訓練與長照積分課程總覽｜銀家長照課程"
        desc = f"彙整 {city} 最新 {len(items)} 筆照服員資格訓練、長照 120 點積分與特殊訓練班次（含公費／免費 {free_cnt} 筆），掌握報名連結。"
        stats = f'<span class="stat-pill">實體班次 {len(items)} 筆</span><span class="stat-pill">公費／免費 {free_cnt} 筆</span>'
        schema = make_breadcrumb_itemlist_schema(f"{SITE_URL}/seo/{fname}", f"{city}長照課程與職訓", items + (online_credit_courses[:3] if len(items) < 3 else []))
        write_seo(
            fname,
            render_page(
                filename=fname,
                title=title,
                description=desc,
                h1=f"{city}照服員訓練與長照積分課程",
                lead=f"定期同步 {city} 在地職訓核定專班、繼續教育積分課與特殊訓練，點擊按鈕可回到主站套用 {city} 篩選。",
                breadcrumb_label=f"{city}課程",
                stats_html=stats,
                cta_url=f"{SITE_URL}/?tab=training&county={quote(city)}",
                cta_label=f"在互動看板篩選 {city} 全部課程",
                body_html=body,
                schema_obj=schema,
                updated_iso=now_iso,
            ),
            priority="0.8",
        )
        county_chips.append((fname, city, len(items)))

    # 3. 8 Video & OCW Topic Pages
    video_chips = []
    for topic, slug in VIDEO_TOPIC_SLUGS.items():
        v_items = [v for v in videos if v.get("topic") == topic]
        if not v_items:
            continue
        # Sort A -> B -> C, then views desc
        auth_rank = {"A": 0, "B": 1, "C": 2}
        v_items.sort(key=lambda x: (auth_rank.get(infer_authority(x)[0], 2), -int(x.get("views") or 0), x.get("title") or ""))
        fname = f"video-{slug}.html"
        a_cnt = sum(1 for x in v_items if infer_authority(x)[0] == "A")
        cards = "".join(video_card_html(v) for v in v_items[:36])
        body = f"""
          <h2>{esc(topic)}精選免費影音與公開課（共 {len(v_items)} 部）</h2>
          <div class="grid">{cards}</div>
          <h2>其他照護影音主題</h2>
          <div class="chip-grid">
            {"".join(f'<a class="chip" href="./video-{esc(s)}.html">{esc(tp)}</a>' for tp, s in VIDEO_TOPIC_SLUGS.items() if tp != topic)}
          </div>"""
        title = f"{topic}免費教學影片與大學公開課｜銀家長照課程"
        desc = f"嚴選 {len(v_items)} 部「{topic}」免費教學影片與大學開放式課程（含 A 級官方／學界來源 {a_cnt} 部），適合照服員、家屬與管理者自學。"
        stats = f'<span class="stat-pill">收錄 {len(v_items)} 部</span><span class="stat-pill">A 級官方／學界 {a_cnt} 部</span>'
        schema = make_breadcrumb_itemlist_schema(f"{SITE_URL}/seo/{fname}", f"{topic}免費教學影片", v_items)
        write_seo(
            fname,
            render_page(
                filename=fname,
                title=title,
                description=desc,
                h1=f"{topic}｜免費教學影片與大學公開課",
                lead="標註 A/B/C 權威來源等級，免費隨選學習（提醒：影音與公開課不計入 120 點換證積分）。",
                breadcrumb_label=topic,
                stats_html=stats,
                cta_url=f"{SITE_URL}/?tab=videos&topic={quote(topic)}",
                cta_label=f"在影音專區播放「{topic}」",
                body_html=body,
                schema_obj=schema,
                updated_iso=now_iso,
            ),
            priority="0.7",
        )
        video_chips.append((fname, topic, len(v_items)))

    # 4. seo/index.html (Master CollectionPage)
    idx_body = f"""
      <h2>熱門常青專頁</h2>
      <div class="chip-grid">
        <a class="chip" href="./free-courses.html">公費／免費長照課程 <span>{len(free_list)}</span></a>
        <a class="chip" href="./caregiver-training.html">照服員資格訓練班 <span>{len(cg_list)}</span></a>
        <a class="chip" href="./ltc-credits-120.html">115 新制 120 點積分換證 <span>{len(credit_list)}</span></a>
        <a class="chip" href="./ltc-degrees.html">全台長照學歷／學分班 <span>{len(acad_sorted)}</span></a>
        <a class="chip" href="./dementia-courses.html">失智照護專門課程 <span>{len(dementia_list)}</span></a>
      </div>

      <h2>依縣市查詢職訓與積分課程（{len(county_chips)} 個縣市）</h2>
      <div class="chip-grid">
        {"".join(f'<a class="chip" href="./{esc(fn)}">{esc(ct)} <span>{cnt}</span></a>' for fn, ct, cnt in county_chips)}
      </div>

      <h2>8 大精選影音與大學公開課主題（{len(videos)} 部）</h2>
      <div class="chip-grid">
        {"".join(f'<a class="chip" href="./{esc(fn)}">{esc(tp)} <span>{cnt}</span></a>' for fn, tp, cnt in video_chips)}
      </div>
    """
    idx_schema = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "name": "全台長照課程與免費公開課索引｜銀家長照課程",
        "url": f"{SITE_URL}/seo/",
        "description": f"彙整全台 {len(training)} 筆職訓與積分課程、{len(academic)} 筆學歷學分班及 {len(videos)} 部精選影音與大學公開課。",
        "isPartOf": {"@type": "WebSite", "name": "銀家長照課程", "url": f"{SITE_URL}/"},
    }
    write_seo(
        "index.html",
        render_page(
            filename="index.html",
            title="全台長照課程、照服員訓練與公開課索引｜銀家長照課程",
            description=f"一站瀏覽全台 {len(training)} 筆職訓與 120 點積分課、{len(academic)} 筆長照學歷專班與 {len(videos)} 部免費教學影音與大學公開課。",
            h1="全台長照課程與免費公開課索引",
            lead="依需求專頁、縣市地區與 8 大影音主題整理常青靜態目錄，每週隨課程資料排程自動更新。",
            breadcrumb_label="總索引",
            stats_html=(
                f'<span class="stat-pill">職訓積分 {len(training)} 筆</span>'
                f'<span class="stat-pill">學歷專班 {len(academic)} 筆</span>'
                f'<span class="stat-pill">精選影音 {len(videos)} 部</span>'
            ),
            cta_url=f"{SITE_URL}/",
            cta_label="前往完整互動看板",
            body_html=idx_body,
            schema_obj=idx_schema,
            updated_iso=now_iso,
        ),
        priority="0.9",
    )

    # 5. sitemap.xml & robots.txt
    urls = [("", "1.0")] + generated
    sitemap_entries = "\n".join(
        f"  <url>\n    <loc>{SITE_URL}/{rel}</loc>\n    <lastmod>{today_date}</lastmod>\n    <changefreq>weekly</changefreq>\n    <priority>{prio}</priority>\n  </url>"
        for rel, prio in urls
    )
    sitemap_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{sitemap_entries}
</urlset>
"""
    (ROOT / "sitemap.xml").write_text(sitemap_xml, encoding="utf-8")

    robots_txt = f"""User-agent: *
Allow: /

Sitemap: {SITE_URL}/sitemap.xml
"""
    (ROOT / "robots.txt").write_text(robots_txt, encoding="utf-8")

    print(f"Generated {len(generated)} SEO pages in seo/ + sitemap.xml ({len(urls)} URLs) + robots.txt")


if __name__ == "__main__":
    main()
