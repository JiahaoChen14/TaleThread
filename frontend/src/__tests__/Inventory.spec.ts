import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, expect, it, vi } from 'vitest'
import { ElSelect } from 'element-plus'
import App from '../App.vue'
import { useStudio } from '../lib'
import router from '../router'
import Inventory from '../views/Inventory.vue'

const definitions = [
  { id: 'water', name: '饮用水', folder_path: '补给/饮品', sort_order: 0, enabled: true },
  { id: 'fuel', name: '汽油', folder_path: '', sort_order: 1, enabled: true },
]
const water = { quantity: 0.3, description: '瓶装' }
const zero = { quantity: 0, description: '' }
const catalogue = {
  definitions,
  initial: { water },
  values: { water, fuel: zero },
  sequence: 1,
  warnings: [],
}
const v1 = {
  id: 'v1',
  version: 1,
  output_text: '初稿',
  kind: 'generate',
  context_snapshot: '{}',
  created_at: '2026-01-01',
}
const v2 = { ...v1, id: 'v2', version: 2, output_text: '定稿' }
const turn = {
  id: 'turn',
  outline: '出门',
  selected_generation_id: 'v2',
  status: 'active',
  sequence: 1,
  versions: [v1, v2],
}
const response = (data: unknown, status = 200) => ({
  ok: status < 300,
  status,
  json: async () => data,
})

afterEach(() => vi.unstubAllGlobals())

it('分别保护属性和物品草稿，并阻止丢失物品编辑的切换', async () => {
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.split('?')[0]
    if (path === '/api/projects')
      return response([
        { id: 'default', name: '当前作品' },
        { id: 'second', name: '第二本' },
      ])
    if (path === '/api/turns') return response([turn])
    if (path === '/api/turns/turn') return response(turn)
    if (path === '/api/inventory') return response(catalogue)
    if (path === '/api/inventory/versions/v2/water') {
      if (init?.method === 'PUT') return response({ revision: 'saved', warnings: [] })
      return response({ active: true, before: water, operations: [], revision: 'original' })
    }
    throw new Error('Unexpected URL ' + url)
  })
  const confirm = vi.fn(() => false)
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('confirm', confirm)
  localStorage.removeItem('talethread.project')
  const pinia = createPinia()
  const studio = useStudio(pinia)
  await router.push('/?turn=turn')
  const wrapper = mount(App, {
    global: {
      plugins: [pinia, router],
      stubs: {
        CharacterState: {
          emits: ['dirty'],
          template:
            '<div><button @click="$emit(\'dirty\', true)">修改属性</button><button @click="$emit(\'dirty\', false)">保存属性</button></div>',
        },
      },
    },
  })
  const click = async (name: string) => {
    const button = wrapper.findAll('button').find((node) => node.text() === name)
    expect(button).toBeDefined()
    await button!.trigger('click')
    await flushPromises()
  }
  try {
    await flushPromises()
    await click('角色属性')
    await click('修改属性')
    await click('角色物品')
    await click('增减数量')
    await wrapper.get('input[aria-label="数量 1"]').setValue('-0.1')
    expect(wrapper.get('[data-test="after"]').text()).toBe('0.2 · 瓶装')
    await click('设置描述')
    await wrapper.get('textarea[aria-label="描述 2"]').setValue('007')
    expect(wrapper.get('[data-test="after"]').text()).toBe('0.2 · 007')

    const selector = wrapper.get<HTMLSelectElement>('select[aria-label="选择物品"]')
    await selector.setValue('fuel')
    expect(selector.element.value).toBe('water')

    const version = wrapper
      .findAllComponents(ElSelect)
      .find((node) => node.props('modelValue') === 'v2')!
    version.vm.$emit('update:modelValue', 'v1')
    await flushPromises()
    expect(version.props('modelValue')).toBe('v2')

    await click('新一轮')
    await router.push('/?turn=another')
    expect(router.currentRoute.value.query.turn).toBe('turn')
    await router.push('/inventory')
    expect(router.currentRoute.value.path).toBe('/')
    const project = wrapper
      .findAllComponents(ElSelect)
      .find((node) => node.props('modelValue') === 'default')!
    project.vm.$emit('update:modelValue', 'second')
    await flushPromises()
    expect(studio.pid).toBe('default')
    expect(confirm).toHaveBeenCalledTimes(6)
    expect(studio.dirty).toBe(true)

    await click('正文')
    await click('角色物品')
    expect(wrapper.get('textarea[aria-label="描述 2"]').element).toHaveProperty('value', '007')
    await click('保存操作')
    const call = fetch.mock.calls.find(
      ([url, init]) => url.includes('expected_revision=original') && init?.method === 'PUT',
    )
    expect(JSON.parse(String(call?.[1]?.body))).toEqual([
      { operation: 'DELTA_QUANTITY', value: -0.1 },
      { operation: 'SET_DESCRIPTION', value: '007' },
    ])
    expect(studio.dirty).toBe(true)
    await click('角色属性')
    await click('保存属性')
    expect(studio.dirty).toBe(false)
  } finally {
    wrapper.unmount()
  }
})

