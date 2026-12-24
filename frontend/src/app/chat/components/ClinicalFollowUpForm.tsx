"use client";

import { FormEvent, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import type { WorkflowField, WorkflowFieldUnit } from "@/services/api/workflowFields";
import type { CompletenessMetadata } from "../types";

// Every detail can be left as Not known: users are never forced to provide
// information. The backend records it as not known and answers anyway.
export const NOT_KNOWN = "Not known";

interface ClinicalFollowUpFormProps {
  completeness: CompletenessMetadata;
  // The chat's language code, e.g. "am": shows the field's translated texts if staff
  // wrote them. The form still sends the English labels and answers.
  language?: string;
  disabled?: boolean;
  onSubmit: (text: string) => void | Promise<void>;
}

interface NumberAnswer {
  amount: string;
  unit: string;
}

// Answers saved before field records existed carry only keys.
function fallbackField(key: string): WorkflowField {
  const label = key.replaceAll("_", " ");
  return { key, label: label.charAt(0).toUpperCase() + label.slice(1), question: "", answer_type: "text" };
}

function initialUnit(field: WorkflowField): string {
  const units = field.units ?? [];
  return units.find((unit) => unit.name === field.default_unit)?.name ?? units[0]?.name ?? "";
}

function formatLimit(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toPrecision(4)));
}

// The allowed range expressed in the selected unit, e.g. "0 to 100 kg".
function rangeText(field: WorkflowField, unit: WorkflowFieldUnit | undefined): string {
  if (!unit || (field.min_value == null && field.max_value == null)) return "";
  const low = field.min_value != null ? formatLimit(field.min_value / unit.factor) : null;
  const high = field.max_value != null ? formatLimit(field.max_value / unit.factor) : null;
  if (low && high) return `${low} to ${high} ${unit.name}`;
  return low ? `at least ${low} ${unit.name}` : `at most ${high} ${unit.name}`;
}

// Matches the backend: the value, converted to the canonical unit, must be in range.
function numberError(field: WorkflowField, answer: NumberAnswer | undefined): string {
  const amount = answer?.amount.trim();
  if (!amount) return "";
  const unit = field.units?.find((item) => item.name === answer?.unit);
  const number = Number(amount);
  if (!unit || !Number.isFinite(number)) return "Enter a number.";
  const canonical = number * unit.factor;
  const tolerance = 1e-9;
  if (
    (field.min_value != null && canonical < field.min_value - tolerance) ||
    (field.max_value != null && canonical > field.max_value + tolerance)
  ) {
    return `Enter a value from ${rangeText(field, unit)}, or choose Not known.`;
  }
  return "";
}

// Replies are read line by line as "Label: answer", so an answer stays on one line.
function oneLine(value: string): string {
  return value.replace(/[\r\n;|]+/g, ", ").replace(/\?/g, "").trim();
}

