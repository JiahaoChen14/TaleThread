import { flushPromises, mount, RouterLinkStub } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import Feedback from '../views/Feedback.vue'
import type { Analysis, ConstraintVersion, Preview, TurnDiff } from '../feedback'

const turns: TurnDiff[] = ['first', 'second'].map((id, index) => ({
  turn_id: id,
  sequence: index + 1,
  turn_status: 'active',
  status: 'changed',
  outline: '粗纲',
  source: { id: 'ai-' + id, version: 1, kind: 'generate' },
  target: { id: 'edit-' + id, version: 2, kind: 'edit' },
  blocks: [
    {
      diff_id: id + ':1',
      change_type: 'replace',
      before: '她走了',
      after: '她望向窗外后才离开',
      context_before: '门开了',
      context_after: '',
      inline: [],
    },
  ],
}))

const response = (data: unknown) => ({ ok: true, json: async () => data })

function preview(ids: string[]): Preview {
  return {
    turns: turns.filter((turn) => ids.includes(turn.turn_id)),
    analysis_input: [],
    selected_turns: ids.length,
    changed_turns: ids.length,
    insert: 0,
    delete: 0,
    replace: ids.length,
    diff_characters: 10,
    estimated_input_tokens: 500,
    base_version_id: null,
    author_note: '',
    reserved_output_tokens: 512,
    token_budget: 2000,
    model_name: 'mock',
    blocked_reason: ids.length > 1 ? '超过预算，请减少所选轮次' : '',
    fingerprint: ids.join('-'),
  }
}

