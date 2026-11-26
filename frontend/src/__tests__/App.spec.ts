import { describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { count, request, useStudio } from '../lib'

describe('创作工作室', () => {
  it('正文计数支持换行与 Unicode 字符', () => {
    expect(count('春\n风 🌿')).toBe(3)
  })
  it('按项目发送请求且显示后端的业务错误', async () => {
    const fetch = vi
      .fn()
      .mockResolvedValue({
        ok: false,
        status: 409,
        json: async () => ({ detail: '请先配置 文本生成 API' }),
      })
    vi.stubGlobal('fetch', fetch)
    await expect(request('/turns', 'POST', { outline: '入城' }, 'book-1')).rejects.toThrow(
      '请先配置 文本生成 API',
    )
    expect(fetch.mock.calls[0]?.[0]).toBe('/api/turns?project_id=book-1')
    vi.unstubAllGlobals()
  })
  it('保存项目选择', () => {
    setActivePinia(createPinia())
    const s = useStudio()
    s.select('demo')
    expect(localStorage.getItem('talethread.project')).toBe('demo')
  })
})
