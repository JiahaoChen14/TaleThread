import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { expect, it, vi } from 'vitest'
import CharacterState from '../views/CharacterState.vue'

it('刷新后可按 Windows 子目录路径查找并选择新增人物', async () => {
  const profiles = [
    {id:'other', name:'丙', path:'memory/characters/2.god/丙.md', archived:false},
    {id:'one', name:'甲', path:'memory/characters/1.main/甲.md', archived:false},
  ]
  vi.stubGlobal('fetch', vi.fn(async (url:string) => ({
    ok:true, json:async () => url.includes('/history') ? {values:{},history:[]} :
      {definitions:[], profiles:[...profiles], sequence:0},
  })))
  const wrapper = mount(CharacterState, {
    props: { loaded: ['other'] },
    global: { plugins: [createPinia()] },
  })
  try {
    await flushPromises()
    expect(wrapper.get('[aria-label="人物目录"] .el-tree-node__content').text()).toBe('1.main')
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/one/history'), expect.anything())
    profiles.push({id:'two', name:'乙', path:'memory/characters/god/古城/乙.md', archived:false})
    await wrapper.findAll('button').find(b=>b.text()==='刷新人物列表')!.trigger('click')
    await flushPromises()
    await wrapper.get('[aria-label="搜索人物"]').setValue('GOD\\古城')
    const people = wrapper.get('[aria-label="人物目录"]')
    expect(people.text()).toContain('古城')
    expect(people.text()).toContain('乙.md')
    expect(people.text()).not.toContain('甲.md')
    await people.findAll('.el-tree-node__content').find(node=>node.text()==='乙.md')!.trigger('click')
    await flushPromises()
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/two/history'), expect.anything())
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})

it('轮内操作按顺序预览并提交，保留已有操作参数和读取时的版本标记', async () => {
  const data = {
    definitions: [{ id: 'power', name: '力量', enabled: true, sort_order: 0, description: '' }],
    profiles: [{ id: 'hero', name: '主角', path: 'memory/characters/主角.md', archived: false }],
    sequence: 2,
  }
  const get = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.includes('/versions/')
        ? {
            active: true,
            before: 10,
            revision: 'abc',
            operations: [{ operation: 'DELTA', value: 5 }],
          }
        : data,
  }))
  vi.stubGlobal('fetch', get)
  const wrapper = mount(CharacterState, {
    props: { generation: 'v2', sequence: 2 },
    global: { plugins: [createPinia()] },
  })
  const button = (name: string) => wrapper.findAll('button').find((b) => b.text() === name)!
  try {
    await flushPromises()
    expect(wrapper.text()).toContain('轮前 10 → 轮后 15')
    await button('添加操作').trigger('click')
    await wrapper.findAll('.op select')[1]!.setValue('MULTIPLY')
    await wrapper.findAll('.op input')[1]!.setValue('2')
    expect(wrapper.text()).toContain('轮前 10 → 轮后 30')
    await wrapper.findAll('.op')[1]!.findAll('button')[0]!.trigger('click')
    expect(wrapper.text()).toContain('轮前 10 → 轮后 25')
    await button('保存操作').trigger('click')
    await flushPromises()
    expect(get).toHaveBeenCalledWith(
      expect.stringContaining('/versions/v2/power?expected_revision=abc'),
      expect.objectContaining({
        method: 'PUT',
        body: JSON.stringify([
          { operation: 'MULTIPLY', value: '2' },
          { operation: 'DELTA', value: 5 },
        ]),
      }),
    )
  } finally {
    wrapper.unmount()
    vi.unstubAllGlobals()
  }
})