it('only submits the latest reviewed selection after clicking Start Analysis', async () => {
  let finishFirstPreview: (() => void) | undefined
  let finishAnalysis: (() => void) | undefined
  const confirm = vi.fn()
  const analysis: Analysis = {
    id: 'saved',
    selection: [
      {
        turn_id: 'second',
        sequence: 2,
        source_generation_id: 'ai-second',
        target_generation_id: 'edit-second',
      },
    ],
    source: 'learning',
    status: 'pending',
    base_version_id: null,
    constraint_version_id: null,
    reviewed_at: null,
    stale: false,
    document_diff: '+保持视角',
    usage: null,
    model_name: 'mock',
    error: '',
    created_at: '2026-11-30T00:00:00Z',
    raw_response: '保持视角',
    proposed_markdown: '保持视角',
    archived_report: null,
    author_note: '',
    diff_data: preview(['second']),
    summary_file: null,
    summary_text: null,
  }
  const active = {
    id: 'constraint-1',
    version: 1,
    markdown: '保持视角',
    source: 'learning',
    active: true,
    restored_from_id: null,
    created_at: analysis.created_at,
  }
  let approved = false
  const fetcher = vi.fn((url: string, options: RequestInit) => {
    if (url.includes('/feedback/analyses/saved/review')) {
      expect(JSON.parse(String(options.body))).toEqual({ decision: 'confirm' })
      approved = true
      return Promise.resolve(
        response({ ...analysis, status: 'confirmed', constraint_version_id: active.id }),
      )
    }
    if (url.includes('/feedback/constraints/versions'))
      return Promise.resolve(response(approved ? [active] : []))
    if (url.includes('/feedback/constraints'))
      return Promise.resolve(
        response({ current: approved ? active : null, legacy_available: false }),
      )
    if (url.includes('/feedback/turns')) return Promise.resolve(response(turns))
    if (url.includes('/feedback/settings')) return Promise.resolve(response({ enabled: true }))
    if (url.includes('/feedback/preview')) {
      const ids: string[] = JSON.parse(String(options.body)).turn_ids
      if (ids.join() === 'first') {
        return new Promise((resolve) => {
          finishFirstPreview = () => resolve(response(preview(ids)))
        })
      }
      return Promise.resolve(response(preview(ids)))
    }
    if (url.includes('/feedback/analyses') && options.method === 'POST') {
      confirm(JSON.parse(String(options.body)))
      return new Promise((resolve) => {
        finishAnalysis = () => resolve(response(analysis))
      })
    }
    return Promise.resolve(response([]))
  })
  vi.stubGlobal('fetch', fetcher)
  const wrapper = mount(Feedback, {
    global: { plugins: [createPinia()], stubs: { RouterLink: RouterLinkStub } },
  })
  expect(wrapper.getComponent(RouterLinkStub).props('to')).toEqual({
    path: '/memory',
    query: { group: 'prompts', file: 'prompts/feedback_update.md' },
  })
  const start = () => wrapper.findAll('button').find((button) => button.text() === '开始分析')!
  const checkboxes = () => wrapper.findAll<HTMLInputElement>('.turn-choice input')
  try {
    await flushPromises()
    expect(checkboxes().every((checkbox) => !checkbox.element.checked)).toBe(true)
    expect(start().attributes('disabled')).toBeDefined()
    await checkboxes()[0]!.setValue(true)
    await checkboxes()[1]!.setValue(true)
    await flushPromises()
    expect(wrapper.text()).toContain('超过预算')
    expect(start().attributes('disabled')).toBeDefined()
    await checkboxes()[0]!.setValue(false)
    await flushPromises()
    finishFirstPreview!()
    await flushPromises()
    expect(wrapper.findAll('.turn-diff h3').map((item) => item.text())).toEqual([
      '第 002 轮 · 有效',
    ])
    expect(wrapper.text()).toContain('她望向窗外后才离开')
    expect(confirm).not.toHaveBeenCalled()
    await start().trigger('click')
    expect(start().attributes('disabled')).toBeDefined()
    await start().trigger('click')
    expect(confirm).toHaveBeenCalledExactlyOnceWith({
      turn_ids: ['second'],
      fingerprint: 'second',
      author_note: '',
    })
    finishAnalysis!()
    await flushPromises()
    expect(wrapper.get('.document-diff').text()).toContain('+保持视角')
    expect(wrapper.get<HTMLTextAreaElement>('#constraint-markdown').element.value).toBe('')
    const archive = wrapper
      .findAll('details')
      .find((details) => details.text().includes('本次分析的原始差异与版本'))!
    archive.element.open = true
    await archive.trigger('toggle')
    await flushPromises()
    expect(wrapper.get('[id="archived-second:1"]').text()).toContain('她走了')
    await wrapper
      .findAll('button')
      .find((button) => button.text() === '确认整份更新')!
      .trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('已确认')
    expect(wrapper.get<HTMLTextAreaElement>('#constraint-markdown').element.value).toBe('保持视角')
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})

it('saves edits as new versions and preserves a local draft when the active version changes', async () => {
  const initial: ConstraintVersion = {
    id: 'v1',
    version: 1,
    active: true,
    source: 'manual',
    restored_from_id: null,
    markdown: '初版约束',
    created_at: '2026-11-30T00:00:00Z',
  }
  let current = initial
  const save = vi.fn()
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, options: RequestInit) => {
      if (url.includes('/feedback/constraints/versions'))
        return Promise.resolve(response([current]))
      if (url.includes('/feedback/constraints')) {
        if (options.method === 'PUT') {
          const body = JSON.parse(String(options.body))
          save(body)
          current = { ...initial, id: 'v2', version: 2, markdown: body.markdown }
          return Promise.resolve(response(current))
        }
        return Promise.resolve(response({ current, legacy_available: false }))
      }
      if (url.includes('/feedback/settings')) return Promise.resolve(response({ enabled: true }))
      return Promise.resolve(response([]))
    }),
  )
  const wrapper = mount(Feedback, {
    global: { plugins: [createPinia()], stubs: { RouterLink: RouterLinkStub } },
  })
  const button = (label: string) => wrapper.findAll('button').find((item) => item.text() === label)!
  const editor = () => wrapper.get<HTMLTextAreaElement>('#constraint-markdown')
  try {
    await flushPromises()
    expect(editor().element.value).toBe('初版约束')
    await editor().setValue('手动增加一条约束')
    await button('保存为生效版本').trigger('click')
    await flushPromises()
    expect(save).toHaveBeenCalledExactlyOnceWith({
      base_version_id: 'v1',
      markdown: '手动增加一条约束',
    })
    expect(wrapper.text()).toContain('生效版本 V2')
    await editor().setValue('本地草稿')
    current = { ...current, id: 'v3', version: 3, markdown: '其他窗口保存的文档' }
    await button('刷新').trigger('click')
    await flushPromises()
    expect(editor().element.value).toBe('本地草稿')
    expect(button('保存为生效版本').attributes('disabled')).toBeDefined()
    await button('放弃编辑并加载现行版本').trigger('click')
    expect(editor().element.value).toBe(current.markdown)
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})
