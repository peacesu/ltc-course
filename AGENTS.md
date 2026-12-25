# 銀家長照課程（course.enjoycare.tw）開發交接與專案規則（AGENTS.md）

本文件為 `peacesu/ltc-course`（正式站：`https://course.enjoycare.tw/`）的唯一開發規範與交接手冊，整合《更新與保留規則 v8（2026-12-25）》與《B2B2C 槓桿開發企劃書》。所有後續修改均須嚴格遵守本檔規定。

## 〇、上線與協作規則（優先於本檔其他內容）

1. main 一更新就會上線。任何修改都要從最新的 main 開分支、推送分支、開 Pull Request，附上電腦和手機預覽；由站長親自按合併才上線。不可直接推送到 main，也不可自己合併。
2. 開工前和推送前都要 git pull --rebase origin main。禁止 force push 到 main。一個 Pull Request 只做一件事；除非任務就是改資料，不要包含 data/ 的檔案，有衝突時以線上版為準。
3. 本程式庫只由 Antigravity 修改；總站、總後台、樂活小鎮由 Claude 修改。
4. 通行證、隱私權說明、firestore.rules、Firebase 與 LINE 的登入設定由 Claude 維護，需要修改時寫「跨站需求單」，不要動手。
5. 凡是多收集使用者資料、動到 LINE 官方帳號、會產生費用、或要刪除檔案，一律先停下來問站長。
6. 總站與總後台會讀取本站的資料檔，檔名、路徑、欄位名稱不可更改（清單見《三站協作分工與規則》第五節）。
   - **被讀取的資料檔與欄位**（新增欄位可以；要改名或改既有欄位須先寫跨站需求單）：
     - `data/manifest.json`（總站首頁、總後台讀）：`training_count`、`academic_count`、`video_count`、`qa_status`、`updated_at`
     - `data/quarantine.json`（總後台讀）：陣列（或 `items`），每筆的 `reason_label`
     - `reports/qa_report.json`（總後台讀）：`broken_links`
     - `admin.html`（總後台直接連結）：不可改名
   - **`users/{uid}` 可寫的欄位**（一律用 `{ merge: true }`；不寫別站欄位，也不自己寫由通行證管理的 `profile`；新增頂層欄位須先寫跨站需求單）：
     - `displayName`、`courseData`、`savedIds`、`helpfulIds`、`creditCalc`、`updatedAt`
     - 通行證會讀取 `courseData.savedItems` 顯示收藏，結構不可改
   - **不能改的網址參數**：
     - `?tab=videos`（樂活小鎮與總站使用，保持可用）
7. 不讀取、不顯示、不提交任何密碼、金鑰或權杖。

## 1. 專案基本資訊與跨站分工

| 項目 | 設定值 / 說明 |
|---|---|
| 正式網址 | `https://course.enjoycare.tw/` |
| GitHub Repo | `peacesu/ltc-course`（GitHub Pages，`main` 分支） |
| GA4 追蹤代碼 | `G-393PNESDFJ`（本站專用，不可與他站混用） |
| Firebase 專案 | `enjoy-casual`（四站共用 Spark 免費方案） |
| 課程站 LINE LIFF ID | `2013047300-DTnFRj3W`（存於 `firebase-config.js`） |
| 共用隱私權說明 | `https://enjoycare.tw/privacy.html`（五站共用，由 Claude 維護） |
| 共用通行證腳本 | `https://enjoycare.tw/pass/enjoy-pass.js?v=2.0.0`（由 Claude 維護） |
| 樂活小鎮正式網址 | `https://play.enjoycare.tw/`（**禁止使用 `peacesu.github.io`**） |
| 據點合作聯繫信箱 | `peacesu@muse.ai` |
| SEO 自動更新排程 | `.github/workflows/update-courses.yml`（每週一、週四 06:00 自動執行 `scripts/generate_seo_pages.py`） |

## 2. 開工前必做檢查（GitHub-First 鐵律）

