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
export interface Version {
  id: string
  version: number
  outline: string
  output_text: string
  revision_prompt: string
  kind: string
  context_snapshot: string
  created_at: string
  model_name: string
}
export interface Detail extends Turn {
  versions: Version[]
  warning: string
}
export interface Summary {
  id: string
  start_sequence: number
  covered_through_sequence: number
  status: string
  draft_file: string
  summary_content: string
  created_at: string
}
export interface Progress {
  pending: number
  interval: number
  covered_through_sequence: number
  auto_summary: boolean
}
export interface Settings {
  generation_model: string
  generation_base_url: string
  summary_model: string
  summary_base_url: string
  embedding_model: string
  embedding_device: string
  token_budget: number
  summary_interval: number
  auto_summary: boolean
  data_dir: string
  generation_configured: boolean
  summary_configured: boolean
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

export async function request<T>(
  url: string,
  method = 'GET',
  body?: unknown,
  pid = 'default',
): Promise<T> {
  const res = await fetch('/api' + url + '?project_id=' + encodeURIComponent(pid), {
    method,
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    const issue = await res.json().catch(() => ({}))
    throw new Error(
      typeof issue.detail === 'string' ? issue.detail : '服务请求失败（' + res.status + '）',
    )
  }
  return res.json()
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
