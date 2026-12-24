"use client";

import { useCallback, useEffect, useState } from "react";
import { AxiosError } from "axios";
import Link from "next/link";
import { Check, ListChecks, Plus, X } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  documentService,
  type ExtractedWorkflow,
  type WorkflowExtraction,
  type WorkflowInput,
} from "@/services/api/documents";
import { workflowFieldService, type WorkflowFieldListItem } from "@/services/api/workflowFields";

function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof AxiosError) {
    const payload = error.response?.data as { message?: string; detail?: string } | undefined;
    return payload?.message || payload?.detail || error.message || fallback;
  }
  return error instanceof Error ? error.message : fallback;
}

const ORIGIN_LABELS: Record<ExtractedWorkflow["origin"], string> = {
  extracted: "Extracted",
  edited: "Edited",
  manual: "Written by hand",
};

const STATUS_STYLES: Record<ExtractedWorkflow["status"], string> = {
  draft: "bg-muted text-muted-foreground",
  approved: "bg-emerald-100 text-emerald-900 dark:bg-emerald-950 dark:text-emerald-200",
  rejected: "bg-destructive/10 text-destructive",
};

type Draft = { name: string; description: string; steps: string; fields: string[]; pages: string };

const EMPTY_DRAFT: Draft = { name: "", description: "", steps: "", fields: [], pages: "" };

function toDraft(workflow: ExtractedWorkflow): Draft {
  return {
    name: workflow.name,
    description: workflow.description ?? "",
    steps: workflow.steps.join("\n"),
    fields: workflow.required_fields,
    pages: workflow.source_pages.join(", "),
  };
}

function toInput(draft: Draft): WorkflowInput {
  return {
    name: draft.name.trim(),
    description: draft.description.trim(),
    steps: draft.steps.split("\n").map((step) => step.trim()).filter(Boolean),
    required_fields: draft.fields,
    source_pages: [...new Set(draft.pages.split(/[\s,]+/).map(Number).filter((page) => Number.isInteger(page) && page > 0))],
  };
}

function reportText(report: WorkflowExtraction): string {
  const parts = [`${report.drafts_created} draft${report.drafts_created === 1 ? "" : "s"} created`];
  if (report.skipped_pages.length) {
    parts.push(`pages ${report.skipped_pages.join(", ")} kept as reviewed or edited`);
  }
  if (report.truncated) {
    parts.push(`pages ${report.truncated_pages.join(", ")} had more instructions than one draft holds`);
  }
  return `${parts.join("; ")}.`;
}

interface DocumentWorkflowsProps {
  documentId: string;
  isPdf: boolean;
}

