<script setup lang="ts">
import RagSettings from './RagSettings.vue'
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
import { useStudio, debugDetail, fmtDate, type Progress, type Settings, type Summary } from '../lib'
const textUses = {
  generation: { title: '文本生成 API', description: '正文生成与重写' },
  summary: { title: '剧情总结 API', description: '手动与自动总结' },
  feedback: { title: '写作反馈分析', description: '' },
}
type TextUse = keyof typeof textUses
type ModelUse = TextUse | 'embedding'
const s = useStudio(),
  form = ref<Settings>(),
  apiKeys = ref<Record<TextUse, string>>({ generation: '', summary: '', feedback: '' }),
  summaries = ref<Summary[]>([]),
  progress = ref<Progress>(),
  openedSummary = ref(''),
  tab = ref('models'),
  baseline = ref('')
watch(
  [form, apiKeys],
  () => {
    s.dirty =
      !!baseline.value &&
      (JSON.stringify(form.value) !== baseline.value ||
        Object.values(apiKeys.value).some(Boolean))
  },
  { deep: true, flush: 'sync' },
)
async function stats() {
  const nextProgress = await s.api<Progress>('/summaries/status')
  summaries.value = await s.api<Summary[]>('/summaries')
  progress.value = nextProgress
}
watch(
  () => progress.value?.auto_running,
  (running, _, onCleanup) => {
    if (!running) return
    const timer = window.setInterval(() => {
      if (!s.busy) void stats().catch(() => {})
    }, 2000)
    onCleanup(() => window.clearInterval(timer))
  },
)
async function runSummary(previous?: Summary) {
  await s.run(previous ? '正在重新总结剧情' : '正在总结剧情', async () => {
    const endpoint = previous ? '/summaries/' + previous.id + '/regenerate' : '/summaries/generate'
    const summary = await s.api<Summary>(endpoint, 'POST')
    openedSummary.value = summary.id
    await stats()
    ElMessage.success(summary.draft_file ? '总结草稿已保存' : '本次没有新增记忆')
  })
}
const summaryStates: Record<string, string> = {
  valid: '有效',
  superseded: '已替换',
  stale: '已过期',
}
async function init() {
  form.value = await s.api('/settings')
  baseline.value = JSON.stringify(form.value)
  s.dirty = false
  await stats()
}
onMounted(() => s.run('读取设置', init))
function settingsPayload(settings: Settings) {
  const { generation_configured, summary_configured, feedback_configured, warning, debug_detail, ...fields } = settings
  return {
    ...fields,
    generation_api_key: apiKeys.value.generation,
    summary_api_key: apiKeys.value.summary,
    feedback_api_key: apiKeys.value.feedback,
  }
}
async function save() {
  if (!form.value) return
  await s.run('保存设置', async () => {
    const cfg = await s.api<Settings>('/settings', 'PUT', settingsPayload(form.value!))
    await s.refresh()
    apiKeys.value = { generation: '', summary: '', feedback: '' }
    await init()
    if (cfg.debug_detail) debugDetail.value = cfg.debug_detail
    if (cfg.warning) ElMessage.warning(cfg.warning)
    else ElMessage.success('设置已保存')
  })
}
const generationCapabilities = ref<Record<string, boolean>>({})
watch(
  () => [form.value?.generation_protocol, form.value?.generation_model, form.value?.generation_base_url, apiKeys.value.generation],
  () => {
    generationCapabilities.value = {}
  },
)
const tests = ref<Record<string, string>>({})
async function probe(use: ModelUse) {
  if (!form.value) return
  await s.run('测试连接', async () => {
    const fields = settingsPayload(form.value!)
    const input = Object.fromEntries(Object.entries(fields).filter(([key]) =>
      key.startsWith(use + '_') || (use === 'embedding' && key === 'ollama_base_url'),
    ))
    tests.value[use] = '测试中…'
    const start = performance.now()
    try {
      const r = await s.api<{
        model: string
        latency_ms: number
        dimension: number | null
        capabilities: Record<string, boolean>
      }>('/settings/test/' + use, 'POST', input)
      if (use === 'generation') generationCapabilities.value = r.capabilities
      tests.value[use] =
        r.model +
        ' · 成功 · ' +
        r.latency_ms +
        ' ms' +
        (r.dimension ? ' · ' + r.dimension + ' 维' : '')
    } catch (e) {
      tests.value[use] =
        fields[`${use}_model`] +
        ' · 失败 · ' +
        Math.round(performance.now() - start) +
        ' ms · ' +
        (e as Error).message
      throw e
    }
  })
}
</script>
<template>
  <div class="page-heading">
    <div><h1>工作室设置</h1></div>
  </div>
  <div class="view-tabs">
    <button
      v-for="(title, k) in {
        models: '模型与 API',
        sampling: '生成参数',
        rag: 'RAG 参数',
        summary: '自动总结',
        storage: '上下文与存储',
      }"
      :key="k"
      :class="{ active: tab === k }"
      :disabled="!!s.busy"
      @click="tab = k"
    >
      {{ title }}
    </button>
  </div>
  <RagSettings v-if="tab === 'rag'" />
  <form v-else-if="form" @submit.prevent="save">
    <div v-if="tab === 'models'" class="settings-grid">
      <section v-for="(connection, use) in textUses" :key="use" class="panel">
        <div class="panel-head">
          <h2>{{ connection.title }}</h2>
          <span v-if="connection.description" class="folio">{{ connection.description }}</span>
        </div>
        <label>
          API 协议
          <el-select v-model="form[`${use}_protocol`]">
            <el-option label="Chat Completions" value="chat_completions" />
            <el-option label="GenerateContent" value="generate_content" />
          </el-select>
        </label>
        <label>
          API Key · {{ form[`${use}_configured`] ? '已配置' : '未配置' }}
          <el-input v-model="apiKeys[use]" type="password" autocomplete="new-password"
            placeholder="输入新密钥，留空保留原值" />
        </label>
        <label>模型名称<el-input v-model="form[`${use}_model`]" maxlength="200" /></label>
        <label>
          Base URL
          <el-input v-model="form[`${use}_base_url`]"
            :placeholder="form[`${use}_protocol`] === 'chat_completions' ? '填写服务的 API 根地址，通常含 /v1' : '填写服务的根地址'" />
        </label>
        <label v-if="use !== 'summary' && form[`${use}_protocol`] === 'chat_completions'">
          输出上限参数
          <el-select v-model="form[`${use}_chat_token_limit`]">
            <el-option label="max_tokens" value="max_tokens" />
            <el-option label="max_completion_tokens" value="max_completion_tokens" />
          </el-select>
        </label>
        <template v-if="use === 'feedback'">
          <label>
            总 Token 预算
            <el-input-number v-model="form.feedback_token_budget" :min="500" :max="500000" :precision="0" />
          </label>
          <label>
            输出预留 Token
            <el-input-number v-model="form.feedback_max_output_tokens" :min="1" :max="65536" :precision="0" />
          </label>
        </template>
        <el-button :disabled="!!s.busy" @click="probe(use)">测试连接</el-button>
        <small>{{ tests[use] || '未测试' }}</small>
      </section>
      <section class="panel">
        <h2>本地 Embedding</h2>
        <label
          >Provider<el-select v-model="form.embedding_provider"
            ><el-option label="Ollama" value="ollama" /><el-option
              label="Sentence Transformers"
              value="sentence_transformer" /></el-select
        ></label>
        <label v-if="form.embedding_provider === 'ollama'"
          >Ollama Base URL<el-input v-model="form.ollama_base_url"
        /></label>
        <label>模型名称或本地模型目录<el-input v-model="form.embedding_model" /></label
        ><label v-if="form.embedding_provider !== 'ollama'"
          >推理设备<el-select v-model="form.embedding_device"
            ><el-option label="CPU" value="cpu" /><el-option label="CUDA" value="cuda" /></el-select
        ></label>
        <el-button :disabled="!!s.busy" @click="probe('embedding')">测试连接</el-button
        ><small>{{ tests.embedding || '未测试' }}</small>
      </section>
    </div>
    <div v-else-if="tab === 'sampling'" class="settings-grid">
      <section class="panel">
        <h2>正文生成与重写</h2>
        <label
          >Temperature<el-input-number
            v-model="form.generation_temperature"
            :step="0.05" :precision="2"
            :disabled="generationCapabilities.temperature === false"
            :min="0"
            :max="2"
        /></label>
        <label
          >Top P<el-input-number
            v-model="form.generation_top_p"
            :disabled="generationCapabilities.top_p === false"
            :min="0"
            :max="1"
        /></label>
        <label v-if="form.generation_protocol === 'generate_content'"
          >Generation Top-K<el-input-number
            v-model="form.generation_top_k"
            :disabled="generationCapabilities.top_k === false"
            :min="1"
            :precision="0"
        /></label>
        <label>Max Output Tokens<el-input-number v-model="form.generation_max_output_tokens" :min="1" :max="65536" :precision="0" /></label>
        <p class="hint">采样参数留空使用模型默认值。GenerateContent 可在测试连接时读取模型公布的采样能力。</p>
      </section>
      <section class="panel">
        <h2>剧情总结</h2>
        <label
          >Temperature<el-input-number
            v-model="form.summary_temperature"
            :step="0.05" :precision="2"
            :min="0"
            :max="2"
        /></label>
        <label
          >Top P<el-input-number
            v-model="form.summary_top_p"
            :min="0.000001"
            :max="1"
        /></label>
        <p class="hint">采样参数留空使用模型默认值。</p>
      </section>
    </div>
    <div v-else-if="tab === 'storage'" class="settings-grid">
      <section class="panel">
        <label
          >最近剧情轮数<el-input-number v-model="form.recent_turns" :min="0" :max="100"
        /></label>
        <h2>上下文与存储</h2>
        <label class="switch-line">
          限制手动设定引用轮次
          <el-switch v-model="form.restrict_manual_settings_by_turn" />
        </label>
        <p class="hint">关闭后，手动勾选的设定可用于重新生成较早的轮次。旧时间线中已失效的文件仍需在记忆页核对并保存。</p>
        <label
          >输入 Token 预算<el-input-number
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
        <label>
          总结输入 Token 预算
          <el-input-number
            v-model="form.summary_input_budget"
            :min="500"
            :max="500000"
            :step="500"
            :precision="0"
          />
        </label>
        <p class="hint">
          已总结至第 {{ progress?.covered_through_sequence || 0 }} 轮，当前有
          {{ progress?.pending || 0 }} 轮待总结。
        </p>
        <p v-if="progress?.auto_running" class="hint" role="status">正在生成自动总结草稿…</p>
        <p v-else-if="progress?.auto_warning" class="hint summary-warning" role="status">
          {{ progress.auto_warning }}
          <el-button
            v-if="progress.auto_debug_detail"
            link
            @click="debugDetail = progress.auto_debug_detail"
            >查看错误详情</el-button
          >
        </p>
        <template v-if="progress?.pending_input">
          <p class="hint">
            待总结正文共 {{ progress.pending_input.source_text_characters }} 字符，完整请求本地估算
            {{ progress.pending_input.estimated_input_tokens }} /
            {{ progress.pending_input.input_budget }} Token（已保存预算）。
          </p>
          <p v-if="!progress.next_batch" class="hint summary-warning">
            第 {{ progress.pending_input.start_sequence }} 轮的完整输入已超预算。请提高并保存总结输入预算。
          </p>
          <p v-else-if="progress.next_batch.turn_count < progress.pending" class="hint summary-warning">
            待总结内容超过预算，本次将处理第 {{ progress.next_batch.start_sequence }}–{{
              progress.next_batch.end_sequence
            }} 轮（{{ progress.next_batch.source_text_characters }} 字符，预计
            {{ progress.next_batch.estimated_input_tokens }} Token）。
          </p>
        </template>
        <el-button
          :disabled="!progress?.next_batch || !!s.busy"
          @click="runSummary()"
          >立即总结</el-button
        >
      </section>
      <section class="panel">
        <h2>总结历史</h2>
        <p v-if="!summaries.length" class="mini-empty">尚无总结草稿</p>
        <details v-for="c in summaries" :key="c.id" :open="c.id === openedSummary">
          <summary>
            第 {{ c.start_sequence }}–{{ c.covered_through_sequence }} 轮 ·
            {{ summaryStates[c.status] || c.status }}
          </summary>
          <small>{{ fmtDate(c.created_at) }}</small>
          <template v-if="c.input_report">
            <p class="hint">
              {{ c.input_report.model_name }} · 正文 {{ c.input_report.source_text_characters }} 字符
              · 完整请求本地估算 {{ c.input_report.estimated_input_tokens }} /
              {{ c.input_report.input_budget }} Token（本次预算）
            </p>
            <p class="hint">
              API 用量（Token） · 输入 {{ c.input_report.prompt_tokens ?? '未返回' }} · 输出
              {{ c.input_report.completion_tokens ?? '未返回' }} · 合计
              {{ c.input_report.total_tokens ?? '未返回' }}
              <template v-if="c.input_report.reasoning_tokens != null">
                · 其中推理 {{ c.input_report.reasoning_tokens }}
              </template>
            </p>
            <p
              v-if="(c.input_report.prompt_tokens ?? 0) > c.input_report.input_budget"
              class="hint summary-warning"
            >
              API 实际输入超过本次预算。
            </p>
          </template>
          <p v-else class="hint">这条历史总结没有 Token 记录。</p>
          <pre>{{ c.summary_content || '本次没有新增记忆' }}</pre>
          <router-link v-if="c.draft_file" :to="{ path: '/memory', query: { file: c.draft_file } }"
            >打开草稿编辑器</router-link
          >
          <div v-if="c.status === 'valid'">
            <p class="hint">重新总结使用原有轮次。成功后，旧版及其关联的正式记忆会退出当前上下文与检索。</p>
            <el-button :disabled="!!s.busy" @click="runSummary(c)">重新总结</el-button>
          </div>
        </details>
      </section>
    </div>
    <div class="savebar">
      <el-button type="primary" native-type="submit" :disabled="!!s.busy">保存设置</el-button>
    </div>
  </form>
</template>

<style scoped>
.summary-warning {
  color: #835314;
}
</style>
