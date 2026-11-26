import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { expect, it, vi } from 'vitest'
import Writing from '../views/Writing.vue'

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
    .mockResolvedValueOnce(response({ ...active, selected_generation_id: 'v2', versions: [v1, { ...v1, id: 'v2', version: 2, output_text: '她推开门。' }] }))
  vi.stubGlobal('fetch', fetch)
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/', component: Writing }] })
  await router.push('/')
  const wrapper = mount(Writing, { global: { plugins: [createPinia(), router] } })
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
    await click('生成正文')
    expect((wrapper.get('textarea[aria-label="小说正文"]').element as HTMLTextAreaElement).value).toBe('门开了。')
    await wrapper.get('textarea[aria-label="重写要求"]').setValue('写出动作')
    await click('重写正文')
    const lastCall = fetch.mock.calls[fetch.mock.calls.length - 1]!
    expect(lastCall[0]).toContain('/turns/one/rewrite')
    expect(JSON.parse(lastCall[1].body)).toEqual({ revision_prompt:'写出动作', expected_generation_id:'v1' })
    expect(fetch.mock.calls.filter(([url, opts]) => url.startsWith('/api/turns?') && opts.method === 'POST')).toHaveLength(1)
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})
