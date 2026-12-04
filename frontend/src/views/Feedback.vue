<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElButton, ElSwitch } from 'element-plus'
import FeedbackDiff from './FeedbackDiff.vue'
import {
  diffStatus,
  type Analysis,
  type AnalysisInfo,
  type ConstraintState,
  type ConstraintVersion,
  type ConstraintVersionInfo,
  type FeedbackTurn,
  type Preview,
} from '../feedback'
import { fmtDate, num, stateName, useStudio } from '../lib'

const store = useStudio()
const turns = ref<FeedbackTurn[]>([])
const picked = ref<string[]>([])
const preview = ref<Preview>()
const previewLoading = ref(false)
const previewError = ref('')
const inputOpen = ref(false)
const enabled = ref<boolean>()
const authorNote = ref('')
const analyses = ref<AnalysisInfo[]>([])
const opened = ref<Analysis>()
const archiveOpen = ref(false)
const current = ref<ConstraintVersion | null>(null)
const versions = ref<ConstraintVersionInfo[]>([])
const viewedVersion = ref<ConstraintVersion>()
const legacyAvailable = ref(false)
const draft = ref('')
const editorBase = ref<ConstraintVersion | null>(null)
const dirty = computed(() => draft.value !== (editorBase.value?.markdown ?? ''))
const draftStale = computed(() => editorBase.value?.id !== current.value?.id)
const constraintsLoaded = ref(false)
const statusLabel = {
  pending: '待确认',
  confirmed: '已确认',
  rejected: '已拒绝',
  no_change: '保持原文',
  failed: '失败',
  legacy: '旧版分析',
}
const versionSource = {
  manual: '手动保存',
  learning: '确认学习',
  legacy_import: '确认旧经验初稿',
  restore: '恢复版本',
}
let previewRequest = 0
let noteTimer: ReturnType<typeof setTimeout>

function useCurrent() {
  editorBase.value = current.value
  draft.value = current.value?.markdown ?? ''
}

async function loadConstraints() {
  const [state, history] = await Promise.all([
    store.api<ConstraintState>('/feedback/constraints'),
    store.api<ConstraintVersionInfo[]>('/feedback/constraints/versions'),
  ])
  const keepDraft = dirty.value
  current.value = state.current
  versions.value = history
  legacyAvailable.value = state.legacy_available
  constraintsLoaded.value = true
  if (!keepDraft) useCurrent()
}

async function loadHistory() {
  analyses.value = await store.api<AnalysisInfo[]>('/feedback/analyses')
}

async function load() {
  const [settings, rounds] = await Promise.all([
    store.api<{ enabled: boolean }>('/feedback/settings'),
    store.api<FeedbackTurn[]>('/feedback/turns'),
    loadHistory(),
    loadConstraints(),
  ])
  enabled.value = settings.enabled
  turns.value = rounds
  picked.value = picked.value.filter((id) => rounds.some((turn) => turn.turn_id === id))
  await refreshPreview()
}

onMounted(() => store.run('加载写作反馈', load))
onBeforeUnmount(() => {
  clearTimeout(noteTimer)
  ++previewRequest
})

async function refreshPreview() {
  clearTimeout(noteTimer)
  const id = ++previewRequest
  preview.value = undefined
  previewError.value = ''
  inputOpen.value = false
  previewLoading.value = picked.value.length > 0
  if (!previewLoading.value) return
  try {
    const result = await store.api<Preview>('/feedback/preview', 'POST', {
      turn_ids: picked.value,
      author_note: authorNote.value,
    })
    if (id === previewRequest) preview.value = result
  } catch (error) {
    if (id === previewRequest) {
      previewError.value = error instanceof Error ? error.message : '预览失败'
    }
  } finally {
    if (id === previewRequest) previewLoading.value = false
  }
}

function changeNote(value: string) {
  authorNote.value = value
  ++previewRequest
  preview.value = undefined
  previewLoading.value = picked.value.length > 0
  clearTimeout(noteTimer)
  noteTimer = setTimeout(() => void refreshPreview(), 250)
}