1. **一律從最新 `main` 分支開工**：動手前先執行 `git pull origin main`，絕不沿用對話或快取中的舊版檔案，也不要從頭重寫 `index.html`。
2. **新版底稿檢核**：修改 `index.html` 前，先搜尋字串 `請固定用同一種登入`。若找不到，代表檔案過舊，請立即停止並向站長確認。
3. **最小變更原則**：只修改本次任務要求的區塊，不要順手重排、精簡或重構未要求修改的程式碼。
4. **SEO 頁修改原則**：目前 `seo/` 共有 32 個靜態頁，由 `scripts/generate_seo_pages.py` 定期重生。**禁止手動逐頁修改 `seo/*.html`**，任何調整一律改 `scripts/generate_seo_pages.py` 後重新產生。

## 3. 絕對不能碰的跨站紅線

### 3.1 禁止覆寫或產生的檔案
- **不可覆寫或刪除**：`firebase-config.js`、`CNAME`、`pass/enjoy-pass.js`（外部載入）。
- **嚴禁產生或修改 `firestore.rules`**：銀家四站共用同一份 Firestore 規則，正本在 `casual-mj` 程式庫由 Claude 統一維護。若新功能需要調整資料庫權限，請僅列出需求交由站長轉交 Claude 修改。

### 3.2 登入、LINE LIFF 與銀家通行證 v2
- 所有註解標有 **「【請保留】」** 的區塊必須整段原封不動保留，名稱不可更改。
- **LINE LIFF 手機登入**：保留 `initLiffOnce`、`openSiteInLineApp`、`signInLineViaLiff`、`signInWithCredential`、`intent://app/`；手機端 LINE 登入僅走 LIFF，不可改回 `signInWithPopup` 或 `signInWithRedirect`。
- **銀家通行證**：保留 `window.EnjoyPassHost` 與頁尾 `enjoy-pass.js` 載入器；這三個按鈕 ID 不可改名：`btnAuthAction`、`btnSeniorMode`、`btnTriggerLineLogin`。
- **登入視窗統一提示**：由註解標有「【請保留】」的程式（class `ep-linehint`）自動插入 **「請固定用同一種登入，紀錄才接得上」**。
  - 不可改回舊版「建議固定用 LINE」，也不要在其他地方重複寫一次。
  - 按鈕順序固定為 **LINE 在前、Google 在後**，兩者皆須保留。

### 3.3 Firestore 資料讀寫規範
- **會員文件 `users/{uid}`**：寫入時一律使用 `{ merge: true }`，不可覆蓋整份文件。
- **互動統計 `item_stats`**（資料庫規則會直接擋掉不合規寫入）：
  - 瀏覽、實用、收藏一次只更新**一個**欄位，僅能使用 `FieldValue.increment(1)` 或 `increment(-1)`。
  - 每次寫入皆須帶 `updatedAt: FieldValue.serverTimestamp()` 與 `{ merge: true }`。
  - 星等統計（`ratingSum`、`ratingCount`）必須**先**寫入 `video_reviews/{影片}/reviews/{uid}`，**再**更新統計，且首次加分須與評價星數一致；不可新增未定義欄位或直接寫入總數。
- **唯讀集合**：`ctrl/{uid}` 與 `review_hidden` 均為唯讀，絕不可寫入或列出全部文件。

### 3.4 影片評價表、停用帳號與隱藏評價（2026-12-24 改版）
- **UI 順序不可變**：頭像和名稱 → 星星 → 心得輸入框 → 標籤 → 送出按鈕 → 確認訊息。
- **核心行為**：
  - 不預設星等：`const myRating = myReview ? Number(myReview.rating) : 0;`（絕不可改回 `5`）。
  - 未點星星擋下送出，顯示「請先評分！」且不寫入資料；修改舊評價時帶回原星數。
  - 送出結果常駐於按鈕下方 `reviewNotice`（「✅ 感謝您的評價！」或「✅ 已更新您的評價！」），不額外跳黑色 toast 以免手機端互相遮擋。
  - 日期一律用台灣時間 `twDate()`，不可用 `toISOString().slice(0, 10)`。
- **停用帳號與錯誤處理**：
  - `siteOffReason()` 唯讀 `ctrl/{uid}`，停用時將評價表單替換為 `reviewOff` 說明框（顯示原因與聯絡信箱）。
  - 送出失敗先判錯誤碼：`permission-denied` 為資料庫拒絕，**不可顯示為網路問題**；其他錯誤才提示檢查網路。
  - `showToast(文字, true)` 用於失敗與提醒（圖示 ⚠️，`toastIcon`）；停用帳號按收藏時提示「已收藏在這台裝置（帳號停用中，不會同步）」。
