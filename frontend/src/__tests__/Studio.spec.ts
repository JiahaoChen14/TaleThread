import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import ProviderErrorDetails from '../ProviderErrorDetails.vue'
import RagStudio from '../views/RagStudio.vue'
import Settings from '../views/Settings.vue'
import { ElInput, ElInputNumber, ElSelect } from 'element-plus'
import { request, type Summary } from '../lib'

it('错误详情可展开，下一次请求清除详情', async () => {
  const debug = { provider: 'ollama', status_code: 404, message: 'model missing', request_id: 'r1' }
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValueOnce({
        ok: false,
        json: async () => ({ detail: '连接失败', debug_detail: debug }),
      })
      .mockResolvedValueOnce({ ok: true, json: async () => ({}) }),
  )
  const view = mount(ProviderErrorDetails, { attachTo: document.body })
  try {
    await expect(request('/settings/test/embedding', 'POST', {})).rejects.toThrow('连接失败')
    const box = view.get('details')
    await view.get('summary').trigger('click')
    expect(box.element.open).toBe(true)
    expect(box.text()).toContain('model missing')
    await request('/rag/status')
    expect(view.find('details').exists()).toBe(false)
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})

it('Playground 展示实际排名、距离与失效原因', async () => {
  vi.stubGlobal(
    'fetch',
    vi
      .fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({}) })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          query: '港口',
          embedded: true,
          candidates: 2,
          hits: [
            {
              source_file: 'memory/events/night.md',
              text: '夜渡',
              distance: 0.15,
              document_id: 'a',
            },
          ],
          excluded: [{ id: 'b', source: 'old.md', reason: '时间线已失效' }],
        }),
      }),
  )
  const view = mount(RagStudio, { global: { plugins: [createPinia()] } })
  const click = async (text: string) => {
    await view
      .findAll('button')
      .find((b) => b.text() === text)!
      .trigger('click')
    await flushPromises()
  }
  try {
    await flushPromises()
    await click('Query Playground')
    await view.get('textarea').setValue('港口')
    await click('检索')
    expect(view.text()).toContain('夜渡')
    expect(view.text()).toContain('0.15')
    expect(view.text()).toContain('时间线已失效')
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})