function selectTurn(id: string, on: boolean) {
  picked.value = on ? [...picked.value, id] : picked.value.filter((item) => item !== id)
  void refreshPreview()
}

async function setEnabled(value: boolean) {
  await store.run('保存写作反馈设置', async () => {
    const settings = await store.api<{ enabled: boolean }>('/feedback/settings', 'PUT', {
      enabled: value,
    })
    enabled.value = settings.enabled
    await refreshPreview()
  })
}

async function showResult(result: Analysis) {
  opened.value = result
  archiveOpen.value = false
  await nextTick()
  document.getElementById('feedback-result')?.scrollIntoView?.({ block: 'start' })
}

async function analyze() {
  const confirmed = preview.value
  if (!confirmed || confirmed.blocked_reason || previewLoading.value) return
  await store.run('正在分析写作修改', async () => {
    try {
      const result = await store.api<Analysis>('/feedback/analyses', 'POST', {
        turn_ids: confirmed.turns.map((turn) => turn.turn_id),
        fingerprint: confirmed.fingerprint,
        author_note: confirmed.author_note,
      })
      await showResult(result)
    } catch (error) {
      preview.value = undefined
      previewError.value = '请刷新轮次和预览后再试。'
      await loadHistory()
      throw error
    }
    await load()
  })
}

function openAnalysis(id: string) {
  void store.run('打开分析记录', async () => {
    await showResult(await store.api<Analysis>(`/feedback/analyses/${id}`))
  })
}

function saveDocument() {
  void store.run('保存写作约束', async () => {
    current.value = await store.api<ConstraintVersion>('/feedback/constraints', 'PUT', {
      base_version_id: editorBase.value?.id ?? null,
      markdown: draft.value,
    })
    useCurrent()
    await loadConstraints()
    await refreshPreview()
  })
}

function viewVersion(id: string) {
  void store.run('查看约束版本', async () => {
    viewedVersion.value = await store.api<ConstraintVersion>(`/feedback/constraints/versions/${id}`)
    await nextTick()
    document.getElementById('constraint-history')?.scrollIntoView?.({ block: 'nearest' })
  })
}

function restoreVersion() {
  const target = viewedVersion.value
  if (!target || !window.confirm(`将 V${target.version} 的内容保存为新的生效版本？`)) return
  void store.run('恢复约束版本', async () => {
    current.value = await store.api<ConstraintVersion>(
      `/feedback/constraints/versions/${target.id}/restore`,
      'POST',
      {
        base_version_id: current.value?.id ?? null,
      },
    )
    useCurrent()
    viewedVersion.value = undefined
    await loadConstraints()
    await refreshPreview()
  })
}

function importLegacy() {
  void store.run('整理旧经验初稿', async () => {
    await showResult(await store.api<Analysis>('/feedback/constraints/import-legacy', 'POST'))
    await Promise.all([loadConstraints(), loadHistory()])
  })
}

function review(decision: 'confirm' | 'reject') {
  if (!opened.value) return
  const id = opened.value.id
  void store.run(decision === 'confirm' ? '确认约束更新' : '拒绝约束更新', async () => {
    opened.value = await store.api<Analysis>(`/feedback/analyses/${id}/review`, 'POST', {
      decision,
    })
    await Promise.all([loadConstraints(), loadHistory()])
    if (decision === 'confirm') await refreshPreview()
  })
}

function prettyResponse(raw: string) {
  try {
    return JSON.stringify(JSON.parse(raw), null, 2)
  } catch {
    return raw
  }
}
</script>