- **評價被管理員隱藏（`review_hidden`）**：
  - 被隱藏的評價已移至 `review_hidden/{影片編號}__{uid}`，前端不另做過濾。
  - 僅在送出遭 `permission-denied` 拒絕時，才讀取使用者自己那一筆 `review_hidden` 文件（不可每次開影片都讀），並以 `textContent`（禁止 `innerHTML`）將原因與聯絡信箱顯示於 `reviewNotice`。
- **禁止改名的識別字**：`review_hidden`、`hidWhy`、`siteOffReason`、`reviewOff`、`toastIcon`、`reviewStarBox`、`reviewStarPicker`、`reviewStarWord`、`reviewNotice`、`REVIEW_STAR_WORDS`、`twDate`、`btnSubmitReview`、`ep-linehint`。

### 3.5 隱私權說明與個資紅線
- 保留兩處 `https://enjoycare.tw/privacy.html` 連結：登入視窗（Google 登入鈕下方，標註 `【請保留】隱私權說明`）與頁尾。
- 頁尾保留 `pt-5 pb-24 sm:pb-5`，避免手機端回頂端按鈕遮擋隱私權連結。
- **禁止撰寫不實保證**：不可出現「不會上傳」、「僅本人可見」、「完全匿名」等字樣（可寫「其他使用者看不到」）。
- **新增收集資料前須停下回報**：若新功能（如據點登記表單、定位、上傳檔案、新會員欄位或新追蹤工具）會多收集任何使用者資料，**上線前務必先提醒站長讓 Claude 更新 `enjoycare.tw/privacy.html`**。

### 3.6 GA4、SEO 與網域規範
- **GA4（`G-393PNESDFJ`）**：
  - `index.html` 保留 `<head>` 內（JSON-LD 後、Google Fonts `preconnect` 前）的唯一 GA4 區塊，以及 `window.gtag("event", "outbound_course_click", payload);`。
  - 不可加入第二份 GA、不可加 `GTM-`、不可改回 `G-XXXXXXXXXX`。
  - **嚴禁將個人資料（姓名、電話、Email、LINE ID、會員 uid）送進 GA 事件**。
- **`scripts/generate_seo_pages.py`**：
  - 保留 `GA_SNIPPET` 常數（含 `if(location.hostname!=='course.enjoycare.tw')return;` 判斷，不可移除）與頁面範本中的 `{GA_SNIPPET}</head>`。
  - 新增頁面範本時同樣須加上 `{GA_SNIPPET}</head>`，且不可將 JS 大括號直接貼入 Python f-string。
- **樂活小鎮網址統一**：所有連結一律使用 `https://play.enjoycare.tw/`（`index.html` 至少 2 處、`scripts/generate_seo_pages.py` 1 處），全站不可出現 `peacesu.github.io`。

## 4. 產品定位、法規（SaMD）與 UI/UX 規格

### 4.1 B2B2C 產品定位與邊界
- **免登入瀏覽原則**：課程目錄、120 點積分資訊與影音學習資源維持免登入瀏覽，最大化 SEO 自然流量。
- **B 端／專業人員（短期主攻）**：以「免費數位教具包（將《樂活小鎮》包裝為據點帶動教具）」與「免費 120 點長照積分課聚合」吸引照服員、社工與據點志工，引導選填「所屬據點名稱／職稱」並加入銀家 LINE OA（自動貼標 `B2B_照服員/據點`）。
- **C 端／照護家屬（40–55 歲子女）**：承接來自 LINE OA 或《長照日報》失智照護文章的家屬流量，聚焦居家照護技巧、情緒應對、輔具使用等輕量內容；初期採外部優質課程分潤（Affiliate）或 LINE 報名小型線上講座，**不自建重型付費 LMS**。
- **導流禁忌**：**絕不從《樂活小鎮》（`play.enjoycare.tw`）直接向長輩推銷《長照課程》**。

### 4.2 SaMD 零醫療宣稱紅線
全站所有文案、AI 摘要、家屬分流頁、活動與按鈕文字，**嚴禁出現以下醫療或診斷宣稱字詞**：
- `失智風險`、`認知退化`、`篩檢`、`診斷`、`治療`、`預防失智`