it('用单独的反馈分析配置测试连接', async () => {
  const fetch = vi.fn(async (url: string, _request: RequestInit) => ({
    ok: true,
    json: async () => url.startsWith('/api/settings/test/feedback?')
      ? { model: 'feedback-unit', latency_ms: 9, capabilities: {} }
      : url.startsWith('/api/settings?')
        ? { generation_model: 'writing-unit', summary_model: 'summary-unit', feedback_protocol: 'chat_completions' }
        : [],
  }))
  vi.stubGlobal('fetch', fetch)
  const view = mount(Settings, { global: { plugins: [createPinia()] } })
  try {
    await flushPromises()
    const feedback = view.findAll('section').find(section => section.get('h2').text() === '写作反馈分析')!
    feedback.getComponent(ElSelect).vm.$emit('update:modelValue', 'generate_content')
    const input = (label: string) => feedback.findAll('label')
      .find(field => field.text().includes(label))!.getComponent(ElInput)
    input('模型名称').vm.$emit('update:modelValue', 'feedback-unit')
    input('Base URL').vm.$emit('update:modelValue', 'http://127.0.0.1:9000')
    input('API Key').vm.$emit('update:modelValue', 'test-key')
    await feedback.get('button').trigger('click')
    await flushPromises()
    const call = fetch.mock.calls.find(([url]) => url === '/api/settings/test/feedback?project_id=default')
    expect(call?.[1].method).toBe('POST')
    expect(JSON.parse(String(call?.[1].body))).toEqual({
      feedback_protocol: 'generate_content', feedback_model: 'feedback-unit',
      feedback_base_url: 'http://127.0.0.1:9000', feedback_api_key: 'test-key',
    })
    expect(feedback.text()).toContain('feedback-unit · 成功 · 9 ms')
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})

it('从工作室读取并保存正文模型的 Max Output Tokens', async () => {
  let cfg = { generation_max_output_tokens: 4096, token_budget: 9200 }
  const fetch = vi.fn(async (url: string, opts: RequestInit) => {
    if (url.startsWith('/api/settings?') && opts.method === 'PUT') cfg = JSON.parse(String(opts.body))
    const data = url.startsWith('/api/settings?') ? cfg : url.startsWith('/api/summaries/status') ? {} : []
    return { ok: true, json: async () => data }
  })
  vi.stubGlobal('fetch', fetch)
  const view = mount(Settings, { global: { plugins: [createPinia()] } })
  try {
    await flushPromises()
    await view.findAll('button').find(b => b.text() === '生成参数')!.trigger('click')
    const label = view.findAll('label').find(l => l.text().includes('Max Output Tokens'))!
    const control = label.getComponent(ElInputNumber)
    expect(control.props('modelValue')).toBe(4096)
    control.vm.$emit('update:modelValue', 8192)
    await view.get('form').trigger('submit')
    await flushPromises()
    expect(cfg).toMatchObject({ generation_max_output_tokens: 8192, token_budget: 9200 })
    expect(label.getComponent(ElInputNumber).props('modelValue')).toBe(8192)
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})

it('显示总结超预算预览并可重新总结历史范围', async () => {
  const next = {
    turn_count: 1, start_sequence: 2, end_sequence: 2, source_text_characters: 300,
    estimated_input_tokens: 400, input_budget: 500,
  }
  const old: Summary = {
    id: 'old', start_sequence: 1, covered_through_sequence: 1, status: 'valid',
    draft_file: '', summary_content: '原总结', created_at: '2026-11-28T00:00:00Z',
    input_report: null,
  }
  const replacement: Summary = {
    ...old, id: 'new', summary_content: '重新提取的记忆',
    input_report: {
      ...next, start_sequence: 1, end_sequence: 1, model_name: 'local',
      prompt_tokens: 505, completion_tokens: 35, total_tokens: 540, reasoning_tokens: 8,
    },
  }
  let history = [old]
  const fetch = vi.fn(async (url: string, request: RequestInit) => {
    let data: unknown = history
    if (url.startsWith('/api/settings?')) data = { summary_input_budget: 500 }
    if (url.startsWith('/api/summaries/status?')) {
      data = {
        covered_through_sequence: 1, pending: 2,
        pending_input: { ...next, turn_count: 2, end_sequence: 3, estimated_input_tokens: 800 },
        next_batch: next,
      }
    }
    if (url.startsWith('/api/summaries/old/regenerate?') && request.method === 'POST') {
      history = [replacement, { ...old, status: 'superseded' }]
      data = replacement
    }
    return { ok: true, json: async () => data }
  })
  vi.stubGlobal('fetch', fetch)
  const view = mount(Settings, { global: { plugins: [createPinia()] } })
  const click = (label: string) =>
    view.findAll('button').find((button) => button.text() === label)!.trigger('click')
  try {
    await flushPromises()
    await click('自动总结')
    expect(view.text()).toContain('待总结内容超过预算')
    expect(view.text()).toContain('这条历史总结没有 Token 记录')
    await view.get('summary').trigger('click')
    await click('重新总结')
    await flushPromises()
    expect(fetch).toHaveBeenCalledWith('/api/summaries/old/regenerate?project_id=default',
      expect.objectContaining({ method: 'POST' }))
    expect(view.get('details[open]').text()).toContain('重新提取的记忆')
    expect(view.text()).toContain('输入 505')
    expect(view.text()).toContain('合计 540')
    expect(view.text()).toContain('API 实际输入超过本次预算')
    expect(view.text()).toContain('已替换')
  } finally {
    view.unmount()
    vi.unstubAllGlobals()
  }
})