<template>
  <div class="feedback">
    <header class="page-heading">
      <h1>写作反馈</h1>
      <div class="actions">
        <router-link
          :to="{ path: '/memory', query: { group: 'prompts', file: 'prompts/feedback_update.md' } }"
        >
          编辑反馈提示词
        </router-link>
        <el-switch
          v-if="enabled !== undefined"
          :model-value="enabled"
          :disabled="!!store.busy"
          aria-label="启用当前作品的学习分析"
          active-text="分析已启用"
          inactive-text="分析已关闭"
          @update:model-value="setEnabled($event === true)"
        />
        <el-button :disabled="!!store.busy" @click="store.run('刷新写作反馈', load)"
          >刷新</el-button
        >
      </div>
    </header>

    <section class="panel">
      <div class="panel-head">
        <h2>当前写作约束</h2>
        <span v-if="current">生效版本 V{{ current.version }}</span>
        <span v-else-if="constraintsLoaded" class="hint">尚无生效版本</span>
      </div>
      <label for="constraint-markdown">约束文档（Markdown）</label>
      <textarea
        id="constraint-markdown"
        v-model="draft"
        rows="10"
        maxlength="100000"
        :disabled="!constraintsLoaded || !!store.busy"
        spellcheck="false"
      ></textarea>
      <p v-if="draftStale" role="status">
        生效版本已变更。请先保留需要的草稿内容，再加载现行版本。
      </p>
      <div class="actions">
        <el-button
          type="primary"
          :disabled="!!store.busy || !dirty || draftStale"
          @click="saveDocument"
        >
          保存为生效版本
        </el-button>
        <el-button v-if="dirty" :disabled="!!store.busy" @click="useCurrent"
          >放弃编辑并加载现行版本</el-button
        >
        <el-button v-if="legacyAvailable" :disabled="!!store.busy" @click="importLegacy"
          >整理已确认的旧经验为初稿</el-button
        >
      </div>
      <details
        id="constraint-history"
        v-if="versions.length"
        :open="!!viewedVersion"
        class="version-history"
      >
        <summary>查看约束版本历史</summary>
        <ul class="analysis-list">
          <li v-for="version in versions" :key="version.id">
            <button
              type="button"
              class="text-button"
              :disabled="!!store.busy"
              @click="viewVersion(version.id)"
            >
              V{{ version.version }} · {{ versionSource[version.source] }} ·
              {{ fmtDate(version.created_at) }}
              {{ version.active ? ' · 生效中' : '' }}
            </button>
          </li>
        </ul>
        <div v-if="viewedVersion">
          <h3>V{{ viewedVersion.version }} 文档</h3>
          <pre v-if="viewedVersion.markdown">{{ viewedVersion.markdown }}</pre>
          <p v-else class="hint">空文档</p>
          <el-button
            v-if="viewedVersion.id !== current?.id"
            :disabled="!!store.busy || dirty"
            @click="restoreVersion"
            >恢复此版本</el-button
          >
        </div>
      </details>
    </section>

    <section class="panel">
      <h2>选择轮次</h2>
      <p v-if="!turns.length" class="hint">当前还没有已保存的正文轮次。</p>
      <div v-else class="turns">
        <label v-for="turn in turns" :key="turn.turn_id" class="turn-choice">
          <input
            type="checkbox"
            :checked="picked.includes(turn.turn_id)"
            :disabled="!!store.busy"
            @change="selectTurn(turn.turn_id, ($event.target as HTMLInputElement).checked)"
          />
          <div>
            <strong>第 {{ num(turn.sequence) }} 轮 · {{ stateName[turn.turn_status] }}</strong>
            <span> · {{ diffStatus[turn.status] }}</span>
            <span v-if="turn.analyzed"> · 已分析</span>
            <small
              >AI 基准 {{ turn.source ? 'V' + turn.source.version : '无' }} · 当前选中
              {{ turn.target ? 'V' + turn.target.version : '无' }}</small
            >
            <small class="outline">{{ turn.outline }}</small>
          </div>
        </label>
      </div>
      <label for="author-note">作者补充说明（可选）</label>
      <textarea
        id="author-note"
        rows="3"
        maxlength="2000"
        :disabled="!!store.busy"
        :value="authorNote"
        placeholder="例如，这里主要是为了避免人物提前知道自己尚未识别的信息。"
        @input="changeNote(($event.target as HTMLTextAreaElement).value)"
      ></textarea>
    </section>

    <section class="panel">
      <div class="panel-head">
        <h2>差异预览</h2>
        <el-button
          type="primary"
          :loading="store.busy === '正在分析写作修改'"
          :disabled="!!store.busy || previewLoading || !preview || !!preview.blocked_reason"
          @click="analyze"
          >开始分析</el-button
        >
      </div>
      <p v-if="previewLoading" role="status">正在计算差异…</p>
      <p v-else-if="previewError" role="alert">{{ previewError }}</p>
      <p v-else-if="!preview" class="hint">请勾选要预览的轮次。</p>
      <template v-if="preview">
        <p>
          已选 {{ preview.selected_turns }} 轮，{{ preview.changed_turns }} 轮有修改 · 新增
          {{ preview.insert }} · 删除 {{ preview.delete }} · 替换 {{ preview.replace }} ·
          {{ preview.diff_characters }} 差异字符
        </p>
        <p>
          预计输入 {{ preview.estimated_input_tokens }} Token，输出预留
          {{ preview.reserved_output_tokens }} Token，总预算 {{ preview.token_budget }} Token。
          <template v-if="preview.model_name"> · {{ preview.model_name }}</template>
        </p>
        <p v-if="preview.blocked_reason" role="status" class="hint">{{ preview.blocked_reason }}</p>
        <details @toggle="inputOpen = ($event.target as HTMLDetailsElement).open">
          <summary>查看将发送的修改资料</summary>
          <p class="hint">请求包含现行约束、本次修改及作者说明。替换片段保留改动和邻近文字。</p>
          <pre v-if="inputOpen">{{ JSON.stringify(preview.analysis_input, null, 2) }}</pre>
        </details>
        <FeedbackDiff
          v-for="turn in preview.turns"
          :key="turn.turn_id + turn.target?.id"
          :turn="turn"
          anchor-prefix="preview-"
        />
      </template>
    </section>

    <section id="feedback-result" v-if="opened" class="panel">
      <h2>{{ opened.source === 'legacy_import' ? '旧经验初稿' : '学习结果' }}</h2>
      <p>
        {{ statusLabel[opened.status] }} · {{ fmtDate(opened.created_at) }}
        <template v-if="opened.model_name"> · {{ opened.model_name }}</template>
        <template v-if="opened.usage">
          · 输入 {{ opened.usage.prompt_tokens ?? '未知' }} / 输出
          {{ opened.usage.completion_tokens ?? '未知' }} Token
        </template>
      </p>
      <div class="actions" v-if="opened.base_version_id || opened.constraint_version_id">
        <el-button
          v-if="opened.base_version_id"
          link
          :disabled="!!store.busy"
          @click="viewVersion(opened.base_version_id)"
        >
          查看分析基线
        </el-button>
        <el-button
          v-if="opened.constraint_version_id"
          link
          :disabled="!!store.busy"
          @click="viewVersion(opened.constraint_version_id)"
        >
          查看对应约束版本
        </el-button>
      </div>
      <p v-if="opened.error" role="alert">{{ opened.error }}</p>
      <p v-if="opened.author_note" class="prose">作者说明 · {{ opened.author_note }}</p>
      <template v-if="opened.source === 'legacy' && opened.archived_report">
        <h3>反思总结</h3>
        <router-link
          v-if="opened.summary_file"
          :to="{
            path: '/memory',
            query: { group: 'memory/reflections', file: opened.summary_file },
          }"
        >
          编辑总结文件
        </router-link>
        <p class="prose">{{ opened.summary_text ?? opened.archived_report.analysis_summary }}</p>
      </template>
      <p v-if="opened.source === 'legacy_import'">从已确认的旧经验整理而来，请整体审核。</p>
      <template v-if="opened.proposed_markdown !== null">
        <details :open="!!opened.document_diff">
          <summary>新旧文档 Diff</summary>
          <pre v-if="opened.document_diff" class="document-diff"><span
            v-for="(line, index) in opened.document_diff.split('\n')" :key="index"
            :class="{ added: line.startsWith('+'), removed: line.startsWith('-') }"
          >{{ line }}{{ '\n' }}</span></pre>
          <p v-else class="hint">文档没有变化。</p>
        </details>
        <details>
          <summary>查看完整 Markdown</summary>
          <pre>{{ opened.proposed_markdown }}</pre>
        </details>
        <div v-if="opened.status === 'pending'" class="actions review-actions">
          <p v-if="opened.stale || opened.base_version_id !== (current?.id ?? null)" role="status">
            生效版本已变更。请重新分析后再确认。
          </p>
          <el-button
            type="primary"
            :disabled="
              !!store.busy || opened.stale || opened.base_version_id !== (current?.id ?? null)
            "
            @click="review('confirm')"
            >确认整份更新</el-button
          >
          <el-button :disabled="!!store.busy" @click="review('reject')">拒绝更新</el-button>
        </div>
      </template>
      <details v-if="opened.archived_report">
        <summary>历史分析报告</summary>
        <pre>{{ JSON.stringify(opened.archived_report, null, 2) }}</pre>
      </details>
      <details
        v-if="opened.raw_response !== null && opened.raw_response !== opened.proposed_markdown"
      >
        <summary>模型原始响应</summary>
        <pre>{{
          opened.archived_report ? prettyResponse(opened.raw_response) : opened.raw_response
        }}</pre>
      </details>
      <details
        v-if="opened.diff_data.turns?.length"
        :open="archiveOpen"
        @toggle="archiveOpen = ($event.target as HTMLDetailsElement).open"
      >
        <summary>本次分析的原始差异与版本</summary>
        <template v-if="archiveOpen">
          <FeedbackDiff
            v-for="turn in opened.diff_data.turns"
            :key="opened.id + turn.turn_id"
            :turn="turn"
            anchor-prefix="archived-"
          />
        </template>
      </details>
    </section>

    <section class="panel">
      <h2>学习历史</h2>
      <p v-if="!analyses.length" class="hint">当前还没有分析记录。</p>
      <ul v-else class="analysis-list">
        <li v-for="item in analyses" :key="item.id">
          <button
            type="button"
            class="text-button"
            :disabled="!!store.busy"
            @click="openAnalysis(item.id)"
          >
            {{ fmtDate(item.created_at) }} ·
            {{
              item.source === 'legacy_import'
                ? '旧经验初稿'
                : '第 ' + item.selection.map((turn) => num(turn.sequence)).join('、') + ' 轮'
            }}
            · {{ statusLabel[item.status] }}
          </button>
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.feedback {
  display: grid;
  gap: 16px;
}
.feedback h1,
.feedback h2,
.feedback h3 {
  margin-bottom: 8px;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.actions .el-button + .el-button {
  margin-left: 0;
}
.turns {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
  gap: 8px;
}
.panel label.turn-choice {
  display: flex;
  align-items: start;
  gap: 10px;
  border: 1px solid #ded8cd;
  border-radius: 8px;
  padding: 12px;
  margin: 0;
}
.turn-choice small {
  display: block;
  margin-top: 4px;
}
.outline,
.prose,
pre {
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.analysis-list {
  max-height: 190px;
  overflow: auto;
}
.text-button {
  background: transparent;
  border: none;
  color: inherit;
  padding: 4px;
  font: inherit;
  text-decoration: underline;
}

textarea {
  width: 100%;
  padding: 10px;
  margin: 6px 0 10px;
  border: 1px solid var(--line, #ded8cd);
  border-radius: 6px;
  color: inherit;
  background: var(--paper, white);
  font: inherit;
  resize: vertical;
}
#constraint-markdown,
.document-diff {
  font-family: monospace;
}
.version-history,
.review-actions,
#feedback-result details {
  margin-top: 12px;
}
.document-diff .added {
  background: #e5f5eb;
  color: #155638;
}
.document-diff .removed {
  background: #fff0ee;
  color: #771e1e;
}
</style>
