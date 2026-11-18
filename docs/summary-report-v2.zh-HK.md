# Phase 1：場景摘要 V2

新摘要以 `schema_version: "2.0"` 表達內容，模型只能填寫受控資料；渲染器負責 HTML、CSS 與互動。錄音、ASR、手動／定時／停止後摘要的觸發條件沿用既有流程。

## 模組與資料流

| 檔案 | 責任 |
| --- | --- |
| `reports/v2_schema.py` | `SummaryReportV2`、6 種 archetype、5 種 theme、15 種 discriminated-union blocks、單區塊格式降級 |
| `reports/v2_prompt.py` | 場景編排、反單調約束、粵英書面化、完整 provider JSON Schema |
| `reports/v2_validation.py` | 逐段來源範圍、原話比對、由實際逐字稿產生時間標籤、數值與百分比驗證 |
| `reports/generator.py` | 單次模型呼叫、code fence 解析、V2 分段合併、部分摘要及舊格式回應相容路徑 |
| `reports/svg.py` | 靜態 SVG 白名單；禁用外部參照、腳本、事件、style、動畫、foreignObject 及 XML entity |
| `reports/v2_render.py`、`reports/v2.css` | App 與離線 HTML 共用模板、深色畫面與五套強調色、響應式版面及列印樣式 |
| `reports/v2_markdown.py` | 全部積木的 Markdown 表格、正誤引用、折疊問答、待辦與惰性 SVG |
| `schemas.py`、`storage/db.py` | V1／V2 聯集讀取、來源所屬會議檢查、版本與最終工作原子儲存、歷史標題讀取 |
| `main.py` | 指定會議、報告 ID 及版本的唯讀 HTML／Markdown 端點 |
| `ReportView.tsx`、`ReportV2Frame.tsx` | 依版本選擇舊 React 視圖或 V2 沙箱 iframe |
| `RecorderView.tsx`、`backendApi.ts`、`types.ts` | V2 標題、複製 Markdown、版本與載入契約 |

V2 的頂層為 `schema_version`、`archetype`、`theme`、`meta`、`parts`。應用另保存 `generation_method`、`language`、`coverage`、`missing_parts`、`warnings`，模型不能指定這些執行狀態。`source_refs` 可省略；生成時省略的區塊會綁定當前逐字稿分段，已有引用則必須屬於該段。超過 64 個來源的分段如缺少明確引用，只作分段範圍驗證。來源抽屜永遠顯示資料庫中的實際逐字稿與時間，並不執行模型提供的標記。

引文與指定片段對不上時，積木仍會顯示總結，並在下方標示待核對的時間。逐字稿來源預設收合。未能對上的引文不會當作原話匯出。

若歷史錄音顯示數值核實失敗，後端會略去含該數值的積木或標題文字，並在保留下來的摘要顯示提示。當整段都沒有可核實的積木，錯誤位置會列出逐字稿分段、章節及積木索引（從 0 起算）。

「單次回覆長度上限」表示供應商回報 `finish_reason=length`。每次請求會要求精簡章節、短引用及少量積木。若供應商在後續積木中途截斷 JSON，後端可核實已完整輸出的積木並發布部分摘要，標示受影響的錄音時段。若首個積木尚未完整輸出且其他分段均不可用，該次生成仍會失敗，可改用支援較長輸出的摘要模型再生成。

每個新的 V2 報告要求至少四種積木；相鄰不同類型由提示詞編排。若格式降級或分段失敗導致類型不足，保留可驗證內容並顯示提示，避免為湊版面編造事實。引用及數值檢查可擋住明確不符的資料，但不能證明所有語義推論正確，應使用來源抽屜核對重要內容。

舊紀錄不會在讀取時被改寫，無版本及明確 `1.0` 格式仍可開啟與匯出；重新生成向模型要求 V2。仍保留原有舊格式回應解析，以便兼容既有相容供應商與回放測試。

## 在 App 驗收

1. 重新啟動 MeetingBro，於設定選擇可用的摘要模型及目標語言。此升級本身不下載模型。
2. 在歷史記錄選取已有逐字稿的錄音，點擊 **Generate summary／產生摘要**；舊版本仍可透過版本選單查看。
3. 分別使用倫理政策辯論、病句／IPA 課堂、口頭展示備考等內容。檢查其主題、章節與元件組合依內容變化；例如 IPA 微卡片與正誤對照、備考權重條與步驟卡、辯論觀點卡與因果鏈。
4. 點擊章節膠囊跳轉；開啟自測解析及逐字稿來源；測試全部展開／收合與待辦勾選。App 的 iframe 使用自身捲動區域，章節導覽保持置頂。
5. 從分享選單匯出，直接在無網路環境開啟 `meeting-report.html`；確認與 App 相同的深色版式及互動。列印使用白底。`summary.md` 包含所有積木與來源。
6. 點擊報告的 **列印／PDF**，選擇儲存為 PDF。列印前會展開答案及來源，保留色條與主題色，並避免卡片跨頁切斷；列印後恢復原本的展開狀態。

離線 HTML 的勾選可在瀏覽器允許 localStorage 時跨重載保存；App 沙箱只在當次檢視保存勾選，不會將其當成會議資料庫的任務完成狀態。

## 自動驗證

```sh
app/backend/.venv/bin/python -m pytest tests/ -q
cd app/frontend
npm run build
node --test electron/*.test.cjs
```

`tests/test_summary_v2.py` 的三個離線場景共同覆蓋全部 15 種積木、生成／儲存／匯出、單區塊降級、跨會議引用拒絕、數值與百分比、SVG／文字 XSS、明確 V1、分段部分摘要及最終工作儲存。`tests/test_summary_v2_browser.py` 使用全新 Chrome profile，驗證零外部資源、自測與來源展開、勾選保存、390px 窄版、列印 PDF、列印後狀態恢復及不具同源權限的 iframe。沒有 Chrome 的環境會明確略過瀏覽器測試。
