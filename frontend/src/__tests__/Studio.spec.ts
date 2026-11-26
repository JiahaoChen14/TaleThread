import { mount, flushPromises } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import ProviderErrorDetails from '../ProviderErrorDetails.vue'
import RagStudio from '../views/RagStudio.vue'
import { request } from '../lib'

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
