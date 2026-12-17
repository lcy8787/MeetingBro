import { useEffect, useState } from "react";
import { t } from "../i18n";
import { backendRequest } from "../system/backendApi";
import "./GenerationProgress.css";

const stages = {
  queued: "Waiting to start",
  inventory: "Reading the transcript",
  planning: "Organizing topics",
  writing: "Writing the summary",
  review: "Reviewing sections",
  saving: "Saving the summary",
};
interface Progress {
  stage: keyof typeof stages;
  index: number;
  total: number;
  percent: number;
  remaining_seconds: number | null;
  overrun?: boolean;
}

function eta(progress: Progress | null) {
  const seconds = progress?.remaining_seconds;
  if (!seconds) return t("Estimating time…");
  if (progress.overrun && progress.index === progress.total) return t("Taking longer than estimated");
  return seconds < 60 ? t("About {0}s left", seconds)
    : t("About {0}m {1}s left", Math.floor(seconds / 60), seconds % 60);
}

export function GenerationProgress({ id, running, failed }: { id: string; running: boolean; failed: boolean }) {
  const [progress, setProgress] = useState<Progress | null>(null);
  const [visible, setVisible] = useState(false);
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    if (!running) {
      const timeout = window.setTimeout(() => { setVisible(false); setProgress(null); }, 1200);
      return () => window.clearTimeout(timeout);
    }
    setVisible(true);
    setProgress(null);
    setOffline(false);
    const controller = new AbortController();
    let timer: number;
    async function poll() {
      try {
        const res = await backendRequest("/meetings/" + encodeURIComponent(id) + "/reports/progress",
          { signal: controller.signal, cache: "no-store" });
        if (!res.ok) throw new Error();
        const update: Progress | null = await res.json();
        if (controller.signal.aborted) return;
        if (update) setProgress(update);
        setOffline(false);
      } catch {
        if (!controller.signal.aborted) setOffline(true);
      }
      if (!controller.signal.aborted) timer = window.setTimeout(poll, 850);
    }
    void poll();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [id, running]);

  if (!running && (!visible || failed)) return null;
  const stage = running ? t(stages[progress?.stage ?? "queued"]) : t("Summary ready");
  const percent = running ? progress?.percent ?? 0 : 100;
  const count = running && progress && progress.total > 1 ? " · " + progress.index + " / " + progress.total : "";
  return <div className="mb-progress">
    <div><strong role="status">{stage}{count}</strong>
      {running && <span>{offline ? t("Reconnecting…") : eta(progress)}</span>}
      <b>{percent}%</b>
    </div>
    <div role="progressbar" aria-label={t("Summary progress")} aria-valuemin={0} aria-valuemax={100}
      aria-valuenow={percent} aria-valuetext={stage + count + " · " + percent + "%"}>
      <i style={{ width: percent + "%" }} />
    </div>
  </div>;
}
