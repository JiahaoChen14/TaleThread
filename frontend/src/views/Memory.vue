<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElButton, ElInput, ElOption, ElSelect, ElMessage, ElMessageBox } from 'element-plus'
import { useStudio, fmtDate } from '../lib'
const s = useStudio(),
  route = useRoute()
const groups: Record<string, string> = {
  'memory/events': '事件',
  'memory/characters': '人物',
  'memory/organizations': '组织',
  'memory/locations': '地点',
  'memory/world': '世界观',
  'memory/summaries': '正式总结',
  'memory/drafts': '总结草稿',
  worldbook: '关键词世界书',
  prompts: '提示词',
}
const listing = ref<{ path: string }[]>([]),
  folder = ref('memory/events'),
  key = ref(''),
  filename = ref(''),
  content = ref(''),
  initial = ref(''),
  hash = ref(''),
  notice = ref('')
const index = ref<{ documents: number; chunks: number; indexed_at: string; model: string }>(),
  query = ref(''),
  type = ref(''),
  hits = ref<{ source_file: string; text: string; distance: number }[]>([]),
  searched = ref(false),
  tab = ref('files')
const entries = computed(() => listing.value.filter((i) => i.path.startsWith(folder.value + '/')))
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
  listing.value = await s.api('/memory/files')
  index.value = await s.api('/rag/status')
}
function url(k: string) {
  return '/memory/files/' + k.split('/').map(encodeURIComponent).join('/')
}
async function open(k: string) {
  const file = await s.api<{ content: string; fingerprint: string; notice: string }>(url(k))
  notice.value = file.notice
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
function promote() {
  const text = content.value
  const base = filename.value
  folder.value = 'memory/summaries'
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
async function search() {
  await s.run('检索记忆', async () => {
    hits.value = await s.api('/rag/search', 'POST', {
      query: query.value,
      document_type: type.value || null,
    })
    searched.value = true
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
    <div><h1>记忆库</h1></div>
  </div>
  <div class="view-tabs">
    <button :class="{ active: tab === 'files' }" @click="tab = 'files'">记忆文件</button
    ><button :class="{ active: tab === 'rag' }" @click="tab = 'rag'">RAG 检索</button>
  </div>
  <div v-if="tab === 'files'" class="library-grid">
    <section class="panel">
      <div class="panel-head">
        <h2>文件目录</h2>
        <el-button size="small" @click="create">新建文件</el-button>
      </div>
      <el-select aria-label="记忆目录" :model-value="folder" @update:model-value="change"
        ><el-option v-for="(v, k) in groups" :key="k" :label="v" :value="k"
      /></el-select>
      <p v-if="!entries.length" class="mini-empty">此目录暂无文件</p>
      <button
        class="list-item"
        :class="{ picked: key === f.path }"
        v-for="f in entries"
        :key="f.path"
        @click="pick(f.path)"
      >
        {{ f.path.split('/').at(-1) }}
      </button>
    </section>
    <section class="panel">
      <div class="panel-head">
        <h2>{{ groups[folder] }}编辑器</h2>
        <span class="folio">MD / YAML</span>
      </div>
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
        <el-button type="primary" :disabled="!filename.trim() || !!s.busy" @click="save"
          >保存文件</el-button
        ><el-button v-if="key && folder === 'memory/drafts'" @click="promote"
          >整理为正式总结</el-button
        ><el-button v-if="key && folder !== 'prompts'" @click="archive">归档</el-button>
      </div>
    </section>
  </div>
  <div v-else class="library-grid">
    <section class="panel">
      <h2>本地向量索引</h2>
      <div class="metric">{{ index?.documents || 0 }} <small>份文档</small></div>
      <p>{{ index?.chunks || 0 }} 个检索片段</p>
      <p class="hint">
        {{ index?.indexed_at ? '上次重建 ' + fmtDate(index.indexed_at) : '尚未建立索引' }}
      </p>
      <p class="hint">{{ index?.model }}</p>
      <el-button
        type="primary"
        class="wide"
        :loading="s.busy === '重建本地索引'"
        :disabled="!!s.busy"
        @click="
          s.run('重建本地索引', async () => {
            await s.api('/rag/rebuild', 'POST')
            await list()
            hits = []
            searched = false
            ElMessage.success('索引已切换')
          })
        "
        >重建 RAG 索引</el-button
      >
    </section>
    <section class="panel">
      <h2>检索测试</h2>
      <label
        >查询文本<el-input
          type="textarea"
          :rows="3"
          v-model="query"
          placeholder="输入粗纲、事件或线索…" /></label
      ><label
        >文档类型<el-select v-model="type"
          ><el-option label="所有正式记忆" value="" /><el-option
            v-for="(v, k) in groups"
            v-show="String(k).startsWith('memory/') && k !== 'memory/drafts'"
            :key="k"
            :value="String(k).split('/').pop() || ''"
            :label="v" /></el-select></label
      ><el-button :disabled="!query.trim() || !!s.busy" @click="search">检索</el-button>
      <p v-if="searched && !hits.length" class="mini-empty">没有匹配的有效片段。</p>
      <article v-for="(hit, i) in hits" :key="i" class="hit">
        <strong>{{ hit.source_file }}</strong>
        <pre>{{ hit.text }}</pre>
      </article>
    </section>
  </div>
</template>
