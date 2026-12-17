#!/usr/bin/env python3
"""Import a transcript and generate a dense long HTML report.

Examples:
  python scripts/generate_dense_report.py transcript.md -o report.html
  OPENROUTER_API_KEY=... python scripts/generate_dense_report.py transcript.md -o report.html --title "2383 期末考"
"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app' / 'backend'))
from meetingbro.reports.dense_long import write_report

p=argparse.ArgumentParser()
p.add_argument('transcript')
p.add_argument('-o','--output',default='dense-report.html')
p.add_argument('--title',default='會議密集長報告')
p.add_argument('--model',default=None)
p.add_argument('--offline',action='store_true',help='Do not call LLM even if OPENROUTER_API_KEY exists')
a=p.parse_args()
out=write_report(a.transcript,a.output,title=a.title,use_llm=not a.offline,model=a.model)
print(out)
