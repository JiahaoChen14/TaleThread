<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElInput, ElButton, ElInputNumber } from 'element-plus'
import { useStudio } from '../lib'
type Meta = Record<string, string | number | boolean>
interface Hit extends Meta {
  document_id: string
  source_file: string
  text: string
  distance: number
}
interface Report {
  query: string
  embedded: boolean
  candidates: number
  hits: Hit[]
  excluded: { id: string; source: string; reason: string }[]
}
interface Row {
  id: string
  text: string
  metadata: Meta
  dimension: number
  vector: number[]
}
const s = useStudio(),
  tabs = ['Overview', 'Query Playground', 'Chunk Browser', 'Metadata Explorer'],
  tab = ref('Overview')
const state = ref<Record<string, unknown>>({}),
  failure = ref(''),
  q = ref(''),
  limit = ref<number>(),
  entity = ref(''),
  entityField = ref(''),
  kind = ref(''),
  report = ref<Report>()
const rows = ref<Row[]>([]),
  source = ref(''),
  id = ref(''),
  next = ref<number | null>(null),
  offset = ref(0),
  pages = ref<number[]>([])
const labels: Record<string, string> = {
  collection: '活动 Collection',
  documents: '文档数',
  chunks: '片段数',
  indexed_at: '建立时间',
  model: 'Embedding 模型',
  provider: 'Embedding Provider',
  dimension: '向量维度',
  chunking_version: '切块配置版本',
  compatible: '索引状态',
  warnings: '索引提示',
}
const stats = ref<{ field: string; type: string; chunks: number }[]>([])
async function overview() {
  state.value = await s.api('/rag/status')
}
onMounted(() => s.run('检查索引', overview))
function check() {
  s.run('检查索引配置与维度', async () => {
    state.value = await s.api('/rag/check', 'POST')
  })
}
function rebuild() {
  s.run('重建索引', async () => {
    failure.value = ''
    try {
      await s.api('/rag/rebuild', 'POST')
      await overview()
      report.value = undefined
      rows.value = []
    } catch (e) {
      failure.value = (e as Error).message
      throw e
    }
  })
}
function search() {
  s.run('检索历史剧情', async () => {
    report.value = undefined
    report.value = await s.api('/rag/query', 'POST', {
      query: q.value,
      limit: limit.value,
      document_type: kind.value || null,
      entity: entity.value || null,
      entity_field: entityField.value || null,
    })
  })
}
function browse(start = 0) {
  s.run('读取片段', async () => {
    if (tab.value === tabs[3]) stats.value = await s.api('/rag/metadata')
    const params = new URLSearchParams({
      source: source.value,
      kind: kind.value,
      chunk_id: id.value,
      offset: String(start),
    })
    const r = await s.api<{ items: Row[]; next: number | null }>('/rag/chunks?' + params)
    rows.value = r.items
    next.value = r.next
    offset.value = start
    if (!start) pages.value = []
  })
}
function nextPage() {
  if (next.value === null) return
  pages.value.push(offset.value)
  browse(next.value)
}
function selectTab(t: string) {
  tab.value = t
  if (t === tabs[2] || t === tabs[3]) browse()
}
</script>
<template>
  <div class="page-heading"><h1>RAG Studio</h1></div>
  <div class="view-tabs">
    <button
      v-for="t in tabs"
      :key="t"
      :class="{ active: t === tab }"
      :disabled="!!s.busy"
      @click="selectTab(t)"
    >
      {{ t }}
    </button>
  </div>
  <section v-if="tab === 'Overview'" class="panel">
    <h2>活动索引 · {{ s.pid }}</h2>
    <dl>
      <template v-for="(v, k) in state" :key="k"
        ><dt>{{ labels[k] || k }}</dt>
        <dd>
          {{
            k === 'compatible'
              ? !state.collection
                ? '未建索引'
                : v
                  ? '配置一致'
                  : '需要重建'
              : v === ''
                ? '—'
                : v
          }}
        </dd></template
      >
    </dl>
    <el-button @click="check">检查配置</el-button
    ><el-button type="primary" @click="rebuild">重建索引</el-button>
    <p v-if="failure">{{ failure }}</p>
  </section>
  <section v-else class="panel">
    <label
      >文档类型<select v-model="kind">
        <option value="">全部</option>
        <option>events</option>
        <option>summaries</option>
      </select></label
    >
    <template v-if="tab === 'Query Playground'"
      ><label>查询文本<el-input type="textarea" v-model="q" /></label
      ><label
        >实体类型<select v-model="entityField">
          <option value="">全部</option>
          <option value="characters">人物</option>
          <option value="organizations">组织</option>
          <option value="locations">地点</option>
          <option value="event_type">事件类型</option>
        </select></label
      ><label>实体名称<el-input v-model="entity" /></label>
      <label>临时 RAG Retrieval Top-K<el-input-number v-model="limit" :min="1" :max="100" /></label
      ><el-button :disabled="!q.trim()" @click="search">检索</el-button>
      <template v-if="report"
        ><h2>{{ report.query }}</h2>
        <p>
          Query Embedding {{ report.embedded ? '成功' : '未执行' }} · 候选 {{ report.candidates }} ·
          返回 {{ report.hits.length }}
        </p>
        <p>Cosine Distance 越小，距离越近。</p>
        <article class="hit" v-for="(hit, i) in report.hits" :key="hit.document_id">
          <strong>#{{ i + 1 }} · {{ hit.source_file }}</strong>
          <p>Cosine Distance {{ hit.distance }}</p>
          <pre>{{ hit.text }}</pre>
          <details>
            <summary>Metadata</summary>
            <pre>{{
              JSON.stringify(
                Object.fromEntries(Object.entries(hit).filter(([k]) => k !== 'text')),
                null,
                2,
              )
            }}</pre>
          </details>
        </article>
        <p v-for="e in report.excluded" :key="e.id">{{ e.source }} · {{ e.reason }}</p></template
      ></template
    >
    <template v-else
      ><details v-if="tab === 'Metadata Explorer'">
        <summary>字段统计</summary>
        <table>
          <tbody>
            <tr v-for="f in stats" :key="f.field">
              <th>{{ f.field }}</th>
              <td>{{ f.type }}</td>
              <td>{{ f.chunks }} 个片段</td>
            </tr>
          </tbody>
        </table>
      </details>
      <label>来源文件<el-input v-model="source" /></label
      ><label>Chunk ID<el-input v-model="id" /></label><el-button @click="browse()">查找</el-button>
      <p v-if="!rows.length">当前页没有片段。</p>
      <article v-for="r in rows" :key="r.id" class="hit">
        <router-link :to="{ path: '/memory', query: { file: String(r.metadata.source_file) } }">{{
          r.metadata.source_file
        }}</router-link>
        <p>{{ r.id }}</p>
        <template v-if="tab === 'Chunk Browser'">
          <pre>{{ r.text }}</pre>
          <p>{{ r.dimension }} 维 · {{ r.vector.join(', ') }}</p></template
        >
        <table>
          <tbody>
            <tr v-for="(v, k) in r.metadata" :key="k">
              <th>{{ k }}</th>
              <td>{{ typeof v }}</td>
              <td>{{ v }}</td>
            </tr>
          </tbody>
        </table>
      </article>
      <el-button :disabled="!pages.length" @click="browse(pages.pop() || 0)">上一页</el-button
      ><el-button :disabled="next === null" @click="nextPage">下一页</el-button></template
    >
  </section>
</template>
