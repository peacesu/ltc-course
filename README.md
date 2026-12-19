# 銀家長照課程（course.enjoycare.tw）

銀家 EnJoy 長照生態系第四站，與 `news.enjoycare.tw`（銀家長照日報）、`map.enjoycare.tw`（銀家長照地圖）、銀家樂活小鎮共同組成高齡與長照數位服務矩陣。

## 功能特色
- **雙分區單頁看板**：
  1. **職訓・120點積分・技能檢定**：涵蓋照服員公／自費／隨班附讀、6 年 120 點繼續教育積分（含 115/7/1 起網路積分上限 80 點速查）、4 項特殊訓練（失智／身障／足部／抽吸）、單一級技術士檢定與術科衝刺班。
  2. **正規長照學歷／學分班**：涵蓋全台五專、二技、大學學分學程、研究所碩士暨碩專班與推廣教育學分班。
- **雙軌維護架構**：GitHub Actions 定時更新 `data/auto_courses.json`，`admin.html` 維護 `data/manual_courses.json`（永不被爬蟲覆蓋）。
- **跨站預留欄位**：每筆資料預留 `institution_id`，未來可直接連動 `map.enjoycare.tw` 機構評鑑與第五站長照職缺。

## 快速上線步驟（10 分鐘完成）
1. 在 GitHub 建立新 Repo：`peacesu/ltc-course`（Public）。
2. 將本專案所有檔案解壓後推送至 `main` 分支。
3. 前往 Repo **Settings → Pages**：
   - Source 選 `Deploy from a branch`，Branch 選 `main` / `/ (root)`。
   - Custom domain 填入 `course.enjoycare.tw`（已內附 `CNAME`），並在 DNS 新增 `course` CNAME 指向 `peacesu.github.io`，完成後勾選 **Enforce HTTPS**。
4. 前往 Repo **Settings → Secrets and variables → Actions**：
   - 新增 Repository secret：`GEMINI_API_KEY`（可直接沿用 `ltc-daily` 既有的金鑰）。
5. 手動到 **Actions → Update LTC Courses Dashboard** 按 `Run workflow` 驗證一次完整管線。

## 手動補登與維護
開啟 `https://course.enjoycare.tw/admin.html`（已設 `noindex, nofollow` 且於 `robots.txt` 封鎖），新增或置頂課程後點擊「下載 `manual_courses.json`」，覆蓋至 Repo 的 `data/manual_courses.json` 並推送即可生效。
