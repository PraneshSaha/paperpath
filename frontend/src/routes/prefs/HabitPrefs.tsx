/** Preferences → Habit: goal floor/ceiling, day rollover, require-a-pass default, daily reminder (M4). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useToast } from "../../components/toast";
import { Button } from "../../components/ui/button";
import { Card, CardHeader } from "../../components/ui/card";
import { CheckboxField, ErrorText, Field } from "../../components/ui/field";
import { Pill } from "../../components/ui/pill";
import { QueryState } from "../../components/ui/state";
import { Toolbar } from "../../components/ui/toolbar";
import { habit, type HabitSettings } from "../../lib/learn";

const HOURS = [0, 1, 2, 3, 4, 5, 6];

function notifyState(): NotificationPermission | "unsupported" {
  return typeof Notification === "undefined" ? "unsupported" : Notification.permission;
}

export function HabitPrefs() {
  const qc = useQueryClient();
  const toast = useToast((s) => s.show);
  const q = useQuery({ queryKey: ["habit-settings"], queryFn: habit.settings });
  const [draft, setDraft] = useState<HabitSettings | null>(null);
  const [perm, setPerm] = useState(notifyState());
  useEffect(() => {
    if (q.data && !draft) setDraft(q.data);
  }, [q.data, draft]);
  const save = useMutation({
    mutationFn: habit.save,
    onSuccess: (d) => {
      qc.setQueryData(["habit-settings"], d);
      void qc.invalidateQueries({ queryKey: ["today"] });
      setDraft(d);
      toast("Saved");
    },
  });
  if (!draft) return <QueryState pending={q.isPending} error={q.error}>{null}</QueryState>;
  const dirty = JSON.stringify(draft) !== JSON.stringify(q.data);
  const set = (p: Partial<HabitSettings>) => setDraft({ ...draft, ...p });
  const bad = draft.daily_goal_ceiling < draft.daily_goal_floor;

  const toggleReminder = async (on: boolean) => {
    set({ reminder_enabled: on });
    // ask for permission only when you switch it on, never on page load
    if (on && notifyState() === "default") setPerm(await Notification.requestPermission());
  };

  return (
    <div className="flex flex-col gap-3">
      <Card role="region" aria-labelledby="goal-h">
        <CardHeader title={<h2 id="goal-h">Daily goal</h2>} />
        <p className="text-[13px] text-muted">
          Each day's goal is the median of your last 14 active days plus 5%, never more than 15% above the last goal, and kept between
          the floor and the ceiling. After a missed day it drops to 90% of the previous one.
        </p>
        <div className="flex flex-wrap gap-4">
          <Field label="Goal floor (points)" htmlFor="h-floor">
            <input id="h-floor" type="number" min={1} max={200} className="w-24" value={draft.daily_goal_floor} onChange={(e) => set({ daily_goal_floor: Number(e.target.value) })} />
          </Field>
          <Field label="Goal ceiling (points)" htmlFor="h-ceil">
            <input id="h-ceil" type="number" min={1} max={500} className="w-24" value={draft.daily_goal_ceiling} onChange={(e) => set({ daily_goal_ceiling: Number(e.target.value) })} />
          </Field>
          <Field label="Day starts at" htmlFor="h-hour" hint="Late-night reading before this hour counts for the day before.">
            <select id="h-hour" value={draft.day_rollover_hour} onChange={(e) => set({ day_rollover_hour: Number(e.target.value) })}>
              {HOURS.map((h) => (
                <option key={h} value={h}>
                  {String(h).padStart(2, "0")}:00
                </option>
              ))}
            </select>
          </Field>
        </div>
        {bad && <p className="text-[13px] text-bad">The ceiling can't be below the floor.</p>}
        <dl className="kv">
          <dt>Freezes</dt>
          <dd>Earn 1 for every 7 days you meet the goal; hold at most 2. A missed day uses one automatically and keeps your streak.</dd>
          <dt>Points</dt>
          <dd>Reading 1 per active minute · quiz 5 + 10 × score · review card 0.5 (up to 15 a day) · note of 50+ words 1 · path finalised 2</dd>
        </dl>
      </Card>

      <Card role="region" aria-labelledby="rd-pref-h">
        <CardHeader title={<h2 id="rd-pref-h">Research checklist</h2>} />
        <CheckboxField
          label="Show the research day checklist on Today"
          checked={draft.research_checklist}
          onChange={(v) => set({ research_checklist: v })}
        />
        <p className="text-[13px] text-muted">
          Five research habits, ticked by what you do in PaperPath (runs, findings, the journal, discussions, the Research board); 3 points each, up to
          15 a day. They count toward the day's goal but don't raise it. Off hides the card and stops new research points; past days
          keep theirs.
        </p>
      </Card>

      <Card role="region" aria-labelledby="quiz-h">
        <CardHeader title={<h2 id="quiz-h">Paper quizzes</h2>} />
        <div className="flex flex-wrap items-center gap-2 text-[13px]">
          <Pill tone="acc">Required</Pill> Finish the paper's quiz to unlock the next spine paper.
        </div>
        <CheckboxField label="Also require a pass (70% or more) on new paths" checked={draft.require_quiz_pass} onChange={(v) => set({ require_quiz_pass: v })} />
        <p className="text-[13px] text-muted">
          Off: a lower score still unlocks the next paper, but every miss becomes a review card and a retake with fresh questions is
          offered. Each path can override this from its menu.
        </p>
      </Card>

      <Card role="region" aria-labelledby="rem-h">
        <CardHeader title={<h2 id="rem-h">Daily reminder</h2>} />
        <div className="flex flex-wrap items-center gap-3">
          <CheckboxField label="Remind me if the goal isn't met by" checked={draft.reminder_enabled} onChange={(v) => void toggleReminder(v)} />
          <input type="time" aria-label="Reminder time" value={draft.reminder_time} onChange={(e) => set({ reminder_time: e.target.value })} className="w-32" />
        </div>
        <p className="text-[13px] text-muted" data-testid="notify-state">
          {perm === "unsupported" && "This browser can't show notifications."}
          {perm === "denied" && "Notifications are blocked for this site in the browser, so the reminder can't show. Allow them in the site settings."}
          {perm === "granted" && "Shown as a browser notification while a PaperPath tab is open."}
          {perm === "default" && "Shown as a browser notification while a PaperPath tab is open. The browser asks for permission when you switch it on."}{" "}
          For a reminder with no tab open, run <code className="mono">paperpath remind install --at {draft.reminder_time}</code>.
        </p>
      </Card>

      <Toolbar end>
        <Button variant="ghost" disabled={!dirty} onClick={() => setDraft(q.data ?? null)}>
          Discard
        </Button>
        <Button variant="primary" disabled={!dirty || bad || save.isPending} onClick={() => save.mutate(draft)}>
          Save
        </Button>
      </Toolbar>
      <ErrorText error={save.error} />
    </div>
  );
}
