import { useEffect, useRef, useState } from "react";
import type { ReportRevision } from "../types";
import { reportTitle } from "../types";
import { fetchReportHtml } from "../system/backendApi";
import { t } from "../i18n";

// This sandbox shows the exact offline export template. Only the built-in,
// CSP-hashed script runs; the frame cannot access the App's DOM or storage.
export function ReportV2Frame({ report }: { report: ReportRevision }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(900);
  const [loaded, setLoaded] = useState(false);
  const [html, setHtml] = useState<string>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setLoaded(false);
    setFailed(false);
    setHtml(undefined);
    fetchReportHtml(report, controller.signal).then((content) => {
      if (controller.signal.aborted) return;
      setHtml(content);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => controller.abort();
  }, [report]);
  useEffect(() => {
    function receive(event: MessageEvent) {
      const iframe = frame.current;
      if (!iframe || event.source !== iframe.contentWindow) return;
      if (event.data?.type === "meetingbro-report-chapter") {
        const offset = event.data.offset;
        const pane = iframe.closest(".mb-scroll, .history__detail");
        if (pane && Number.isFinite(offset) && offset >= 0 && offset <= iframe.clientHeight) {
          pane.scrollBy({ top: iframe.getBoundingClientRect().top - pane.getBoundingClientRect().top + offset - 16 });
        }
        return;
      }
      if (event.data?.type !== "meetingbro-report-height") return;
      const value = event.data.height;
      if (typeof value === "number" && Number.isFinite(value)) {
        setHeight(Math.max(300, Math.min(200000, value)));
        setLoaded(true);
      }
    }
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, []);
  return <div className="report-v2-host">
    {!loaded && <p role="status">{t(failed ? "Could not load the report." : "Loading report…")}</p>}
    {html && <iframe ref={frame} title={reportTitle(report.document)} srcDoc={html} onLoad={() => setLoaded(true)}
      sandbox="allow-scripts" style={{ width: "100%", height, border: 0, display: "block", borderRadius: 16 }} />}
  </div>;
}
