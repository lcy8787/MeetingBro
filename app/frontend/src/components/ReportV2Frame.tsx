import { useEffect, useRef, useState } from "react";
import type { ReportRevision } from "../types";
import { reportTitle } from "../types";
import { reportHtmlUrl } from "../system/backendApi";
import { t } from "../i18n";

// This sandbox shows the exact offline export template. Only the built-in,
// CSP-hashed script runs; the frame cannot access the App's DOM or storage.
export function ReportV2Frame({ report }: { report: ReportRevision }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(900);
  const [loaded, setLoaded] = useState(false);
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
    {!loaded && <p role="status">{t("Loading report…")}</p>}
    <iframe ref={frame} title={reportTitle(report.document)} src={reportHtmlUrl(report)}
      sandbox="allow-scripts allow-modals" style={{ width: "100%", height, maxHeight: "82vh", minHeight: 420, border: 0, display: "block", borderRadius: 16 }} />
  </div>;
}
