# MeetingBro Dense Long Report

## 目標
錄音完成後產生逐字稿，或匯入既有逐字稿，生成可往下捲動、資訊密集、每節詳盡的 HTML 報告。

## Pipeline
```text
錄音 / 匯入逐字稿
  -> transcript segments（時間戳、講者、文字）
  -> LLM structured JSON（OpenRouter）
  -> validation / normalisation
  -> fixed HTML renderer
  -> code-generated SVG（bars / flow / loop / function / relation）
```

## 原則
- 模型不直接寫 HTML，只回傳結構化 JSON。
- SVG 由程式按 typed diagram spec 生成，避免自由畫圖亂標數字。
- 長報告預設 10–18 節；每節講清背景、細節、例子、風險與證據。
- 冇 API key 時有 offline fallback，仍可生成結構化 HTML。

## CLI
```bash
python scripts/generate_dense_report.py transcript.md -o report.html --title "2383 期末考複習"
OPENROUTER_API_KEY=... python scripts/generate_dense_report.py transcript.md -o report.html
```

## 接入 MeetingBro
錄音流程完成 ASR 後，將 segments 合併成 transcript text，再呼叫：
```python
from meetingbro.reports.dense_long import generate_report
report, html = generate_report(transcript_text, title=meeting_title)
```
匯入逐字稿流程則直接讀 `.md/.txt` 後呼叫同一函數。

## 長逐字稿
10 小時逐字稿會按字元預算分段，段間保留 overlap，避免靜默截斷；每段生成 sections 後再合併成一份長報告。已用 3,600 段合成逐字稿壓力測試。