it('管理页可以搜索、隐藏零数量，并按物品查看历史', async () => {
  const fetch = vi.fn(async (url: string) =>
    url.includes('/history')
      ? response({
          history: [
            {
              item_id: 'water',
              sequence: 1,
              turn_id: 'turn',
              generation_id: 'v1',
              version: 1,
              operation_order: 0,
              operation: 'SET_DESCRIPTION',
              value: '瓶装',
              status: 'inactive',
              before: zero,
              after: water,
              warning: '',
            },
          ],
        })
      : url.includes('/turns/turn')
        ? response(turn)
        : response(catalogue),
  )
  vi.stubGlobal('fetch', fetch)
  const wrapper = mount(Inventory, {
    global: {
      plugins: [createPinia()],
      stubs: {
        ElDialog: { props: ['modelValue'], template: '<div v-if="modelValue"><slot /></div>' },
      },
    },
  })
  try {
    await flushPromises()
    await wrapper.get('button[title="未归类"]').trigger('click')
    expect(wrapper.text()).toContain('汽油')
    await wrapper.get('input[type="checkbox"]').setValue(true)
    expect(wrapper.text()).not.toContain('汽油')
    const search = wrapper.get('input[type="search"]')
    await search.setValue('油')
    expect(wrapper.text()).toContain('没有匹配的物品')
    await search.setValue('水')
    await wrapper
      .findAll('button')
      .find((button) => button.text() === '历史')!
      .trigger('click')
    await flushPromises()
    expect(fetch.mock.calls.some(([url]) => url.includes('status=all&item_id=water'))).toBe(true)
    expect(wrapper.text()).toContain('未选版本')
    await wrapper.get('.inventory-history .inventory-link').trigger('click')
    await flushPromises()
    expect(wrapper.get('.inventory-reader').text()).toBe('初稿')
  } finally {
    wrapper.unmount()
  }
})

it('默认只显示目录，逐级打开，并将物品移到新目录', async () => {
  let items = [...definitions]
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === 'PUT' && url.includes('/definitions/water')) {
      const moved = JSON.parse(String(init.body)) as (typeof items)[number]
      items = items.map((item) => (item.id === moved.id ? moved : item))
      return response(moved)
    }
    return response({ ...catalogue, definitions: items })
  })
  vi.stubGlobal('fetch', fetch)
  const wrapper = mount(Inventory, { global: { plugins: [createPinia()] } })
  const click = async (name: string) => {
    const button = wrapper.findAll('button').find((node) => node.text() === name)
    expect(button).toBeDefined()
    await button!.trigger('click')
  }
  try {
    await flushPromises()
    expect(wrapper.find('table').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('饮用水')
    await wrapper.get('button[title="补给"]').trigger('click')
    expect(wrapper.find('table').exists()).toBe(false)
    await wrapper.get('button[title="补给/饮品"]').trigger('click')
    expect(wrapper.get('table').text()).toContain('饮用水')
    expect(wrapper.text()).not.toContain('汽油')
    await click('新增物品')
    expect(wrapper.get<HTMLInputElement>('input[list="inventory-folders"]').element.value).toBe('补给/饮品')
    await click('取消')

    await click('编辑')
    await wrapper.get('input[list="inventory-folders"]').setValue('仓库/水')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(items.find((item) => item.id === 'water')?.folder_path).toBe('仓库/水')
    expect(wrapper.get('table').text()).toContain('饮用水')
    await click('物品目录')
    expect(wrapper.find('button[title="补给"]').exists()).toBe(false)
    expect(wrapper.find('button[title="仓库"]').exists()).toBe(true)
    expect(wrapper.find('table').exists()).toBe(false)
  } finally {
    wrapper.unmount()
  }
})
