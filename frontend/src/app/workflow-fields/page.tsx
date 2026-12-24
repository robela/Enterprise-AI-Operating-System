"use client";

import { useCallback, useEffect, useState } from "react";
import { AxiosError } from "axios";
import { Plus, RotateCcw, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  workflowFieldService,
  type AnswerType,
  type WorkflowField,
  type WorkflowFieldDefinition,
  type WorkflowFieldListItem,
} from "@/services/api/workflowFields";

const ANSWER_TYPES: { value: AnswerType; label: string }[] = [
  { value: "text", label: "Text" },
  { value: "number", label: "Number with unit" },
  { value: "choice", label: "One choice" },
  { value: "multi_choice", label: "Several choices" },
  { value: "yes_no", label: "Yes / No" },
];

const SOURCE_LABELS: Record<WorkflowFieldListItem["source"], string> = {
  built_in: "Built-in",
  edited: "Built-in, edited",
  custom: "Added by your team",
};

function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof AxiosError) {
    const payload = error.response?.data as { message?: string; detail?: unknown } | undefined;
    if (Array.isArray(payload?.detail)) {
      // FastAPI validation errors: show the first reason.
      const first = payload.detail[0] as { msg?: string } | undefined;
      return first?.msg?.replace(/^Value error, /, "") || fallback;
    }
    return payload?.message || (typeof payload?.detail === "string" ? payload.detail : "") || fallback;
  }
  return error instanceof Error ? error.message : fallback;
}

type UnitRow = { name: string; factor: string; aliases: string };
type TranslationRow = { language: string; label: string; question: string; help_text: string; choices: string };

type Form = {
  key: string;
  label: string;
  question: string;
  help_text: string;
  answer_type: AnswerType;
  choices: string;
  exclusive_choices: string;
  units: UnitRow[];
  default_unit: string;
  min_value: string;
  max_value: string;
  accept_other_text: boolean;
  aliases: string;
  translations: TranslationRow[];
};

const EMPTY_FORM: Form = {
  key: "",
  label: "",
  question: "",
  help_text: "",
  answer_type: "text",
  choices: "",
  exclusive_choices: "",
  units: [],
  default_unit: "",
  min_value: "",
  max_value: "",
  accept_other_text: false,
  aliases: "",
  translations: [],
};

const lines = (text: string) => text.split("\n").map((line) => line.trim()).filter(Boolean);
const commaList = (text: string) => text.split(",").map((item) => item.trim()).filter(Boolean);

function toForm(field: WorkflowField): Form {
  return {
    key: field.key,
    label: field.label,
    question: field.question,
    help_text: field.help_text ?? "",
    answer_type: field.answer_type,
    choices: (field.choices ?? []).join("\n"),
    exclusive_choices: (field.exclusive_choices ?? []).join("\n"),
    units: (field.units ?? []).map((unit) => ({
      name: unit.name,
      factor: String(unit.factor),
      aliases: (unit.aliases ?? []).join(", "),
    })),
    default_unit: field.default_unit ?? "",
    min_value: field.min_value != null ? String(field.min_value) : "",
    max_value: field.max_value != null ? String(field.max_value) : "",
    accept_other_text: field.accept_other_text ?? false,
    aliases: (field.aliases ?? []).join(", "),
    translations: Object.entries(field.translations ?? {}).map(([language, t]) => ({
      language,
      label: t.label ?? "",
      question: t.question ?? "",
      help_text: t.help_text ?? "",
      choices: (t.choices ?? []).join("\n"),
    })),
  };
}

function toDefinition(form: Form): WorkflowFieldDefinition {
  const number = form.answer_type === "number";
  const choices = form.answer_type === "yes_no" || number ? [] : lines(form.choices);
  return {
    label: form.label.trim(),
    question: form.question.trim(),
    help_text: form.help_text.trim(),
    answer_type: form.answer_type,
    choices,
    exclusive_choices: form.answer_type === "multi_choice" ? lines(form.exclusive_choices) : [],
    units: number
      ? form.units
          .filter((unit) => unit.name.trim())
          .map((unit) => ({ name: unit.name.trim(), factor: Number(unit.factor) || 1, aliases: commaList(unit.aliases) }))
      : [],
    default_unit: number && form.default_unit ? form.default_unit : null,
    min_value: number && form.min_value.trim() ? Number(form.min_value) : null,
    max_value: number && form.max_value.trim() ? Number(form.max_value) : null,
    accept_other_text: (form.answer_type === "choice" || form.answer_type === "multi_choice") && form.accept_other_text,
    aliases: commaList(form.aliases),
    translations: Object.fromEntries(
      form.translations
        .filter((t) => /^[a-z]{2}$/.test(t.language.trim()))
        .map((t) => [
          t.language.trim(),
          { label: t.label.trim(), question: t.question.trim(), help_text: t.help_text.trim(), choices: lines(t.choices) },
        ]),
    ),
  };
}

