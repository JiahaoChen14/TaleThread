import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { expect, it, vi } from 'vitest'
import { ElSelect } from 'element-plus'
import Writing from '../views/Writing.vue'

it('按名称勾选提示词文件，仅提交本轮选中的文件路径', async () => {
  const turn = { id: 'one', sequence: 1, outline: '夏柔进门', status: 'pending', selected_generation_id: null }
  const defaults = [
    { path: 'prompts/generate.md', selected: true },
    { path: 'prompts/system.md', selected: true },
    { path: 'prompts/style.md', selected: true },
    { path: 'prompts/悬疑.md', selected: false },
  ]
  const fetch = vi.fn(async (url: string, options: RequestInit) => {
    let data: unknown = []
    if (url.includes('/generation-prompts')) data = defaults
    else if (options.method === 'POST') data = { ...turn, versions: [], warning: '' }
    return { ok: true, json: async () => data }
  })
  vi.stubGlobal('fetch', fetch)
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: Writing }] })
  await router.push('/')
  const wrapper = mount(Writing, { global: { plugins: [createPinia(), router], stubs: { ElDialog: { props: ['modelValue'], template: '<section v-if="modelValue"><slot/><slot name="footer"/></section>' } } } })
  const click = async (label: string) => {
    await wrapper.findAll('button').find(button => button.text() === label)!.trigger('click')
    await flushPromises()
  }
  const checkbox = (file: string) => wrapper.get<HTMLInputElement>(`input[value="prompts/${file}"]`)
  try {
    await flushPromises()
    await click('选择提示词文件')
    expect(wrapper.findAll('.prompt-list label').map(label => label.text())).toEqual([
      'generate.md', 'system.md', 'style.md', '悬疑.md',
    ])
    expect(checkbox('system.md').element.checked).toBe(true)
    expect(checkbox('悬疑.md').element.checked).toBe(false)
    await checkbox('system.md').setValue(false)
    await checkbox('悬疑.md').setValue(true)
    await click('应用到本轮')

    await click('选择提示词文件（3）')
    expect(checkbox('悬疑.md').element.checked).toBe(true)
    await checkbox('style.md').setValue(false)
    await click('取消')

    await wrapper.get('textarea[aria-label="剧情粗纲"]').setValue(turn.outline)
    await click('生成正文')
    const request = fetch.mock.calls.find(([url]) => url.includes('/one/generate'))!
    expect(JSON.parse(String(request[1].body)).prompt_files).toEqual([
      'prompts/generate.md', 'prompts/style.md', 'prompts/悬疑.md',
    ])
    await click('新一轮')
    await click('选择提示词文件')
    expect(checkbox('system.md').element.checked).toBe(true)
    expect(checkbox('悬疑.md').element.checked).toBe(false)
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})