export default function ClinicalFollowUpForm({ completeness, language, disabled = false, onSubmit }: ClinicalFollowUpFormProps) {
  const id = useId();
  const records = completeness.fields ?? [];
  const requested = [...new Set(completeness.missing_fields)].map(
    (key) => records.find((field) => field.key === key) ?? fallbackField(key),
  );
  const invalidFields = new Set(completeness.invalid_fields ?? []);
  // "" always means Not known.
  const [values, setValues] = useState<Record<string, string>>({});
  const [multi, setMulti] = useState<Record<string, string[]>>({});
  const [numbers, setNumbers] = useState<Record<string, NumberAnswer>>(() =>
    Object.fromEntries(
      requested
        .filter((field) => field.answer_type === "number")
        .map((field) => [field.key, { amount: "", unit: initialUnit(field) }]),
    ),
  );
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const submittingRef = useRef(false);
  const busy = disabled || submitting;
  const invalid = requested.some((field) => field.answer_type === "number" && numberError(field, numbers[field.key]));

  const translation = (field: WorkflowField) => (language ? field.translations?.[language] : undefined);
  const shownLabel = (field: WorkflowField) => translation(field)?.label || field.label;
  const shownHelp = (field: WorkflowField) => translation(field)?.help_text || field.help_text || "";
  // The translated answer at the same position as the English one.
  const shownChoice = (field: WorkflowField, option: string) => {
    const t = translation(field);
    const english = field.choices ?? [];
    const exclusive = field.exclusive_choices ?? [];
    const index = english.indexOf(option);
    if (index >= 0 && t?.choices?.[index]) return t.choices[index];
    const exclusiveIndex = exclusive.indexOf(option);
    if (exclusiveIndex >= 0 && t?.exclusive_choices?.[exclusiveIndex]) return t.exclusive_choices[exclusiveIndex];
    return option;
  };

  const setValue = (key: string, value: string) => setValues((current) => ({ ...current, [key]: value }));
  const setNumber = (key: string, change: Partial<NumberAnswer>) =>
    setNumbers((current) => {
      const previous: NumberAnswer = current[key] ?? { amount: "", unit: "" };
      return { ...current, [key]: { ...previous, ...change } };
    });

  function answer(field: WorkflowField): string {
    if (field.answer_type === "number") {
      const value = numbers[field.key];
      return value?.amount.trim() ? `${value.amount.trim()} ${value.unit}` : NOT_KNOWN;
    }
    if (field.answer_type === "multi_choice") {
      const selected = multi[field.key] ?? [];
      // Keep the record's order so answers read the same every time.
      const ordered = [...(field.exclusive_choices ?? []), ...(field.choices ?? [])].filter((item) => selected.includes(item));
      return ordered.length ? ordered.join(", ") : NOT_KNOWN;
    }
    return oneLine(values[field.key] ?? "") || NOT_KNOWN;
  }

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (invalid || busy || submittingRef.current || !requested.length) return;
    submittingRef.current = true;
    setSubmitting(true);
    setError("");
    // English labels: the backend reads replies in English, whatever is displayed.
    const text = requested.map((field) => `${field.label}: ${answer(field)}`).join("\n");
    try {
      await onSubmit(text);
    } catch {
      setError("Details could not be sent. Your answers are kept. Please try again.");
    } finally {
      submittingRef.current = false;
      setSubmitting(false);
    }
  };

  if (requested.length === 0) return null;

  // One radio group with Not known first, so an answer can be changed or withdrawn.
  function radios(field: WorkflowField, options: string[]) {
    const current = values[field.key] || NOT_KNOWN;
    return (
      <div className="flex flex-wrap gap-2">
        {[NOT_KNOWN, ...options].map((option, index) => {
          const optionId = `${id}-${field.key}-${index}`;
          const checked = current === option;
          return (
            <label
              key={option}
              htmlFor={optionId}
              className={`flex cursor-pointer items-center gap-2 rounded-md border px-3 py-1.5 text-sm ${checked ? "border-primary bg-primary/10 font-medium" : "border-input"}`}
            >
              <input
                id={optionId}
                type="radio"
                name={field.key}
                value={option}
                checked={checked}
                onChange={() => setValue(field.key, option === NOT_KNOWN ? "" : option)}
                className="h-4 w-4 accent-primary"
              />
              {option === NOT_KNOWN ? NOT_KNOWN : shownChoice(field, option)}
            </label>
          );
        })}
      </div>
    );
  }

  function notKnownToggle(field: WorkflowField, empty: boolean, clear: () => void) {
    return (
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          name={`${field.key}_not_known`}
          checked={empty}
          onChange={(event) => {
            if (event.target.checked) clear();
          }}
          className="h-4 w-4 accent-primary"
        />
        {NOT_KNOWN}
      </label>
    );
  }

  function control(field: WorkflowField) {
    const inputId = `${id}-${field.key}`;
    if (field.answer_type === "yes_no") return radios(field, ["Yes", "No"]);
    if (field.answer_type === "choice" || (field.answer_type === "text" && field.choices?.length)) {
      return radios(field, field.choices ?? []);
    }
    if (field.answer_type === "multi_choice") {
      const selected = multi[field.key] ?? [];
      const exclusive = field.exclusive_choices ?? [];
      const toggle = (option: string, checked: boolean) =>
        setMulti((current) => {
          const others = (current[field.key] ?? []).filter((item) => !exclusive.includes(item) && item !== option);
          // An exclusive answer ("None of these") replaces every other one.
          const next = !checked ? others : exclusive.includes(option) ? [option] : [...others, option];
          return { ...current, [field.key]: next };
        });
      return (
        <div className="space-y-2">
          <div className="grid gap-x-4 gap-y-2 sm:grid-cols-2">
            {(field.choices ?? []).map((option) => (
              <label key={option} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  name={field.key}
                  value={option}
                  checked={selected.includes(option)}
                  onChange={(event) => toggle(option, event.target.checked)}
                  className="h-4 w-4 shrink-0 accent-primary"
                />
                {shownChoice(field, option)}
              </label>
            ))}
          </div>
          <div className="flex flex-wrap gap-4 border-t pt-2">
            {exclusive.map((option) => (
              <label key={option} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  name={field.key}
                  value={option}
                  checked={selected.includes(option)}
                  onChange={(event) => toggle(option, event.target.checked)}
                  className="h-4 w-4 accent-primary"
                />
                {shownChoice(field, option)}
              </label>
            ))}
            {notKnownToggle(field, selected.length === 0, () => setMulti((current) => ({ ...current, [field.key]: [] })))}
          </div>
        </div>
      );
    }
    if (field.answer_type === "number") {
      const value = numbers[field.key] ?? { amount: "", unit: initialUnit(field) };
      const units = field.units ?? [];
      const unit = units.find((item) => item.name === value.unit);
      const problem = numberError(field, value);
      return (
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Input
              id={inputId}
              name={field.key}
              type="number"
              step="any"
              inputMode="decimal"
              value={value.amount}
              aria-invalid={!!problem}
              aria-describedby={`${inputId}-range`}
              onChange={(event) => setNumber(field.key, { amount: event.target.value })}
              className="min-w-0 flex-1"
            />
            {units.length > 1 && (
              <select
                aria-label={`${field.label} unit`}
                name={`${field.key}_unit`}
                value={value.unit}
                onChange={(event) => setNumber(field.key, { unit: event.target.value })}
                className="h-10 rounded-md border border-input bg-background px-3 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
              >
                {units.map((item) => (
                  <option key={item.name} value={item.name}>
                    {item.name}
                  </option>
                ))}
              </select>
            )}
            {notKnownToggle(field, !value.amount.trim(), () => setNumber(field.key, { amount: "" }))}
          </div>
          <p id={`${inputId}-range`} className={`text-xs ${problem ? "text-destructive" : "text-muted-foreground"}`}>
            {problem || (rangeText(field, unit) ? `Accepted: ${rangeText(field, unit)}.` : "")}
          </p>
        </div>
      );
    }
    const text = values[field.key] ?? "";
    return (
      <div className="space-y-1">
        <Textarea
          id={inputId}
          name={field.key}
          rows={2}
          maxLength={1000}
          className="resize-y"
          value={text}
          onChange={(event) => setValue(field.key, event.target.value)}
        />
        {notKnownToggle(field, !text.trim(), () => setValue(field.key, ""))}
      </div>
    );
  }

  function label(field: WorkflowField): string {
    // A single unit is part of the label, e.g. "Child's weight (kg)".
    const only = field.units?.length === 1 ? field.units[0] : undefined;
    return field.answer_type === "number" && only ? `${shownLabel(field)} (${only.name})` : shownLabel(field);
  }

  return (
    <form onSubmit={submit} aria-label="Follow-up details" className="mt-4 border-t pt-4">
      <p className="mb-3 text-sm text-muted-foreground">Answer what you know; leave the rest as Not known.</p>
      <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2">
        <legend className="sr-only">Requested details</legend>
        {requested.map((field) => {
          const wide = field.answer_type !== "number" && field.answer_type !== "yes_no";
          const box = `rounded-md border px-3 py-2 ${wide ? "sm:col-span-2" : ""}`;
          const help = shownHelp(field);
          const notes = (
            <>
              {help && <p className="mb-2 text-xs text-muted-foreground">{help}</p>}
              {invalidFields.has(field.key) && (
                <p className="mb-2 text-xs text-destructive">
                  The answer given was not accepted. Check the unit or the allowed range.
                </p>
              )}
            </>
          );
          // A single input is labeled directly; a set of options is a named group.
          if (field.answer_type === "number" || (field.answer_type === "text" && !field.choices?.length)) {
            return (
              <div key={field.key} className={box}>
                <label htmlFor={`${id}-${field.key}`} className="mb-1 block text-sm font-medium">
                  {label(field)}
                </label>
                {notes}
                {control(field)}
              </div>
            );
          }
          return (
            <fieldset key={field.key} className={box}>
              <legend className="px-1 text-sm font-medium">{label(field)}</legend>
              {notes}
              {control(field)}
            </fieldset>
          );
        })}
      </fieldset>
      {error && (
        <p role="alert" className="mt-3 text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="mt-3 flex justify-end">
        <Button type="submit" size="sm" disabled={busy || invalid}>
          {submitting ? "Sending details…" : "Submit details"}
        </Button>
      </div>
    </form>
  );
}
