export interface FeedbackVersion {
  id: string
  version: number
  kind: string
}

export interface FeedbackTurn {
  turn_id: string
  sequence: number
  turn_status: string
  status: 'changed' | 'ai_selected' | 'unchanged' | 'missing_baseline'
  outline: string
  source: FeedbackVersion | null
  target: FeedbackVersion | null
  analyzed?: boolean
}

export interface InlineEdit {
  start: number
  end: number
  after_start: number
  after_end: number
}

export type DiffBlock =
  | { change_type: 'equal'; after: string }
  | {
      change_type: 'insert' | 'delete' | 'replace'
      diff_id: string
      before: string
      after: string
      context_before: string
      context_after: string
      inline: InlineEdit[]
    }

export interface TurnDiff extends FeedbackTurn {
  blocks: DiffBlock[]
}

export interface Preview {
  turns: TurnDiff[]
  analysis_input: unknown[]
  selected_turns: number
  changed_turns: number
  insert: number
  delete: number
  replace: number
  diff_characters: number
  estimated_input_tokens: number
  base_version_id: string | null
  author_note: string
  token_budget: number
  reserved_output_tokens: number
  model_name: string
  blocked_reason: string
  fingerprint: string
}

export interface ConstraintVersionInfo {
  id: string
  version: number
  source: 'manual' | 'learning' | 'legacy_import' | 'restore'
  restored_from_id: string | null
  active: boolean
  created_at: string
}

export interface ConstraintVersion extends ConstraintVersionInfo {
  markdown: string
}

export interface ConstraintState {
  current: ConstraintVersion | null
  legacy_available: boolean
}

export interface AnalysisInfo {
  id: string
  selection: {
    turn_id: string
    sequence: number
    source_generation_id: string | null
    target_generation_id: string | null
  }[]
  model_name: string
  usage: Record<string, number | null> | null
  error: string
  created_at: string
  source: 'legacy' | 'legacy_import' | 'learning'
  status: 'pending' | 'confirmed' | 'rejected' | 'no_change' | 'failed' | 'legacy'
  base_version_id: string | null
  constraint_version_id: string | null
  reviewed_at: string | null
}

export interface Analysis extends AnalysisInfo {
  summary_file: string | null
  summary_text: string | null
  diff_data: { turns?: TurnDiff[] }
  raw_response: string | null
  document_diff: string
  stale: boolean
  proposed_markdown: string | null
  archived_report: { analysis_summary?: string } | null
  author_note: string
}

export const diffStatus = {
  changed: '有人工修改',
  ai_selected: '当前选用 AI 正文',
  unchanged: '正文无有效差异',
  missing_baseline: '找不到 AI 基准',
}
