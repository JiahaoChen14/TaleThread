<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElButton, ElInput, ElTree, ElMessage, ElMessageBox } from 'element-plus'
import { compareFilePaths, useStudio, groups } from '../lib'
const s = useStudio(),
  route = useRoute()
const memoryGroups: Record<string, string> = { ...groups, 'memory/events': '历史事件' }
const category = ref(
  String(
    route.query.group ||
      Object.keys(memoryGroups).find((k) => String(route.query.file).startsWith(k + '/')) ||
      'memory/items',
  ),
)
const listing = ref<{ path: string; folder: boolean }[]>([])
const folder = ref(category.value),
  key = ref(''),
  filename = ref(''),
  content = ref(''),
  initial = ref(''),
  hash = ref(''),
  notice = ref('')
type Node = { path: string; label: string; folder: boolean; children: Node[] }
const filter = ref('')
const nodes = computed(() => {
  const root: Node = {
    path: category.value,
    label: memoryGroups[category.value] || '',
    folder: true,
    children: [],
  }
  const lookup = new Map([[root.path, root]])
  for (const row of listing.value
    .filter((r) => r.path.startsWith(root.path + '/'))
    .sort((a, b) =>
      root.path === 'memory/characters'
        ? compareFilePaths(a.path, b.path)
        : a.path.length - b.path.length,
    )) {
    const parent = lookup.get(row.path.slice(0, row.path.lastIndexOf('/')))
    const node = { ...row, label: row.path.split('/').at(-1)!, children: [] }
    if (row.folder || row.path.includes(filter.value)) parent?.children.push(node)
    lookup.set(row.path, node)
  }
  return [root]
})
async function manage(action: 'POST' | 'PATCH' | 'DELETE') {
  if (!s.permitDiscard()) return
  const current = folder.value
  const name = action === 'DELETE' ? '' : window.prompt('目录名称')?.trim()
  if (action !== 'DELETE' && (!name || name.includes('/'))) return
  if (action === 'DELETE' && !window.confirm('删除选中的空目录？')) return
  await s.run('更新目录', async () => {
    const parent = current.slice(0, current.lastIndexOf('/'))
    const target = (action === 'POST' ? current : parent) + '/' + name
    await s.api(
      '/memory/folders' +
        (action === 'POST' ? '' : '/' + current.split('/').map(encodeURIComponent).join('/')),
      action,
      action === 'DELETE' ? undefined : { path: target },
    )
    folder.value = action === 'DELETE' ? parent : target
    reset()
    await list()
  })
}
const path = computed(() => folder.value + '/' + filename.value.trim())
watch(
  [filename, content],
  () => {
    s.dirty = content.value !== initial.value || (!!filename.value && path.value !== key.value)
  },
  { flush: 'sync' },
)
function reset() {
  notice.value = ''
  key.value = ''
  filename.value = ''
  content.value = ''
  initial.value = ''
  hash.value = ''
  s.dirty = false
}
function change(g: string) {
  if (!s.permitDiscard()) return
  folder.value = g
  reset()
}
async function list() {
  listing.value = await s.api('/memory/tree')
}
function url(k: string) {
  return '/memory/files/' + k.split('/').map(encodeURIComponent).join('/')
}
async function open(k: string) {
  const file = await s.api<{ content: string; fingerprint: string; notice: string }>(url(k))
  notice.value = file.notice
  category.value = Object.keys(memoryGroups).find((group) => k.startsWith(group + '/')) || category.value
  folder.value = k.slice(0, k.lastIndexOf('/'))
  key.value = k
  filename.value = k.split('/').at(-1)!
  content.value = file.content
  initial.value = file.content
  hash.value = file.fingerprint
  s.dirty = false
}
function pick(k: string) {
  if (s.permitDiscard()) s.run('读取文件', () => open(k))
}
function create() {
  if (!s.permitDiscard()) return
  reset()
  filename.value = '新记忆.md'
}
async function save() {
  await s.run('保存文件', async () => {
    await s.api(url(path.value), 'PUT', {
      content: content.value,
      expected_hash: key.value === path.value ? hash.value : '',
    })
    await open(path.value)
    await list()
    ElMessage.success('记忆文件已保存')
  })
}
async function renameCharacter() {
  if (!s.permitDiscard()) return
  const name = window.prompt('新文件名', key.value.split('/').at(-1))?.trim()
  if (!name || name.includes('/') || name === key.value.split('/').at(-1)) return
  const target = folder.value + '/' + name
  await s.run('重命名人物文件', async () => {
    await s.api(url(key.value), 'PATCH', {path: target})
    await open(target)
    await list()
  })
}
function promote() {
  const text = content.value
  const base = filename.value
  category.value = 'memory/summaries'
  folder.value = category.value
  reset()
  filename.value = base
  content.value = text
}
async function archive() {
  try {
    await ElMessageBox.confirm('将此文件移入项目 archive 目录？', '归档记忆文件', {
      confirmButtonText: '归档',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  await s.run('归档文件', async () => {
    await s.api(url(key.value), 'DELETE')
    reset()
    await list()
  })
}
onMounted(() =>
  s.run('读取记忆库', async () => {
    await list()
    const k = String(route.query.file || '')
    if (k) await open(k)
  }),
)
</script>
<template>
  <div class="page-heading">
    <div>
      <h1>{{ groups[category] }}</h1>
    </div>
  </div>
  <div class="library-grid">
    <section class="panel">
      <label>搜索文件<el-input v-model="filter" /></label>
      <el-tree
        :data="nodes"
        node-key="path"
        :default-expanded-keys="[category]"
        :expand-on-click-node="false"
        @node-click="(node: Node) => (node.folder ? change(node.path) : pick(node.path))"
      />
      <p class="hint">{{ folder }}</p>
      <div class="actions">
        <el-button @click="create">新建文件</el-button
        ><el-button @click="manage('POST')">新建目录</el-button>
        <el-button :disabled="folder === category" @click="manage('PATCH')">重命名目录</el-button>
        <el-button :disabled="folder === category" @click="manage('DELETE')">删除空目录</el-button>
      </div>
    </section>
    <section class="panel">
      <div class="panel-head">
        <h2>{{ groups[category] }}编辑器</h2>
        <span class="folio">MD / YAML</span>
      </div>
      <p v-if="s.dirty" class="hint">有尚未保存的修改</p>
      <p v-if="notice" class="hint">{{ notice }}</p>
      <label>文件名<el-input v-model="filename" placeholder="例如：海港.md" /></label
      ><label
        >内容<el-input
          type="textarea"
          v-model="content"
          :rows="14"
          placeholder="输入 Markdown 或 YAML 内容…"
      /></label>
      <div class="actions">
        <el-button v-if="key && category==='memory/characters'" @click="renameCharacter">重命名人物文件</el-button>
        <el-button type="primary" :disabled="!filename.trim() || !!s.busy" @click="save"
          >保存文件</el-button
        ><el-button v-if="key && category === 'memory/drafts'" @click="promote"
          >整理为正式总结</el-button
        ><el-button v-if="key && category !== 'prompts'" @click="archive">归档</el-button>
      </div>
    </section>
  </div>
</template>