it('首次生成失败后重试同一轮，从当前定稿发起重写', async () => {
  const turn = { id: 'one', sequence: 1, outline: '夏柔进门', status: 'pending', selected_generation_id: null }
  const v1 = { id: 'v1', version: 1, kind: 'generate', output_text: '门开了。', context_snapshot: '{}', created_at: '2026-01-01T00:00:00Z' }
  const active = { ...turn, status: 'active', selected_generation_id: 'v1', versions: [v1], warning: '' }
  const response = (data: unknown, status = 200) => ({ ok: status < 300, status, json: async () => data })
  const fetch = vi.fn()
    .mockResolvedValueOnce(response([]))
    .mockResolvedValueOnce(response(turn, 201))
    .mockResolvedValueOnce(response({ detail: '测试服务暂时不可用' }, 502))
    .mockResolvedValueOnce(response(active))
    .mockResolvedValueOnce(response({ sequence: 1, files: [
      { path: 'worldbook/门.md', reason: '' },
      { path: 'worldbook/未来.md', reason: '从第 2 轮起可用' },
    ] }))
    .mockResolvedValueOnce(response({ ...active, selected_generation_id: 'v2', versions: [v1, { ...v1, id: 'v2', version: 2, output_text: '她推开门。' }] }))
  vi.stubGlobal('fetch', fetch)
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: Writing }] })
  await router.push('/')
  const wrapper = mount(Writing, { global: { plugins: [createPinia(), router], stubs: { ElDialog: { props: ['modelValue'], template: '<section v-if="modelValue"><slot/><slot name="footer"/></section>' } } } })
  const click = async (name: string) => {
    const btn = wrapper.findAll('button').find(b => b.text() === name)
    expect(btn).toBeDefined()
    await btn!.trigger('click')
    await flushPromises()
  }
  try {
    await flushPromises()
    await wrapper.get('textarea[aria-label="剧情粗纲"]').setValue(turn.outline)
    await click('生成正文')
    expect(wrapper.get('[role="alert"]').text()).toContain('测试服务暂时不可用')
    expect(JSON.parse(fetch.mock.calls[2]![1].body)).not.toHaveProperty('setting_files')
    await click('生成正文')
    expect((wrapper.get('textarea[aria-label="小说正文"]').element as HTMLTextAreaElement).value).toBe('门开了。')
    await click('选择设定文件')
    await wrapper.get('.el-tree-node__content').trigger('click')
    expect(wrapper.get<HTMLInputElement>('input[value="worldbook/未来.md"]').element.disabled).toBe(true)
    expect(wrapper.text()).toContain('从第 2 轮起可用')
    await wrapper.get('input[value="worldbook/门.md"]').setValue(true)
    const dynamicGroup = wrapper.findAll('.el-tree-node__content').find(node => node.text() === '动态状态')!
    await dynamicGroup.trigger('click')
    const inventory = wrapper.get<HTMLInputElement>('input[value="virtual:inventory"]')
    expect(inventory.element.checked).toBe(false)
    await inventory.setValue(true)
    await click('确认选择')
    const draft = '她慢慢推开门。'
    await wrapper.get('textarea[aria-label="小说正文"]').setValue(draft)
    expect((wrapper.get('textarea[aria-label="小说正文"]').element as HTMLTextAreaElement).value).toBe(draft)
    await wrapper.get('textarea[aria-label="重写要求"]').setValue('写出动作')
    await click('重写正文')
    const lastCall = fetch.mock.calls[fetch.mock.calls.length - 1]!
    expect(lastCall[0]).toContain('/turns/one/rewrite')
    expect(JSON.parse(lastCall[1].body)).toEqual({ revision_prompt:'写出动作', expected_generation_id:'v1', draft_text: draft })
    const sources = async () => {
      await wrapper.findAll('button').find(b => b.text().startsWith('引用记忆'))!.trigger('click')
    }
    await sources()
    expect(wrapper.text()).toContain('此版本没有上下文使用报告')
    const report = { token_count_method: 'estimate', input_token_count: 988, token_budget: 12000,
      categories: { 世界观: 68 }, selected: [{ source: 'world.md', reason: '全量世界观' }],
      excluded: [{ source: '第 1 轮', reason: '输入 Token 预算不足' }],
      candidates_token_count: 70, generation_max_output_tokens: 4096, finish_reason: 'STOP', hit_output_limit: false }
    const v2 = { ...v1, id: 'v2', version: 2, context_report: { ...report, input_token_count: 750, token_count_method: 'API',
      local_input_estimate: 830, preflight_token_count: 745, preflight_count_method: 'API', prompt_token_count: 750 } }
    const v3 = { ...v1, id: 'v3', version: 3, context_report: report }
    const versions = [v1, v2, v3]
    fetch.mockResolvedValueOnce(response({ ...active, outline: '最新粗纲', selected_generation_id: 'v3', versions }))
    await wrapper.get('textarea[aria-label="剧情粗纲"]').setValue('最新粗纲')
    await click('按粗纲重新生成')
    const regenerate = fetch.mock.calls[fetch.mock.calls.length - 1]!
    expect(regenerate[0]).toContain('/turns/one/generate')
    expect(JSON.parse(regenerate[1].body)).toEqual({ outline: '最新粗纲', setting_files: ['worldbook/门.md', 'virtual:inventory'], expected_generation_id: 'v2' })
    await sources()
    for (const text of ['历史输入记录：988', '输入预算：12000', '世界观 · 68', 'world.md', '输入 Token 预算不足', '70 / 4096']) {
      expect(wrapper.text()).toContain(text)
    }
    fetch.mockResolvedValueOnce(response({ ...active, selected_generation_id: 'v2', versions }))
    wrapper.getComponent(ElSelect).vm.$emit('update:modelValue', 'v2')
    await flushPromises()
    await sources()
    expect(wrapper.text()).toContain('完整请求本地估算：830')
    expect(wrapper.text()).toContain('生成前 Gemini 计数：745')
    expect(wrapper.text()).toContain('生成后实际输入（usage_metadata）：750')
    expect(wrapper.text()).not.toContain('历史输入记录：988')
    expect(fetch.mock.calls.filter(([url, opts]) => url.startsWith('/api/turns?') && opts.method === 'POST')).toHaveLength(1)
    await click('新一轮')
    fetch.mockResolvedValueOnce(response({ sequence: 2, files: [] }))
    await click('选择设定文件')
    await wrapper.findAll('.el-tree-node__content').find(node => node.text() === '动态状态')!.trigger('click')
    expect(wrapper.get<HTMLInputElement>('input[value="virtual:inventory"]').element.checked).toBe(false)
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})
