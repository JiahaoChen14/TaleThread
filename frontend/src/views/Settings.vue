<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import {
  ElButton,
  ElInput,
  ElInputNumber,
  ElSelect,
  ElOption,
  ElSwitch,
  ElMessage,
} from 'element-plus'
import { useStudio, fmtDate, type Progress, type Settings, type Summary } from '../lib'
const s = useStudio(),
  form = ref<Settings>(),
  generationApiKey = ref(''),
  summaryApiKey = ref(''),
  summaries = ref<Summary[]>([]),
  progress = ref<Progress>(),
  tab = ref('models'),
  baseline = ref('')
watch(
  [form, generationApiKey, summaryApiKey],
  () => {
    s.dirty =
      !!baseline.value &&
      (JSON.stringify(form.value) !== baseline.value || !!generationApiKey.value || !!summaryApiKey.value)
  },
  { deep: true, flush: 'sync' },
)
async function stats() {
  progress.value = await s.api('/summaries/status')
  summaries.value = await s.api('/summaries')
}
async function init() {
  form.value = await s.api('/settings')
  baseline.value = JSON.stringify(form.value)
  s.dirty = false
  await stats()
}
onMounted(() => s.run('读取设置', init))
async function save() {
  if (!form.value) return
  await s.run('保存设置', async () => {
    const { generation_configured, summary_configured, warning, ...fields } = form.value!
    const cfg = await s.api<Settings>('/settings', 'PUT', {
      ...fields,
      generation_api_key: generationApiKey.value,
      summary_api_key: summaryApiKey.value,
    })
    await s.refresh()
    generationApiKey.value = ''
    summaryApiKey.value = ''
    await init()
    if (cfg.warning) ElMessage.warning(cfg.warning)
    else ElMessage.success('设置已保存')
  })
}
</script>
<template>
  <div class="page-heading">
    <div><h1>工作室设置</h1></div>
  </div>
  <div class="view-tabs">
    <button
      v-for="(title, k) in { models: '模型与存储', summary: '剧情总结' }"
      :key="k"
      :class="{ active: tab === k }"
      @click="tab = k"
    >
      {{ title }}
    </button>
  </div>
  <form v-if="form" @submit.prevent="save">
    <div v-if="tab === 'models'" class="settings-grid">
      <section class="panel">
        <div class="panel-head">
          <h2>文本生成 API</h2>
          <span class="folio">正文生成与重写</span>
        </div>
        <label
          >API Key · {{ form.generation_configured ? '已配置' : '未配置'
          }}<el-input
            v-model="generationApiKey"
            type="password"
            autocomplete="new-password"
            placeholder="输入新密钥，留空保留原值" /></label
        ><label
          >模型名称<el-input
            v-model="form.generation_model"
            placeholder="用于生成正文的模型 ID" /></label
        ><label>Base URL<el-input v-model="form.generation_base_url" /></label>
      </section>
      <section class="panel">
        <div class="panel-head">
          <h2>文本总结 API</h2>
          <span class="folio">剧情总结</span>
        </div>
        <label
          >API Key · {{ form.summary_configured ? '已配置' : '未配置'
          }}<el-input
            v-model="summaryApiKey"
            type="password"
            autocomplete="new-password"
            placeholder="输入新密钥，留空保留原值" /></label
        ><label>模型名称<el-input v-model="form.summary_model" /></label
        ><label>Base URL<el-input v-model="form.summary_base_url" /></label>
      </section>
      <section class="panel">
        <h2>本地 Embedding</h2>
        <label>模型名称或本地模型目录<el-input v-model="form.embedding_model" /></label
        ><label
          >推理设备<el-select v-model="form.embedding_device"
            ><el-option label="CPU" value="cpu" /><el-option label="CUDA" value="cuda" /></el-select
        ></label>
      </section>
      <section class="panel">
        <h2>上下文与存储</h2>
        <label
          >输入 Token 预算（字符估算）<el-input-number
            v-model="form.token_budget"
            :min="500"
            :max="500000"
            :step="500" /></label
        ><label>数据根目录<el-input v-model="form.data_dir" /></label>
        <p class="hint">更改目录会打开该位置的项目。迁移与备份请在服务停止后进行。</p>
      </section>
    </div>
    <div v-else class="settings-grid">
      <section class="panel">
        <h2>自动总结</h2>
        <label class="switch-line">启用自动总结<el-switch v-model="form.auto_summary" /></label
        ><label
          >间隔轮次<el-input-number v-model="form.summary_interval" :min="1" :max="1000"
        /></label>
        <p class="hint">
          已总结至第 {{ progress?.covered_through_sequence || 0 }} 轮，当前有
          {{ progress?.pending || 0 }} 轮待总结。
        </p>
        <el-button
          :disabled="!progress?.pending || !!s.busy"
          @click="
            s.run('正在总结剧情', async () => {
              await s.api('/summaries/generate', 'POST')
              await stats()
              ElMessage.success('总结草稿已保存')
            })
          "
          >立即总结</el-button
        >
      </section>
      <section class="panel">
        <h2>总结历史</h2>
        <p v-if="!summaries.length" class="mini-empty">尚无总结草稿</p>
        <details v-for="c in summaries" :key="c.id">
          <summary>
            第 {{ c.start_sequence }}–{{ c.covered_through_sequence }} 轮 ·
            {{ c.status === 'valid' ? '有效' : '已过期' }}
          </summary>
          <small>{{ fmtDate(c.created_at) }}</small>
          <pre>{{ c.summary_content }}</pre>
          <router-link :to="{ path: '/memory', query: { file: c.draft_file } }"
            >打开草稿编辑器</router-link
          >
        </details>
      </section>
    </div>
    <div class="savebar">
      <el-button type="primary" native-type="submit" :disabled="!!s.busy">保存设置</el-button>
    </div>
  </form>
</template>
