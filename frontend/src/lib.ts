import { ref } from 'vue'
import { defineStore } from 'pinia'
import { ElMessage } from 'element-plus'

export interface Project {
  id: string
  name: string
}
export interface Turn {
  id: string
  sequence: number
  outline: string
  selected_generation_id: string | null
  status: string
  created_at: string
}
interface ContextItem {
  character_id?: string
  experience_id?: string
  experience_version?: number
  constraint_version_id?: string
  constraint_version?: number
  source: string
  category?: string
  reason: string
  estimated_tokens?: number
  distance?: number
  line_index?: number
  memory_type?: string
}
export interface ContextReport {
  token_budget: number
  input_token_count: number
  local_input_estimate?: number
  token_count_method: 'API' | 'estimate'
  categories: Record<string, number>
  selected: ContextItem[]
  excluded: ContextItem[]
  snapshot_sources?: ContextItem[]
  preflight_token_count?: number
  preflight_count_method?: string
  prompt_token_count?: number | null
  candidates_token_count?: number | null
  total_token_count?: number | null
  generation_max_output_tokens: number
  finish_reason?: string | null
  hit_output_limit?: boolean | null
}
export interface Version {
  id: string
  version: number
  outline: string
  output_text: string
  revision_prompt: string
  kind: string
  context_snapshot: string
  context_report?: ContextReport | null
  created_at: string
  model_name: string
}
export interface Detail extends Turn {
  versions: Version[]
  warning: string
}
interface SummaryInput {
  turn_count: number
  start_sequence: number
  end_sequence: number
  source_text_characters: number
  estimated_input_tokens: number
  input_budget: number
}
interface SummaryUsage extends SummaryInput {
  model_name: string
  prompt_tokens: number | null
  completion_tokens: number | null
  total_tokens: number | null
  reasoning_tokens: number | null
}
export interface Summary {
  id: string
  start_sequence: number
  covered_through_sequence: number
  status: string
  draft_file: string
  summary_content: string
  input_report: SummaryUsage | null
  created_at: string
}
export interface Progress {
  pending: number
  interval: number
  covered_through_sequence: number
  auto_summary: boolean
  pending_input: SummaryInput | null
  next_batch: SummaryInput | null
  auto_running: boolean
  auto_warning: string
  auto_debug_detail?: Record<string, unknown> | null
}
export type TextProtocol = 'chat_completions' | 'generate_content'
export type ChatTokenLimit = 'max_tokens' | 'max_completion_tokens'

export interface Settings {
  debug_detail?: Record<string, unknown>
  generation_model: string
  generation_base_url: string | null
  generation_protocol: TextProtocol
  generation_chat_token_limit: ChatTokenLimit
  summary_model: string
  summary_base_url: string | null
  summary_protocol: TextProtocol
  embedding_model: string
  embedding_provider: string
  ollama_base_url: string
  recent_turns: number
  restrict_manual_settings_by_turn: boolean
  generation_temperature: number | null
  generation_top_p: number | null
  generation_max_output_tokens: number
  generation_top_k: number | null
  summary_temperature: number | null
  summary_top_p: number | null
  embedding_device: string
  token_budget: number
  summary_interval: number
  summary_input_budget: number
  feedback_model: string
  feedback_base_url: string | null
  feedback_protocol: TextProtocol
  feedback_chat_token_limit: ChatTokenLimit
  feedback_token_budget: number
  feedback_max_output_tokens: number
  auto_summary: boolean
  data_dir: string
  generation_configured: boolean
  summary_configured: boolean
  feedback_configured: boolean
  warning: string
}
export const fmtDate = (v: string) =>
  new Date(v).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
export const num = (n: number) => String(n).padStart(3, '0')
export const count = (s: string) => Array.from(s.replace(/\s/g, '')).length
export const stateName: Record<string, string> = {
  active: '有效',
  archived: '已归档',
  pending: '待生成',
}
export const kindName: Record<string, string> = {
  generate: '大纲生成',
  rewrite: '重写',
  edit: '手动编辑',
}

export const debugDetail = ref<Record<string, unknown> | null>(null)
const filenameOrder = new Intl.Collator(undefined, { numeric: true })

export function compareFilePaths(left: string, right: string) {
  const leftParts = left.split('/')
  const rightParts = right.split('/')
  for (const [index, part] of leftParts.entries()) {
    const other = rightParts[index]
    if (other === undefined) return 1
    if (part !== other) return filenameOrder.compare(part, other) || (part < other ? -1 : 1)
  }
  return leftParts.length - rightParts.length
}

export const groups: Record<string, string> = {
  'memory/world': '世界观',
  worldbook: '世界书',
  'memory/characters': '人物设定',
  'memory/organizations': '组织设定',
  'memory/locations': '地点设定',
  'memory/items': '物品设定',
  'memory/summaries': '正式总结',
  'memory/drafts': '总结草稿',
  'memory/reflections': '反思总结',
  prompts: 'Prompt 管理',
}

export async function request<T>(
  url: string,
  method = 'GET',
  body?: unknown,
  pid = 'default',
): Promise<T> {
  debugDetail.value = null
  const res = await fetch(
    '/api' + url + (url.includes('?') ? '&' : '?') + 'project_id=' + encodeURIComponent(pid),
    {
      method,
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    },
  )
  if (!res.ok) {
    const issue = await res.json().catch(() => ({}))
    debugDetail.value = issue.debug_detail || null
    throw new Error(
      typeof issue.detail === 'string' ? issue.detail : '服务请求失败（' + res.status + '）',
    )
  }
  const result = await res.json()
  if (result?.debug_detail) debugDetail.value = result.debug_detail
  return result
}

export const useStudio = defineStore('studio', () => {
  const pid = ref(localStorage.getItem('talethread.project') || 'default')
  const projects = ref<Project[]>([])
  const online = ref(false)
  const busy = ref('')
  const dirty = ref(false)
  const permitDiscard = () => !dirty.value || window.confirm('放弃尚未保存的编辑？')
  async function refresh() {
    projects.value = await request<Project[]>('/projects')
    if (!projects.value.some((p) => p.id === pid.value)) select('default')
    online.value = true
  }
  function select(id: string) {
    pid.value = id
    localStorage.setItem('talethread.project', id)
    dirty.value = false
  }
  function api<T>(url: string, method = 'GET', body?: unknown) {
    return request<T>(url, method, body, pid.value)
  }
  async function run(label: string, job: () => Promise<void>) {
    if (busy.value) return
    busy.value = label
    try {
      await job()
    } catch (e) {
      ElMessage.error(e instanceof Error ? e.message : '请求失败')
    } finally {
      busy.value = ''
    }
  }
  return { pid, projects, online, busy, dirty, api, select, refresh, run, permitDiscard }
})