### 4.3 高齡友善與行動端 UI 下限
- 表單與互動元件字級不得小於 `14px`，主要閱讀文字為 `16px`。
- 主要行動呼籲（CTA）與送出按鈕高度至少 `48px`（`min-h-[48px]`）。
- 所有新增橫幅或卡片外層容器須加上 `w-full min-w-0`，防止手機版橫向溢位導致銀家通行證視窗偏移。

## 5. 現有架構速覽（`index.html`）

- **4 大主分頁**：`trainingSection`（職訓・120 點積分・檢定）、`academicSection`（正規長照學歷／學分班）、`guideSection`（資格地圖・115 新制法規防錯 FAQ・逾期換證往前 6 年回推試算）、`videoSection`（精選影音・大學公開課，資料源 `data/auto_videos.json`）。
- **網址參數與路由**：`applySeoUrlParams()` 支援 `?tab=`、`?county=` / `?city=`、`?free=`、`?cat=`、`?topic=`、`?q=`，以及 `#guide`、`#academic`、`#videos`。

## 6. 待開發功能清單（Backlog）

| 優先級 | 項目 | 實作重點與注意事項 |
|---|---|---|
| **P0** | 據點免費數位教具包上線 | 放入已定稿 PDF 至 `assets/enjoy-town-hub-toolkit-v1.pdf`（內含據點聯繫信箱 `peacesu@muse.ai`）；在 `index.html` 的 `<main>` 頂部插入 `#hubToolkitBanner`（`w-full min-w-0`、按鈕 `min-h-[48px]`、`target="_blank" rel="noopener noreferrer"`），並送出無 PII 的 GA4 事件 `toolkit_download`（`asset: 'enjoy-town-hub-toolkit-v1.pdf', source: 'course_banner'`）。 |
| **P1** | 照護家屬專屬分流視圖（`?audience=family`） | 擴充 `applySeoUrlParams()` 支援 `?audience=family`，自動聚焦居家照護技巧、情緒應對、輔具使用等家屬影音與公開課，文案嚴守 SaMD 零醫療宣稱。 |
| **P1** | 「免費 120 點積分課」快捷入口與 SEO 頁 | 強化免費長照積分課的快捷篩選與 `scripts/generate_seo_pages.py` 對應常青落地頁（須保留 `GA_SNIPPET`）。 |
| **P1** | 【暫停，待站長決定】教具包下載後選填據點登記與 LINE OA 貼標引導 | 下載教具包本身可以做；據點登記與貼標先不做（會多收集個資，且 LINE 官方帳號專供樂活小鎮使用）。 |
| **P2** | 外部精選合作課程分潤（Affiliate）卡片與追蹤 | 設計輕量化外連課程卡片資料結構（含分潤連結與揭露標示），以無 PII 的 GA4 事件追蹤外連轉換，不建置重型 LMS。 |
| **P2** | 據點免費數位教具庫擴充 | 將單一教具包橫幅擴充為模組化「據點免費教具區」（帶動指南、A4 護貝捷徑卡、活動流程表等）。 |

## 7. Commit 前必跑：v8 自我檢查清單與驗證指令

每次修改 `index.html` 或 `scripts/generate_seo_pages.py` 後，**必須全部通過以下檢查**才能提交或部署，並在回覆站長時附上檢查結果表：

### 7.1 `index.html` 必檢項目（20 項）

