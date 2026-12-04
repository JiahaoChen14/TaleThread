<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElButton, ElInput, ElSelect, ElOption, ElDialog, ElTree, ElIcon, ElMessage } from 'element-plus'
import { EditPen, MagicStick, Notebook, Plus, Reading, Tickets } from '@element-plus/icons-vue'
import { count, fmtDate, groups, kindName, num, useStudio, type Detail, type Turn } from '../lib'
import CharacterState from './CharacterState.vue'
import Inventory from './Inventory.vue'
import ManuscriptPreview from './ManuscriptPreview.vue'
const attributeDirty = ref(false)
const inventoryDirty = ref(false)
const s = useStudio(),
  route = useRoute()
const turn = ref<Detail>(),
  outline = ref(''),
  body = ref(''),
  revision = ref(''),
  tab = ref('text'),
  err = ref('')
const selected = computed(() =>
  turn.value?.versions.find((v) => v.id === turn.value?.selected_generation_id),
)
const snapshot = computed<Record<string, string>>(() =>
  JSON.parse(selected.value?.context_snapshot || '{}'),
)
const report = computed(() => selected.value?.context_report)
const unlocked = computed(() => turn.value?.status !== 'archived' && !s.busy)
const remembered = computed(() =>
  ['世界观', '相关设定与状态', '最近剧情', '检索记忆'].filter((k) => snapshot.value[k]),
)
const next = ref(1)
const manuscriptOpen = ref(false)
type Setting = { path: string; reason: string }
const inventorySource = 'virtual:inventory'
const settings = ref<Setting[]>([])
const settingSequence = ref(1)
const pickerOpen = ref(false)
const checkedFiles = ref<string[]>([])
const attached = ref<string[]>([])
type GenerationPrompt = { path: string; selected: boolean }
const promptDialog = ref(false)
const availablePrompts = ref<GenerationPrompt[]>([])
const checkedPrompts = ref<string[]>([])
const promptFiles = ref<string[] | null>(null)

async function openPrompts() {
  await action('读取提示词文件', async () => {
    availablePrompts.value = await s.api<GenerationPrompt[]>('/generation-prompts')
    checkedPrompts.value = availablePrompts.value
      .filter(({ path, selected }) => promptFiles.value?.includes(path) ?? selected)
      .map(({ path }) => path)
    promptDialog.value = true
  })
}

function applyPrompts() {
  promptFiles.value = availablePrompts.value.map(({ path }) => path)
    .filter(path => checkedPrompts.value.includes(path))
  promptDialog.value = false
}

