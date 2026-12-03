import { t } from "../i18n";
import type { SummaryKind } from "../types";

export function summaryKindLabel(kind: SummaryKind) {
  return t(kind === "lesson" ? "Lesson notes" : "Meeting summary");
}

export function SummaryKindSelect({ value, onChange }: { value: SummaryKind | ""; onChange: (kind: SummaryKind | "") => void }) {
  return <label className="mb-summary-kind">{t("Summary type")}
    <select value={value} onChange={event => onChange(event.target.value as SummaryKind | "")}>
      <option value="">{t("Choose…")}</option>
      <option value="meeting">{summaryKindLabel("meeting")}</option>
      <option value="lesson">{summaryKindLabel("lesson")}</option>
    </select>
  </label>;
}