export function DocumentWorkflows({ documentId, isPdf }: DocumentWorkflowsProps) {
  const [workflows, setWorkflows] = useState<ExtractedWorkflow[]>([]);
  const [fields, setFields] = useState<WorkflowFieldListItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [extracting, setExtracting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [report, setReport] = useState<string | null>(null);
  // A workflow id, "new" for a hand-written workflow, or null.
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft>(EMPTY_DRAFT);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [items, fieldItems] = await Promise.all([
        documentService.getExtractedWorkflows(documentId),
        workflowFieldService.list(),
      ]);
      setWorkflows(items);
      setFields(fieldItems);
    } catch (loadError) {
      setError(errorMessage(loadError, "Unable to load workflows."));
    } finally {
      setLoading(false);
    }
  }, [documentId]);

  useEffect(() => {
    void load();
  }, [load]);

  const replace = (updated: ExtractedWorkflow) =>
    setWorkflows((current) => current.map((item) => (item.workflow_id === updated.workflow_id ? updated : item)));

  const onExtract = async () => {
    setExtracting(true);
    setError(null);
    try {
      const result = await documentService.extractWorkflows(documentId);
      setWorkflows(result.items);
      setReport(reportText(result));
      toast.success(`${result.drafts_created} workflow drafts extracted`);
    } catch (extractError) {
      setError(errorMessage(extractError, "Workflow extraction failed."));
    } finally {
      setExtracting(false);
    }
  };

  const onSave = async () => {
    if (!editing || !draft.name.trim()) return;
    setSaving(true);
    try {
      if (editing === "new") {
        const created = await documentService.createWorkflow(documentId, toInput(draft));
        setWorkflows((current) => [...current, created]);
      } else {
        replace(await documentService.updateExtractedWorkflow(editing, toInput(draft)));
      }
      setEditing(null);
      toast.success("Workflow saved as a draft for review");
    } catch (saveError) {
      toast.error(errorMessage(saveError, "Unable to save the workflow"));
    } finally {
      setSaving(false);
    }
  };

  const onReview = async (workflowId: string, action: "approve" | "reject") => {
    try {
      replace(await documentService.reviewExtractedWorkflow(workflowId, action));
      toast.success(action === "approve" ? "Workflow approved" : "Workflow rejected");
    } catch (reviewError) {
      toast.error(errorMessage(reviewError, "Unable to review the workflow"));
    }
  };

  const fieldLabel = (key: string) => fields.find((field) => field.key === key)?.label ?? key;

  const editor = (
    <div className="space-y-3">
      <label className="block text-xs font-medium text-muted-foreground">
        Name
        <Input className="mt-1" value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
      </label>
      <label className="block text-xs font-medium text-muted-foreground">
        Description (what the workflow is for; used to choose it for a question)
        <Textarea
          className="mt-1"
          rows={2}
          value={draft.description}
          onChange={(event) => setDraft({ ...draft, description: event.target.value })}
        />
      </label>
      <label className="block text-xs font-medium text-muted-foreground">
        Steps (one per line)
        <Textarea
          className="mt-1 min-h-28"
          value={draft.steps}
          onChange={(event) => setDraft({ ...draft, steps: event.target.value })}
        />
      </label>
      <fieldset className="rounded-md border p-3">
        <legend className="px-1 text-xs font-medium text-muted-foreground">Required details</legend>
        {fields.length === 0 ? (
          <p className="text-xs text-muted-foreground">No workflow fields are available.</p>
        ) : (
          <div className="grid gap-2 sm:grid-cols-2">
            {fields.map((field) => (
              <label key={field.key} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="h-4 w-4 accent-primary"
                  checked={draft.fields.includes(field.key)}
                  onChange={(event) =>
                    setDraft({
                      ...draft,
                      fields: event.target.checked
                        ? [...draft.fields, field.key]
                        : draft.fields.filter((key) => key !== field.key),
                    })
                  }
                />
                {field.label}
              </label>
            ))}
          </div>
        )}
        <p className="mt-2 text-xs text-muted-foreground">
          Missing a detail? Add it under <Link href="/workflow-fields" className="underline">Workflow fields</Link>.
        </p>
      </fieldset>
      <label className="block text-xs font-medium text-muted-foreground">
        Source pages
        <Input
          className="mt-1"
          value={draft.pages}
          placeholder="e.g. 12, 13"
          onChange={(event) => setDraft({ ...draft, pages: event.target.value })}
        />
      </label>
      <p className="text-xs text-muted-foreground">Saving sends the workflow back to draft, so it needs review again.</p>
      <div className="flex gap-2">
        <Button size="sm" onClick={() => void onSave()} disabled={saving || !draft.name.trim()}>
          {saving ? "Saving..." : "Save draft"}
        </Button>
        <Button size="sm" variant="outline" onClick={() => setEditing(null)}>
          Cancel
        </Button>
      </div>
    </div>
  );

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-prose text-sm text-muted-foreground">
          Drafts come from explicit PDF instructions and need review before chat uses them. Extracting again
          replaces only untouched drafts.
        </p>
        <div className="flex gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setDraft(EMPTY_DRAFT);
              setEditing("new");
            }}
          >
            <Plus className="mr-2 h-4 w-4" />
            New
          </Button>
          <Button size="sm" onClick={() => void onExtract()} disabled={extracting || !isPdf}>
            <ListChecks className="mr-2 h-4 w-4" />
            {extracting ? "Extracting..." : "Extract"}
          </Button>
        </div>
      </div>
      {report && <p className="mb-4 rounded-md bg-muted px-3 py-2 text-sm">{report}</p>}
      {error && <p className="mb-4 text-sm text-destructive">{error}</p>}
      {loading && <p className="text-sm text-muted-foreground">Loading workflows...</p>}
      {editing === "new" && <article className="mb-3 rounded-md border p-4 text-sm">{editor}</article>}
      {!loading && !error && workflows.length === 0 && editing !== "new" && (
        <p className="text-sm text-muted-foreground">
          No workflows yet. Select Extract to draft them from this PDF, or New to write one.
        </p>
      )}
      <div className="space-y-3">
        {workflows.map((workflow) => (
          <article key={workflow.workflow_id} className="rounded-md border p-4 text-sm">
            {editing === workflow.workflow_id ? (
              editor
            ) : (
              <>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h3 className="font-semibold text-foreground">{workflow.name}</h3>
                    <p className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      <span className={`rounded px-1.5 py-0.5 font-medium ${STATUS_STYLES[workflow.status]}`}>
                        {workflow.status}
                      </span>
                      <span>{ORIGIN_LABELS[workflow.origin] ?? workflow.origin}</span>
                      <span>Pages {workflow.source_pages.length ? workflow.source_pages.join(", ") : "not set"}</span>
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setDraft(toDraft(workflow));
                        setEditing(workflow.workflow_id);
                      }}
                    >
                      Edit
                    </Button>
                    {workflow.status === "draft" && (
                      <>
                        <Button
                          size="icon"
                          aria-label="Approve workflow"
                          title="Approve workflow"
                          onClick={() => void onReview(workflow.workflow_id, "approve")}
                        >
                          <Check className="h-4 w-4" />
                        </Button>
                        <Button
                          size="icon"
                          variant="destructive"
                          aria-label="Reject workflow"
                          title="Reject workflow"
                          onClick={() => void onReview(workflow.workflow_id, "reject")}
                        >
                          <X className="h-4 w-4" />
                        </Button>
                      </>
                    )}
                  </div>
                </div>
                {workflow.description && <p className="mt-2 text-foreground">{workflow.description}</p>}
                <ol className="mt-3 list-decimal space-y-1 pl-5 text-foreground">
                  {workflow.steps.map((step, index) => (
                    <li key={`${workflow.workflow_id}-${index}`}>{step}</li>
                  ))}
                </ol>
                <p className="mt-3 text-xs text-muted-foreground">
                  Required details:{" "}
                  {workflow.required_fields.length
                    ? workflow.required_fields.map(fieldLabel).join(", ")
                    : "none yet (a workflow without required details never asks anything)"}
                </p>
                {workflow.source_excerpt && (
                  <p className="mt-2 whitespace-pre-wrap border-l-2 pl-3 text-xs text-muted-foreground">
                    {workflow.source_excerpt}
                  </p>
                )}
              </>
            )}
          </article>
        ))}
      </div>
    </div>
  );
}
