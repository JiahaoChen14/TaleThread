import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import { useStudio } from '../lib'
import ManuscriptPreview from '../views/ManuscriptPreview.vue'

it('分别恢复作品页码，并在全文缩短后停在最后一页', async () => {
  let width = 400
  const pinia = createPinia()
  const studio = useStudio(pinia)
  const originalProject = studio.pid
  const first = 'preview-first'
  const second = 'preview-second'
  studio.select(first)
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({ width: 100 } as DOMRect)
  vi.spyOn(HTMLElement.prototype, 'scrollWidth', 'get').mockImplementation(() => width)
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    disconnect() {}
  })
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: true,
    json: async () => ({ text: '小说正文', turn_count: 1 }),
  })))

  const wrapper = mount(ManuscriptPreview, {
    props: { modelValue: true },
    global: {
      plugins: [pinia],
      stubs: {
        ElDialog: { props: ['modelValue'], template: '<section v-if="modelValue"><slot /></section>' },
      },
    },
  })
  const status = () => wrapper.get('.page-controls [role="status"]').text()
  try {
    await flushPromises()
    expect(status()).toBe('1 / 4 页')
    const next = () => wrapper.findAll('button').find(button => button.text() === '下一页')!.trigger('click')
    await next()
    await next()
    expect(status()).toBe('3 / 4 页')

    await wrapper.setProps({ modelValue: false })
    await wrapper.setProps({ modelValue: true })
    await flushPromises()
    expect(status()).toBe('3 / 4 页')
    expect(wrapper.get('a[download]').attributes('href')).toBe(`/api/manuscript/download?project_id=${first}`)

    studio.select(second)
    await flushPromises()
    expect(status()).toBe('1 / 4 页')
    width = 200
    studio.select(first)
    await flushPromises()
    expect(status()).toBe('2 / 2 页')
    expect(localStorage.getItem(`talethread.manuscript.page.${first}`)).toBe('1')
  } finally {
    wrapper.unmount()
    studio.select(originalProject)
    localStorage.removeItem(`talethread.manuscript.page.${first}`)
    localStorage.removeItem(`talethread.manuscript.page.${second}`)
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  }
})
