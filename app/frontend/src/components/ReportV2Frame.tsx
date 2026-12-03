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
  const [frameUrl, setFrameUrl] = useState<string>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    let url: string | undefined;
    setLoaded(false);
    setFailed(false);
    setFrameUrl(undefined);
    fetchReportHtml(report, controller.signal).then((content) => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(new Blob([content], { type: "text/html;charset=utf-8" }));
      setFrameUrl(url);
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [report]);
  useEffect(() => {
    function receive(event: MessageEvent) {
      if (event.source !== frame.current?.contentWindow || event.data?.type !== "meetingbro-report-height") return;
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
    {frameUrl && <iframe ref={frame} title={reportTitle(report.document)} src={frameUrl}
      sandbox="allow-scripts allow-modals" style={{ width: "100%", height, maxHeight: "82vh", minHeight: 420, border: 0, display: "block", borderRadius: 16 }} />}
  </div>;
}