type SettingNode = { path: string; label: string; selectable?: boolean; reason?: string; children: SettingNode[] }
const directoryTree = computed(() => {
  const root: SettingNode = { path: '', label: '', children: [] }
  const nodes = new Map<string, SettingNode>()
  for (const file of settings.value) {
    const group = Object.keys(groups).find(key => file.path.startsWith(key + '/'))
    if (!group) continue
    const parts = [group, ...file.path.slice(group.length + 1).split('/')]
    let parent = root
    for (const part of parts) {
      const path = parent.path ? parent.path + '/' + part : part
      let node = nodes.get(path)
      if (!node) {
        node = { path, label: path === group ? groups[group]! : part, children: [] }
        nodes.set(path, node)
        parent.children.push(node)
      }
      parent = node
    }
    parent.selectable = true
    parent.reason = file.reason
  }
  root.children.push({ path: 'dynamic-state', label: '动态状态', children: [
    { path: inventorySource, label: '主角物品清单', selectable: true, children: [] },
  ] })
  return root.children
})
async function openPicker() {
  await action('读取设定文件', async () => {
    const query = turn.value ? '?turn_id=' + encodeURIComponent(turn.value.id) : ''
    const result = await s.api<{ sequence: number; files: Setting[] }>('/setting-files' + query)
    settingSequence.value = result.sequence
    settings.value = result.files
    const available = new Set(result.files.filter(file => !file.reason).map(file => file.path))
    checkedFiles.value = attached.value.filter(path => path === inventorySource || available.has(path))
    pickerOpen.value = true
  })
}
watch(
  [outline, body, revision, attributeDirty, inventoryDirty],
  () => {
    s.dirty =
      outline.value !== (turn.value?.outline || '') ||
      body.value !== (selected.value?.output_text || '') ||
      !!revision.value || attributeDirty.value || inventoryDirty.value
  },
  { flush: 'sync' },
)
function show(d: Detail) {
  pickerOpen.value = false
  attributeDirty.value = false
  inventoryDirty.value = false
  turn.value = d
  outline.value = d.outline
  body.value = selected.value?.output_text || ''
  revision.value = ''
  s.dirty = false
  if (d.warning) ElMessage.warning(d.warning)
}
async function action(label: string, job: () => Promise<void>) {
  err.value = ''
  await s.run(label, async () => {
    try {
      await job()
    } catch (e) {
      err.value = e instanceof Error ? e.message : '请求失败'
      throw e
    }
  })
}
onMounted(async () => {
  await action('读取手稿', async () => {
    const list = await s.api<Turn[]>('/turns')
    next.value =
      Math.max(0, ...list.filter((t) => t.status === 'active').map((t) => t.sequence)) + 1
    const id = String(route.query.turn || '')
    if (id) show(await s.api<Detail>('/turns/' + encodeURIComponent(id)))
  })
})
function fresh() {
  if (!s.permitDiscard()) return
  pickerOpen.value = false
  promptDialog.value = false
  promptFiles.value = null
  attached.value = []
  attributeDirty.value = false
  inventoryDirty.value = false
  turn.value = undefined
  outline.value = ''
  body.value = ''
  revision.value = ''
  tab.value = 'text'
  err.value = ''
  s.dirty = false
}
async function generate() {
  if ((attributeDirty.value || inventoryDirty.value || body.value !== (selected.value?.output_text || '')) && !s.permitDiscard()) return
  await action('正在生成正文', async () => {
    if (!turn.value) {
      const t = await s.api<Turn>('/turns', 'POST', { outline: outline.value })
      turn.value = { ...t, versions: [], warning: '' }
    }
    show(
      await s.api<Detail>('/turns/' + turn.value.id + '/generate', 'POST', {
        outline: outline.value,
        ...(attached.value.length ? { setting_files: attached.value } : {}),
        ...(promptFiles.value !== null ? { prompt_files: promptFiles.value } : {}),
        expected_generation_id: selected.value?.id || '',
      }),
    )
    next.value = Math.max(next.value, turn.value.sequence + 1)
    tab.value = 'text'
  })
}
async function update(op: string, data: Record<string, string>, label: string) {
  if (!turn.value || (op !== 'select-version' && (attributeDirty.value || inventoryDirty.value) && !s.permitDiscard())) return
  await action(label, async () => {
    show(
      await s.api<Detail>('/turns/' + turn.value!.id + '/' + op, 'POST', {
        ...data,
        expected_generation_id: selected.value?.id || '',
      }),
    )
    tab.value = 'text'
  })
}
function switchVersion(id: string) {
  if (id !== selected.value?.id && s.permitDiscard()) update('select-version', { generation_id: id }, '切换版本')
}
</script>
<template>
  <div class="page-heading">
    <div><h1>写作台</h1></div>
    <div class="writing-actions">
      <el-button :icon="Reading" @click="manuscriptOpen = true">全文预览</el-button>
      <el-button :icon="Plus" @click="fresh" :disabled="!!s.busy">新一轮</el-button>
    </div>
  </div>
  <ManuscriptPreview v-model="manuscriptOpen" />
  <div class="writing-grid">
    <div>
      <section class="panel manuscript">
        <header class="panel-head">
          <div class="with-icon">
            <el-icon><Notebook /></el-icon>
            <h2>正文手稿</h2>
          </div>
          <span class="folio">第 {{ num(turn?.sequence || next) }} 轮</span>
        </header>
        <div class="tabs">
          <button :class="{ active: tab === 'text' }" :disabled="!!s.busy" @click="tab = 'text'">正文</button
          ><button :class="{ active: tab === 'sources' }" :disabled="!!s.busy" @click="tab = 'sources'">
            引用记忆 <small>{{ remembered.length }}</small></button
          ><button v-if="selected && turn?.status==='active'" :class="{active:tab==='attributes'}" :disabled="!!s.busy" @click="tab='attributes'">角色属性</button>
          <button v-if="selected && turn?.status==='active'" :class="{active:tab==='inventory'}" :disabled="!!s.busy" @click="tab='inventory'">角色物品</button>
          <el-select
            v-if="selected"
            aria-label="有效版本"
            :model-value="selected.id"
            @update:model-value="switchVersion"
            :disabled="!unlocked"
            size="small"
            ><el-option
              v-for="v in turn?.versions"
              :key="v.id"
              :value="v.id"
              :label="'V' + v.version + ' · ' + kindName[v.kind]"
          /></el-select>
        </div>
        <CharacterState v-if="selected && turn?.status==='active' && (tab==='attributes'||attributeDirty)" v-show="tab==='attributes'" :key="selected.id" :generation="selected.id" :sequence="turn.sequence" :snapshot="selected.context_snapshot" :loaded="(report?.snapshot_sources || report?.selected || []).flatMap(item=>item.character_id?[item.character_id]:[])" @dirty="attributeDirty=$event" />
        <Inventory v-if="selected && turn?.status==='active' && (tab==='inventory'||inventoryDirty)" v-show="tab==='inventory'" :key="'inventory-' + selected.id" :generation="selected.id" :sequence="turn.sequence" @dirty="inventoryDirty=$event" />
        <template v-if="tab === 'text'">
          <textarea
            v-if="selected"
            class="prose"
            v-model="body"
            aria-label="小说正文"
            :readonly="!unlocked"
          ></textarea>
          <div v-else class="paper-empty">
            <div class="paper-art" aria-hidden="true">
              <div class="leaf back"></div>
              <div class="leaf face"><i></i><i></i><i></i><i></i><i></i></div>
              <el-icon><EditPen /></el-icon>
            </div>
            <h3>这一页，等待落笔</h3>
            <p>写下剧情粗纲，生成这一轮的小说正文。</p>
          </div>
        </template>
        <div v-else-if="tab==='sources'" class="sources">
          <section v-if="report">
            <h3>上下文使用报告</h3>
            <p>输入预算：{{ report.token_budget }} Token</p>
            <p v-if="report.local_input_estimate != null">完整请求本地估算：{{ report.local_input_estimate }} Token</p>
            <p v-if="report.preflight_count_method === 'API'">生成前 API 计数：{{ report.preflight_token_count }} Token</p>
            <p v-else-if="report.preflight_count_method === 'estimate'">生成前按本地估算检查预算：{{ report.preflight_token_count }} Token</p>
            <p v-else>历史输入记录：{{ report.input_token_count }} Token（{{ report.token_count_method }}）</p>
            <p>生成后实际输入（usage_metadata）：{{ report.prompt_token_count ?? '未提供' }} Token</p>
            <details open><summary>各类已选内容（本地估算，不含分区标题及分隔符）</summary>
              <p v-for="(tokens, category) in report.categories" :key="category">{{ category }} · {{ tokens }}</p>
            </details>
            <details v-for="(items, label) in { 已选入: report.selected, 排除: report.excluded, 原始快照来源: report.snapshot_sources }" :key="label" v-show="items?.length">
              <summary>{{ label }}（{{ items?.length }}）</summary>
              <p v-for="(item, i) in items" :key="i">{{ item.source === inventorySource ? '主角物品清单' : item.source }}<span v-if="item.line_index"> 第 {{ item.line_index }} 行</span>
                · {{ item.category }} {{ item.memory_type }} · {{ item.reason }}
                <span v-if="item.experience_id"> · {{ item.experience_id }} V{{ item.experience_version }}</span>
                <span v-if="item.constraint_version_id"> · V{{ item.constraint_version }} · {{ item.constraint_version_id }}</span>
                <span v-if="item.estimated_tokens != null"> · 估算 {{ item.estimated_tokens }} Token</span>
                <span v-if="item.distance != null"> · Distance {{ item.distance.toFixed(4) }}</span>
              </p>
            </details>
            <p>输出 {{ report.candidates_token_count ?? '未提供' }} / {{ report.generation_max_output_tokens }} Token
              · 总计 {{ report.total_token_count ?? '未提供' }}</p>
            <p>触及输出上限：{{ report.hit_output_limit == null ? '未知' : report.hit_output_limit ? '是' : '否' }}
              · 结束原因：{{ report.finish_reason ?? '未提供' }}</p>
          </section>
          <p v-else-if="selected" class="muted">此版本没有上下文使用报告。</p>
          <template v-if="remembered.length"
            ><details v-for="key in remembered" :key="key" open>
              <summary>{{ key }}</summary>
              <pre>{{ snapshot[key] }}</pre>
            </details></template
          >
          <p v-else class="muted">本轮还没有引用记忆。</p>
          <details v-if="selected"><summary>完整上下文快照</summary>
            <template v-for="(value, key) in snapshot" :key="key"><h4>{{ key }}</h4><pre>{{ value }}</pre></template>
          </details>
        </div>
        <footer class="editor-foot">
          <span
            >{{ count(body) }} 字
            <template v-if="selected">
              · V{{ selected.version }} · {{ fmtDate(selected.created_at) }}</template
            ></span
          ><el-button
            v-if="selected"
            size="small"
            :disabled="
              !unlocked ||
              !body.trim() ||
              body === selected.output_text ||
              outline !== turn?.outline
            "
            @click="update('edit', { output_text: body }, '保存正文')"
            >保存为新版本</el-button
          >
        </footer>
      </section>
    </div>
    <aside class="tools">
      <section class="panel">
        <div class="with-icon">
          <el-icon><Tickets /></el-icon>
          <h2>剧情粗纲</h2>
        </div>
        <p class="hint">这一轮将发生什么？</p>
        <el-input
          type="textarea"
          v-model="outline"
          aria-label="剧情粗纲"
          :rows="7"
          :disabled="!unlocked"
          placeholder="写下人物、地点，以及你想发生的事件…"
        />
        <div class="field-foot">{{ count(outline) }} 字</div>
        <el-button class="wide prompt-button" :disabled="!unlocked" :aria-expanded="promptDialog" @click="openPrompts">
          选择提示词文件{{ promptFiles === null ? '' : `（${promptFiles.length}）` }}
        </el-button>
        <el-dialog v-model="promptDialog" title="选择提示词文件" width="min(32rem, 94vw)" destroy-on-close>
          <div class="prompt-list">
            <label v-for="{ path } in availablePrompts" :key="path" :title="path">
              <input v-model="checkedPrompts" type="checkbox" :value="path" />
              <span>{{ path.slice(path.lastIndexOf('/') + 1) }}</span>
            </label>
            <p v-if="!availablePrompts.length" class="muted">暂无提示词文件</p>
          </div>
          <template #footer>
            <el-button @click="promptDialog = false">取消</el-button>
            <el-button type="primary" @click="applyPrompts">应用到本轮</el-button>
          </template>
        </el-dialog>
        <el-button class="wide" :disabled="!unlocked" :aria-expanded="pickerOpen" @click="openPicker">
          选择设定文件{{ attached.length ? '（' + attached.length + '）' : '' }}
        </el-button>
        <el-dialog v-model="pickerOpen" title="选择设定文件" width="min(36rem, 94vw)" destroy-on-close>
          <p class="hint">第 {{ settingSequence }} 轮</p>
          <el-tree :data="directoryTree" node-key="path" class="setting-tree" empty-text="当前作品还没有设定文件">
            <template #default="{ data }">
              <label v-if="data.selectable" @click.stop>
                <input type="checkbox" v-model="checkedFiles" :value="data.path" :disabled="!!data.reason" />
                {{ data.label }}
                <small v-if="data.reason" class="hint">（{{ data.reason }}）</small>
              </label>
              <span v-else>{{ data.label }}</span>
            </template>
          </el-tree>
          <template #footer>
            <span>已选 {{ checkedFiles.length }} 项</span>
            <el-button @click="attached = [...checkedFiles]; pickerOpen = false">确认选择</el-button>
          </template>
        </el-dialog>
        <el-button
          class="wide gap"
          type="primary"
          :icon="EditPen"
          :disabled="!unlocked || !outline.trim()"
          :loading="s.busy === '正在生成正文'"
          @click="generate"
          >{{ selected ? '按粗纲重新生成' : '生成正文' }}</el-button
        >
      </section>
      <section class="panel">
        <div class="with-icon">
          <el-icon><MagicStick /></el-icon>
          <h2>重写要求</h2>
        </div>
        <p class="hint">按编辑框里的正文重写。手动修改的原稿也会保留为一个版本。</p>
        <el-input
          type="textarea"
          v-model="revision"
          aria-label="重写要求"
          :rows="3"
          :disabled="!selected || !unlocked"
          placeholder="例如，让对话更克制一些…"
        /><el-button
          class="wide gap"
          :disabled="
            !unlocked ||
            !selected ||
            !revision.trim() ||
            !body.trim() ||
            outline !== turn?.outline
          "
          @click="update('rewrite', { revision_prompt: revision, ...(body !== selected?.output_text ? { draft_text: body } : {}) }, '正在重写正文')"
          >重写正文</el-button
        >
      </section>
      <p v-if="err" class="error" role="alert">
        {{ err }} <router-link to="/settings">查看设置</router-link>
      </p>
    </aside>
  </div>
</template>

<style scoped>
.writing-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: .5rem; }
.writing-actions :deep(.el-button + .el-button) { margin-left: 0; }
.setting-tree { max-height: 55vh; overflow: auto; }
.setting-tree label { display: inline-flex; align-items: center; gap: .4rem; cursor: pointer; }
.setting-tree input { width: auto; }
.tools .el-button.wide { margin-left: 0; }
.prompt-button { margin-bottom: .5rem; }
.prompt-list { max-height: 52vh; overflow-y: auto; }
.prompt-list label { display: flex; align-items: baseline; gap: .5rem; padding: .35rem 0; cursor: pointer; }
.prompt-list input { width: auto; flex: none; }
.prompt-list span { overflow-wrap: anywhere; }
</style>