function summary(field: WorkflowFieldListItem): string {
  if (field.answer_type === "number") {
    const units = (field.units ?? []).map((unit) => unit.name).join(", ");
    const range =
      field.min_value != null || field.max_value != null
        ? `, ${field.min_value ?? "…"} to ${field.max_value ?? "…"} ${field.units?.find((u) => u.factor === 1)?.name ?? ""}`
        : "";
    return `Number (${units}${range})`;
  }
  if (field.answer_type === "yes_no") return "Yes / No";
  const kind = ANSWER_TYPES.find((type) => type.value === field.answer_type)?.label ?? field.answer_type;
  return field.choices?.length ? `${kind}: ${field.choices.join(" / ")}` : kind;
}

export default function WorkflowFieldsPage() {
  const [fields, setFields] = useState<WorkflowFieldListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // A field key being edited, "new", or null.
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState<Form>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setFields(await workflowFieldService.list());
    } catch (loadError) {
      setError(errorMessage(loadError, "Unable to load workflow fields."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const update = (change: Partial<Form>) => setForm((current) => ({ ...current, ...change }));

  const onSave = async () => {
    setSaving(true);
    try {
      if (editing === "new") {
        await workflowFieldService.create({ key: form.key.trim(), ...toDefinition(form) });
        toast.success("Field added");
      } else if (editing) {
        await workflowFieldService.update(editing, toDefinition(form));
        toast.success("Field saved; chat uses it straight away");
      }
      setEditing(null);
      await load();
    } catch (saveError) {
      toast.error(errorMessage(saveError, "Unable to save the field"));
    } finally {
      setSaving(false);
    }
  };

  const onReset = async (key: string) => {
    try {
      await workflowFieldService.reset(key);
      toast.success("Built-in field restored");
      setEditing(null);
      await load();
    } catch (resetError) {
      toast.error(errorMessage(resetError, "Unable to restore the field"));
    }
  };

  const editor = (
    <div className="space-y-4 rounded-md border p-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-xs font-medium text-muted-foreground">
          Key (permanent; lowercase letters, digits and _)
          <Input
            className="mt-1"
            value={form.key}
            disabled={editing !== "new"}
            placeholder="visit_type"
            onChange={(event) => update({ key: event.target.value })}
          />
        </label>
        <label className="text-xs font-medium text-muted-foreground">
          Form label
          <Input className="mt-1" value={form.label} onChange={(event) => update({ label: event.target.value })} />
        </label>
      </div>
      <label className="block text-xs font-medium text-muted-foreground">
        Question asked in chat
        <Input className="mt-1" value={form.question} onChange={(event) => update({ question: event.target.value })} />
      </label>
      <label className="block text-xs font-medium text-muted-foreground">
        Help text (optional)
        <Input className="mt-1" value={form.help_text} onChange={(event) => update({ help_text: event.target.value })} />
      </label>
      <label className="block text-xs font-medium text-muted-foreground">
        Answer type
        <select
          className="mt-1 h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
          value={form.answer_type}
          onChange={(event) => update({ answer_type: event.target.value as AnswerType })}
        >
          {ANSWER_TYPES.map((type) => (
            <option key={type.value} value={type.value}>
              {type.label}
            </option>
          ))}
        </select>
      </label>

      {(form.answer_type === "choice" || form.answer_type === "multi_choice" || form.answer_type === "text") && (
        <label className="block text-xs font-medium text-muted-foreground">
          {form.answer_type === "text" ? "Suggested answers (optional, one per line)" : "Answers (one per line)"}
          <Textarea className="mt-1" rows={3} value={form.choices} onChange={(event) => update({ choices: event.target.value })} />
        </label>
      )}
      {form.answer_type === "multi_choice" && (
        <label className="block text-xs font-medium text-muted-foreground">
          Answers chosen alone, such as &ldquo;None of these&rdquo; (one per line)
          <Textarea
            className="mt-1"
            rows={2}
            value={form.exclusive_choices}
            onChange={(event) => update({ exclusive_choices: event.target.value })}
          />
        </label>
      )}
      {(form.answer_type === "choice" || form.answer_type === "multi_choice") && (
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="h-4 w-4 accent-primary"
            checked={form.accept_other_text}
            onChange={(event) => update({ accept_other_text: event.target.checked })}
          />
          Also accept typed answers that are not in the list
        </label>
      )}

      {form.answer_type === "number" && (
        <fieldset className="space-y-3 rounded-md border p-3">
          <legend className="px-1 text-xs font-medium text-muted-foreground">Units and range</legend>
          <p className="text-xs text-muted-foreground">
            One unit has factor 1 (the canonical unit). Other units convert to it: months to years is 0.0833.
            The range is in the canonical unit.
          </p>
          {form.units.map((unit, index) => (
            <div key={index} className="grid grid-cols-[1fr_6rem_1fr_auto] items-end gap-2">
              <label className="text-xs text-muted-foreground">
                Unit
                <Input
                  className="mt-1"
                  value={unit.name}
                  onChange={(event) =>
                    update({ units: form.units.map((u, i) => (i === index ? { ...u, name: event.target.value } : u)) })
                  }
                />
              </label>
              <label className="text-xs text-muted-foreground">
                Factor
                <Input
                  className="mt-1"
                  type="number"
                  step="any"
                  value={unit.factor}
                  onChange={(event) =>
                    update({ units: form.units.map((u, i) => (i === index ? { ...u, factor: event.target.value } : u)) })
                  }
                />
              </label>
              <label className="text-xs text-muted-foreground">
                Other spellings (comma separated)
                <Input
                  className="mt-1"
                  value={unit.aliases}
                  onChange={(event) =>
                    update({ units: form.units.map((u, i) => (i === index ? { ...u, aliases: event.target.value } : u)) })
                  }
                />
              </label>
              <Button
                size="icon"
                variant="ghost"
                aria-label="Remove unit"
                onClick={() => update({ units: form.units.filter((_, i) => i !== index) })}
              >
                <Trash2 className="h-4 w-4" />
              </Button>
            </div>
          ))}
          <Button
            size="sm"
            variant="outline"
            onClick={() => update({ units: [...form.units, { name: "", factor: form.units.length ? "" : "1", aliases: "" }] })}
          >
            <Plus className="mr-2 h-4 w-4" />
            Add unit
          </Button>
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="text-xs text-muted-foreground">
              Unit assumed when none is typed
              <select
                className="mt-1 h-10 w-full rounded-md border border-input bg-background px-3 text-sm"
                value={form.default_unit}
                onChange={(event) => update({ default_unit: event.target.value })}
              >
                <option value="">None (a unit is required)</option>
                {form.units.filter((unit) => unit.name.trim()).map((unit) => (
                  <option key={unit.name} value={unit.name}>
                    {unit.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="text-xs text-muted-foreground">
              Minimum
              <Input className="mt-1" type="number" step="any" value={form.min_value} onChange={(event) => update({ min_value: event.target.value })} />
            </label>
            <label className="text-xs text-muted-foreground">
              Maximum
              <Input className="mt-1" type="number" step="any" value={form.max_value} onChange={(event) => update({ max_value: event.target.value })} />
            </label>
          </div>
        </fieldset>
      )}

      <label className="block text-xs font-medium text-muted-foreground">
        Other labels recognized in typed replies (comma separated, letters and spaces)
        <Input className="mt-1" value={form.aliases} onChange={(event) => update({ aliases: event.target.value })} />
      </label>

      <fieldset className="space-y-3 rounded-md border p-3">
        <legend className="px-1 text-xs font-medium text-muted-foreground">Translations (display only)</legend>
        <p className="text-xs text-muted-foreground">
          The form shows these texts to users of that language. Replies are still read in English. Translated
          answers go in the same order as the English ones.
        </p>
        {form.translations.map((t, index) => {
          const set = (change: Partial<TranslationRow>) =>
            update({ translations: form.translations.map((row, i) => (i === index ? { ...row, ...change } : row)) });
          return (
            <div key={index} className="space-y-2 rounded-md border p-3">
              <div className="flex items-end gap-2">
                <label className="w-28 text-xs text-muted-foreground">
                  Language code
                  <Input className="mt-1" value={t.language} placeholder="am" maxLength={2} onChange={(event) => set({ language: event.target.value.toLowerCase() })} />
                </label>
                <label className="flex-1 text-xs text-muted-foreground">
                  Label
                  <Input className="mt-1" value={t.label} onChange={(event) => set({ label: event.target.value })} />
                </label>
                <Button
                  size="icon"
                  variant="ghost"
                  aria-label="Remove translation"
                  onClick={() => update({ translations: form.translations.filter((_, i) => i !== index) })}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              </div>
              <label className="block text-xs text-muted-foreground">
                Question
                <Input className="mt-1" value={t.question} onChange={(event) => set({ question: event.target.value })} />
              </label>
              <label className="block text-xs text-muted-foreground">
                Help text
                <Input className="mt-1" value={t.help_text} onChange={(event) => set({ help_text: event.target.value })} />
              </label>
              {lines(form.choices).length > 0 && (
                <label className="block text-xs text-muted-foreground">
                  Answers (one per line, same order as English)
                  <Textarea className="mt-1" rows={3} value={t.choices} onChange={(event) => set({ choices: event.target.value })} />
                </label>
              )}
            </div>
          );
        })}
        <Button
          size="sm"
          variant="outline"
          onClick={() =>
            update({ translations: [...form.translations, { language: "", label: "", question: "", help_text: "", choices: "" }] })
          }
        >
          <Plus className="mr-2 h-4 w-4" />
          Add translation
        </Button>
      </fieldset>

      <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={() => void onSave()} disabled={saving || !form.label.trim() || !form.question.trim() || (editing === "new" && !form.key.trim())}>
          {saving ? "Saving..." : "Save"}
        </Button>
        <Button size="sm" variant="outline" onClick={() => setEditing(null)}>
          Cancel
        </Button>
      </div>
    </div>
  );

  return (
    <div className="mx-auto max-w-4xl">
      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Workflow fields</h1>
          <p className="mt-1 max-w-prose text-sm text-muted-foreground">
            The details a workflow can ask for, and what counts as an answer. Every field can also be answered
            &ldquo;Not known&rdquo;. Changes apply to chat straight away; keys never change.
          </p>
        </div>
        <Button
          size="sm"
          onClick={() => {
            setForm(EMPTY_FORM);
            setEditing("new");
          }}
        >
          <Plus className="mr-2 h-4 w-4" />
          New field
        </Button>
      </div>

      {error && <p className="mb-4 text-sm text-destructive">{error}</p>}
      {loading && <p className="text-sm text-muted-foreground">Loading workflow fields...</p>}
      {editing === "new" && <div className="mb-4">{editor}</div>}

      <div className="space-y-3">
        {fields.map((field) =>
          editing === field.key ? (
            <div key={field.key}>{editor}</div>
          ) : (
            <article key={field.key} className="rounded-md border p-4 text-sm">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <h2 className="font-semibold text-foreground">{field.label}</h2>
                  <p className="mt-1 text-xs text-muted-foreground">
                    <code>{field.key}</code> · {SOURCE_LABELS[field.source]} · used by {field.workflow_count} workflow
                    {field.workflow_count === 1 ? "" : "s"}
                  </p>
                </div>
                <div className="flex gap-2">
                  {field.source === "edited" && (
                    <Button size="sm" variant="ghost" onClick={() => void onReset(field.key)}>
                      <RotateCcw className="mr-2 h-4 w-4" />
                      Restore built-in
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => {
                      setForm(toForm(field));
                      setEditing(field.key);
                    }}
                  >
                    Edit
                  </Button>
                </div>
              </div>
              <p className="mt-2 text-foreground">{field.question}</p>
              <p className="mt-1 text-xs text-muted-foreground">{summary(field)}</p>
            </article>
          ),
        )}
      </div>
    </div>
  );
}