| 搜尋字串 | 應符合條件 |
|---|---|
| `G-393PNESDFJ` | 剛好 2 處 |
| `googletagmanager.com` | 剛好 1 處 |
| `G-XXXXXXXXXX` | 0 處 |
| `GTM-` | 0 處 |
| `outbound_course_click` | >= 1 處 |
| `initLiffOnce`、`openSiteInLineApp`、`signInLineViaLiff` | 皆 >= 1 處 |
| `EnjoyPassHost`、`enjoy-pass.js` | 皆 >= 1 處 |
| `merge: true` | >= 1 處 |
| `siteOffReason`、`reviewOff`、`toastIcon`、`permission-denied` | 皆 >= 1 處 |
| `review_hidden` | 剛好 1 處 |
| `enjoycare.tw/privacy.html` | 剛好 2 處 |
| `建議固定用 LINE` | 0 處 |
| `請固定用同一種登入，紀錄才接得上` | 剛好 1 處 |
| `pt-5 pb-24 sm:pb-5` | 剛好 1 處 |
| `reviewStarWord`、`reviewNotice`、`REVIEW_STAR_WORDS`、`twDate(` | 皆 >= 1 處 |
| `const myRating = myReview ? Number(myReview.rating) : 0;` | 剛好 1 處 |
| `Number(myReview.rating) : 5` | 0 處 |
| `peacesu.github.io` | 0 處 |
| `href="https://play.enjoycare.tw/"` | >= 2 處 |

### 7.2 `scripts/generate_seo_pages.py` 必檢項目（4 項）

| 檢查項目 | 應符合條件 |
|---|---|
| `GA_SNIPPET = ` | 剛好 1 處 |
| `{GA_SNIPPET}</head>` | 每個頁面範本各 1 處 |
| 重新產生後每個 `seo/*.html` 內的 `G-393PNESDFJ` | 每頁皆有 |
| `peacesu.github.io` | 0 處 |

### 7.3 一鍵自我檢查指令（可直接在專案根目錄執行）

```bash
python3 - << 'EOF'
from pathlib import Path
import sys

html = Path("index.html").read_text(encoding="utf-8")
checks = [
    ("G-393PNESDFJ", "==", 2),
    ("googletagmanager.com", "==", 1),
    ("G-XXXXXXXXXX", "==", 0),
    ("GTM-", "==", 0),
    ("outbound_course_click", ">=", 1),
    ("initLiffOnce", ">=", 1),
    ("openSiteInLineApp", ">=", 1),
    ("signInLineViaLiff", ">=", 1),
    ("EnjoyPassHost", ">=", 1),
    ("enjoy-pass.js", ">=", 1),
    ("merge: true", ">=", 1),
    ("siteOffReason", ">=", 1),
    ("reviewOff", ">=", 1),
    ("toastIcon", ">=", 1),
    ("permission-denied", ">=", 1),
    ("review_hidden", "==", 1),
    ("enjoycare.tw/privacy.html", "==", 2),
    ("建議固定用 LINE", "==", 0),
    ("請固定用同一種登入，紀錄才接得上", "==", 1),
    ("pt-5 pb-24 sm:pb-5", "==", 1),
    ("reviewStarWord", ">=", 1),
    ("reviewNotice", ">=", 1),
    ("REVIEW_STAR_WORDS", ">=", 1),
    ("twDate(", ">=", 1),
    ("const myRating = myReview ? Number(myReview.rating) : 0;", "==", 1),
    ("Number(myReview.rating) : 5", "==", 0),
    ("peacesu.github.io", "==", 0),
    ('href="https://play.enjoycare.tw/"', ">=", 2),
]

failed = False
for needle, op, expected in checks:
    cnt = html.count(needle)
    ok = (cnt == expected) if op == "==" else (cnt >= expected)
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] index.html | {needle!r}: {cnt} (expected {op} {expected})")
    if not ok:
        failed = True

seo_py = Path("scripts/generate_seo_pages.py")
if seo_py.exists():
    py_txt = seo_py.read_text(encoding="utf-8")
    for needle, op, expected in [
        ("GA_SNIPPET = ", "==", 1),
        ("{GA_SNIPPET}</head>", ">=", 1),
        ("peacesu.github.io", "==", 0),
    ]:
        cnt = py_txt.count(needle)
        ok = (cnt == expected) if op == "==" else (cnt >= expected)
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] generate_seo_pages.py | {needle!r}: {cnt} (expected {op} {expected})")
        if not ok:
            failed = True

seo_dir = Path("seo")
if seo_dir.exists():
    missing = [p.name for p in sorted(seo_dir.glob("*.html")) if "G-393PNESDFJ" not in p.read_text(encoding="utf-8")]
    status = "PASS" if not missing else "FAIL"
    print(f"[{status}] seo/*.html missing GA4: {len(missing)} {missing[:5]}")
    if missing:
        failed = True

sys.exit(1 if failed else 0)
EOF
```
