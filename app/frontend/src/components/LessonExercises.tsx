import { useEffect, useRef, useState } from "react";
import { t } from "../i18n";
import { addLessonExercise, fetchLessonExercises, type LessonExercise } from "../system/backendApi";
import type { ReportRevision, SummaryReportV2 } from "../types";

function ExerciseQuestion({ exercise }: { exercise: LessonExercise }) {
  const [answer, setAnswer] = useState<number | null>(null);
  const correct = answer === exercise.correct_index;
  return <fieldset className="lesson-exercise">
    <legend>{exercise.question}</legend>
    {exercise.options.map((option, index) => <label key={index}>
      <input type="radio" name={exercise.id} checked={index === answer}
        onChange={() => setAnswer(index)} /> {option}
    </label>)}
    <div aria-live="polite">
      {answer !== null && <p>{correct ? t("Correct.") : t("Try another answer.")} {exercise.explanation}</p>}
    </div>
    {answer !== null && <details><summary>{t("Lesson source")}</summary><p>{exercise.source_quote}</p></details>}
  </fieldset>;
}

export function LessonExercises({ report, parts }: { report: ReportRevision; parts: SummaryReportV2["parts"] }) {
  const [partId, setPartId] = useState(parts[0]?.part_id ?? "");
  const [exercises, setExercises] = useState<LessonExercise[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<{ partId: string; id: string } | null>(null);
  const inFlight = useRef(false);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setLoadFailed(false);
    fetchLessonExercises(report).then(items => {
      if (active) setExercises(items);
    }).catch(() => {
      if (active) setLoadFailed(true);
    }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [report.meeting_id, report.report_id, report.revision, reload]);

  async function add() {
    if (inFlight.current || !partId) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      if (pending.current?.partId !== partId) pending.current = { partId, id: crypto.randomUUID() };
      const item = await addLessonExercise(report, partId, pending.current.id);
      pending.current = null;
      setExercises(items => items.some(saved => saved.id === item.id) ? items : [...items, item]);
    } catch (err) {
      setError(err instanceof Error && err.message.startsWith("Configure a summary model")
        ? err.message : "Could not add the exercise. Please try again.");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return <section className="lesson-practice" aria-label={t("AI extension exercises")}>
    <h3>{t("AI extension exercises")}</h3>
    {loadFailed ? <p role="alert">{t("Could not load lesson exercises.")} <button type="button" onClick={() => setReload(value => value + 1)}>{t("Retry")}</button></p> : <>
      {parts.length > 1 && <label>{t("Lesson section")} <select value={partId} disabled={busy}
        onChange={event => { setPartId(event.target.value); setError(""); }}>
        {parts.map(part => <option key={part.part_id} value={part.part_id}>{part.part_title}</option>)}
      </select></label>}
      <button type="button" disabled={busy || loading || !partId} onClick={() => void add()}>
        {busy ? t("Generating exercise…") : t("Add a practice question")}
      </button>
      {error && <p role="alert">{t(error)}</p>}
      {exercises.filter(item => item.part_id === partId).map(item => <ExerciseQuestion key={item.id} exercise={item} />)}
    </>}
  </section>;
}
