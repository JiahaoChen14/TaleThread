<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { ElButton, ElInputNumber, ElInput, ElMessage } from 'element-plus'
import { useStudio } from '../lib'
interface Options {
  chunk_size: number
  overlap: number
  strategy: string
  batch_size: number
  top_k: number
  candidate_k: number
  max_distance: number | null
  document_type: string | null
  entity_field: string | null
  entity: string
}
const s = useStudio(),
  prefs = ref<Options>(),
  files = ref<string[]>([]),
  file = ref(''),
  chunks = ref<string[]>([])
const numeric = {
  chunk_size: '单条记忆建议上限（字符）',
  overlap: 'Chunk Overlap',
  batch_size: 'Embedding Batch Size',
  top_k: '最终选入上限（Top-K）',
  candidate_k: '候选召回数（Candidate-K）',
}
onMounted(() =>
  s.run('读取 RAG 设置', async () => {
    prefs.value = await s.api('/rag/settings')
    files.value = (await s.api<{ path: string }[]>('/memory/files'))
      .map((f) => f.path)
      .filter((k) => /^memory\/(events|summaries)\//.test(k))
  }),
)
function save() {
  s.run('保存 RAG 参数', async () => {
    await s.api('/rag/settings', 'PUT', prefs.value)
    ElMessage.success('项目参数已保存')
  })
}
function preview() {
  s.run('预览切块', async () => {
    chunks.value = await s.api('/rag/preview', 'POST', { path: file.value, settings: prefs.value })
  })
}
</script>
<template>
  <div v-if="prefs" class="settings-grid">
    <section class="panel">
      <h2>项目检索参数</h2>
      <label v-for="(label, key) in numeric" :key="key"
        >{{ label
        }}<el-input-number v-model="prefs[key]" :min="key === 'overlap' ? 0 : 1" :precision="0"
      /></label>
      <label
        >旧格式切块策略<select v-model="prefs.strategy">
          <option v-for="v in ['event-aware', 'paragraph', 'fixed', 'heading']" :key="v">
            {{ v }}
          </option>
        </select></label
      >
      <label
        >最大 Cosine Distance（越小越接近）<el-input-number
          v-model="prefs.max_distance"
          :min="0"
          :max="2"
          :step="0.05"
      /></label>
      <label
        >来源类型<select v-model="prefs.document_type">
          <option :value="null">全部</option>
          <option>events</option>
          <option>summaries</option>
        </select></label
      >
      <label
        >实体类型<select v-model="prefs.entity_field">
          <option :value="null">全部</option>
          <option value="characters">人物</option>
          <option value="organizations">组织</option>
          <option value="locations">地点</option>
          <option value="event_type">事件类型</option>
        </select></label
      ><label>实体名称<el-input v-model="prefs.entity" /></label
      ><el-button @click="save">保存项目参数</el-button>
    </section>
    <section class="panel">
      <h2>Chunk Preview</h2>
      <label
        >来源文件<select v-model="file">
          <option v-for="f in files" :key="f">{{ f }}</option>
        </select></label
      >
      <el-button :disabled="!file" @click="preview">预览当前参数</el-button>
      <p>{{ chunks.length }} 个片段</p>
      <article v-for="(c, i) in chunks" :key="i">
        <strong>#{{ i + 1 }} · {{ Array.from(c).length }} 字符</strong>
        <pre>{{ c }}</pre>
      </article>
    </section>
  </div>
</template>
