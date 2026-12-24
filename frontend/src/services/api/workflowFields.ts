import { apiClient } from "./client";

export type AnswerType = "number" | "choice" | "multi_choice" | "yes_no" | "text";

export type WorkflowFieldUnit = {
  name: string;
  // Converts a value in this unit to the canonical unit (the one with factor 1).
  factor: number;
  aliases?: string[];
};

export type WorkflowFieldTranslation = {
  label?: string;
  question?: string;
  help_text?: string;
  // Same order as the English answers; empty keeps the English ones.
  choices?: string[];
  exclusive_choices?: string[];
};

export type WorkflowFieldDefinition = {
  label: string;
  question: string;
  help_text?: string;
  answer_type: AnswerType;
  choices?: string[];
  exclusive_choices?: string[];
  units?: WorkflowFieldUnit[];
  default_unit?: string | null;
  min_value?: number | null;
  max_value?: number | null;
  accept_other_text?: boolean;
  aliases?: string[];
  translations?: Record<string, WorkflowFieldTranslation>;
};

export type WorkflowField = WorkflowFieldDefinition & { key: string };

export type WorkflowFieldListItem = WorkflowField & {
  // built_in: unchanged built-in field; edited: the tenant's version of one; custom: the tenant's own.
  source: "built_in" | "edited" | "custom";
  workflow_count: number;
  updated_at: string | null;
};

export const workflowFieldService = {
  async list(): Promise<WorkflowFieldListItem[]> {
    const { data } = await apiClient.get<{ items?: WorkflowFieldListItem[] }>("/api/v1/workflow-fields");
    return Array.isArray(data.items) ? data.items : [];
  },

  async create(field: WorkflowField): Promise<WorkflowField> {
    const { data } = await apiClient.post<WorkflowField>("/api/v1/workflow-fields", field);
    return data;
  },

  async update(key: string, definition: WorkflowFieldDefinition): Promise<WorkflowField> {
    const { data } = await apiClient.put<WorkflowField>(`/api/v1/workflow-fields/${encodeURIComponent(key)}`, definition);
    return data;
  },

  // Restores a built-in field to its built-in definition.
  async reset(key: string): Promise<void> {
    await apiClient.delete(`/api/v1/workflow-fields/${encodeURIComponent(key)}`);
  },
};
