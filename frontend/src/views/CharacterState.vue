<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage, ElDialog, ElTree } from 'element-plus'
import { compareFilePaths, useStudio, type Detail } from '../lib'

type Val = string | number | null
type Definition = {
  id: string
  name: string
  description: string
  sort_order: number
  enabled: boolean
}
type Profile = { id: string; name: string; path: string; archived: boolean }
type Row = {
  sequence: number
  version: number
  generation_id: string
  turn_id: string
  attribute_id: string
  before: Val
  after: Val
  operation: string
  value: Val
  status: string
  warning: string
}
type State = { values: Record<string, Val>; history: Row[] }
type Op = { operation: string; value: string | number }
const props = defineProps<{
  generation?: string
  sequence?: number
  snapshot?: string
  loaded?: string[]
}>()
const emit = defineEmits<{ dirty: [boolean] }>()
const s = useStudio(),
  defs = ref<Definition[]>([]),
  profiles = ref<Profile[]>([])
const cid = ref(''),
  aid = ref(''),
  search = ref(''),
  latest = ref(0),
  historyOpen = ref(false)
const inactive = ref(false),
  filter = ref(''),
  state = ref<State>()
const beforeRound = ref<Val>(null),
  revision = ref(''),
  versionActive = ref(false),
  saving = ref(false)
const replacement = ref(''),
  showArchived = ref(false)
const versionText = ref(''),
  versionTitle = ref(''),
  ops = ref<Op[]>([]),
  dirty = ref(false)
const editing = ref<Definition>(),
  initialEdit = ref<{ id: string; name: string; value: string }>()
const profile = computed(() => profiles.value.find((p) => p.id === cid.value))
const loadingProfiles = ref(false)
const catalogueError = ref('')
const searchTerm = computed(() => search.value.trim().replace(/\\/g, '/').toLowerCase())
const loaded = (p: Profile) =>
  props.loaded?.includes(p.id) ||
  (!props.loaded?.length && props.snapshot?.includes('[' + p.path + ']'))
const visible = computed(() =>
  profiles.value
    .filter(
      (p) =>
        (!p.archived || (!props.generation && showArchived.value)) &&
        (p.name.toLowerCase().includes(searchTerm.value) || p.path.toLowerCase().includes(searchTerm.value)),
    )
    .sort((a, b) => compareFilePaths(a.path, b.path)),
)
type PersonNode = { id: string; label: string; person?: Profile; children?: PersonNode[] }
const directory = computed(() => {
  const roots: PersonNode[] = []
  const folders = new Map<string, PersonNode[]>()
  for (const person of visible.value) {
    const parts = person.path.replace(/^memory\/characters\//, '').split('/')
    const filename = parts.pop()!
    let children = roots
    let path = ''
    for (const part of parts) {
      path += '/' + part
      let branch = folders.get(path)
      if (!branch) {
        branch = []
        folders.set(path, branch)
        children.push({ id: path, label: part, children: branch })
      }
      children = branch
    }
    const label = person.name === filename.replace(/\.[^.]+$/, '') ? filename : person.name + ' · ' + filename
    children.push({ id: person.id, label, person })
  }
  return roots
})
function choosePerson(node: PersonNode) {
  if (!node.person || node.id === cid.value || saving.value) return
  if (dirty.value && !window.confirm('放弃尚未保存的属性编辑？')) return
  mark(false)
  cid.value = node.id
}
const names = computed(() => Object.fromEntries(defs.value.map((d) => [d.id, d.name])))
const label: Record<string, string> = {
  DIRECT: '目标值',
  DELTA: '加 (+)',
  SUBTRACT: '减 (−)',
  MULTIPLY: '乘 (×)',
  DIVIDE: '除 (÷)',
  SET: '设置',
  INITIAL: '初始值',
}
const statuses: Record<string, string> = {
  active: '有效',
  inactive: '未选版本',
  archived: '归档轮次',
}
const decimal = new Intl.NumberFormat('en-US', { useGrouping: false, maximumFractionDigits: 6 })
function format(v: Val | undefined) {
  if (typeof v !== 'number') return v ?? '未配置'
  const rounded = decimal.format(v)
  return rounded === '-0' ? '0' : rounded
}
function mark(v: boolean) {
  dirty.value = v
  emit('dirty', v)
  if (!props.generation) s.dirty = v
}
async function handle(job: () => Promise<void>) {
  try {
    await job()
  } catch (e) {
    ElMessage.error(String(e))
  }
}
async function catalogue() {
  loadingProfiles.value = true
  catalogueError.value = ''
  try {
    await loadCatalogue()
  } catch (error) {
    catalogueError.value = error instanceof Error ? error.message : '无法读取人物设定'
    throw error
  } finally {
    loadingProfiles.value = false
  }
}
async function loadCatalogue() {
  const data = await s.api<{ definitions: Definition[]; profiles: Profile[]; sequence: number }>(
    '/characters',
  )
  defs.value = data.definitions
  profiles.value = data.profiles
  latest.value = data.sequence
  if (!profiles.value.some(p => p.id === cid.value && (!p.archived || showArchived.value)))
    cid.value = visible.value[0]?.id ?? ''
  if (!defs.value.some((d) => d.id === aid.value))
    aid.value = defs.value.find((d) => d.enabled)?.id ?? ''
}
let request = 0
onBeforeUnmount(() => {
  request++
})
async function reload() {
  const token = ++request
  state.value = undefined
  versionActive.value = false
  ops.value = []
  if (!cid.value) return
  if (props.generation && aid.value) {
    const result = await s.api<{
      active: boolean
      revision: string
      before: Val
      operations: Op[]
    }>('/characters/' + cid.value + '/versions/' + props.generation + '/' + aid.value)
    if (token !== request) return
    beforeRound.value = result.before
    ops.value = result.operations
    revision.value = result.revision
    versionActive.value = result.active
  } else {
    const end = await s.api<State>(
      '/characters/' + cid.value + '/history?inactive=' + inactive.value,
    )
    if (token !== request) return
    state.value = end
  }
  mark(false)
}
watch([cid, aid, inactive], () => handle(reload))
onMounted(() => handle(catalogue))
function choose(event: Event, target: 'person' | 'attribute') {
  const el = event.target as HTMLSelectElement,
    current = target === 'person' ? cid : aid
  if (dirty.value && !confirm('放弃尚未保存的属性编辑？')) {
    el.value = current.value
    return
  }
  mark(false)
  current.value = el.value
}
function closeDialog() {
  editing.value = undefined
  initialEdit.value = undefined
  mark(false)
}
function changeOperations(updated: Op[]) {
  ops.value = updated
  mark(true)
}
function editDefinition(d?: Definition) {
  editing.value = d
    ? { ...d }
    : { id: '', name: '', description: '', sort_order: defs.value.length, enabled: true }
  mark(true)
}
async function relink() {
  if (!window.confirm('确认将此人物的历史关联到所选文件？')) return
  await s.api('/characters/' + cid.value + '/relink', 'PUT', { replacement_id: replacement.value })
  replacement.value = ''
  await catalogue()
  await reload()
}
async function saveDef() {
  const d = editing.value!
  await s.api('/characters/definitions' + (d.id ? '/' + d.id : ''), d.id ? 'PUT' : 'POST', d)
  editing.value = undefined
  mark(false)
  await catalogue()
}
async function remove(d: Definition) {
  if (confirm('删除属性「' + d.name + '」？')) {
    await s.api('/characters/definitions/' + d.id, 'DELETE')
    await catalogue()
  }
}
function editInitial(d: Definition) {
  const row = state.value?.history.find((r) => !r.sequence && r.attribute_id === d.id)
  initialEdit.value = { id: d.id, name: d.name, value: String(row?.value ?? '') }
  mark(true)
}
async function saveInitial() {
  const e = initialEdit.value!
  await s.api('/characters/' + cid.value + '/initial/' + e.id, 'PUT', {
    value: e.value.trim() || null,
  })
  initialEdit.value = undefined
  await reload()
}
const previews = computed(() => {
  let before: Val = beforeRound.value
  return ops.value.map((op) => {
    const raw = String(op.value).trim()
    const numeric = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(raw)
    const v = numeric ? Number(raw) : raw
    let after: Val = before,
      warning = ''
    if (!raw || [...raw].length > 500 || /^[+-]?(nan|inf(inity)?)$/i.test(raw)) warning = '请输入有效值'
    else if (op.operation === 'DIRECT' && typeof before === 'number' && typeof v === 'number') after = before + (v - before)
    else if (op.operation === 'DIRECT' || op.operation === 'SET') after = v
    else if (typeof before !== 'number' || typeof v !== 'number') warning = '需要数值'
    else if (op.operation === 'DIVIDE' && v === 0) warning = '除数不能为零'
    else
      after =
        op.operation === 'MULTIPLY'
          ? before * v
          : op.operation === 'DIVIDE'
            ? before * (1 / v)
            : op.operation === 'SUBTRACT'
              ? before - v
              : before + v
    if (typeof after === 'number' && !Number.isFinite(after)) {
      warning = '数值溢出'
      after = before
    }
    const row = { before, after, warning }
    before = after
    return row
  })
})
function move(i: number, delta: number) {
  const item = ops.value.splice(i, 1)[0]!
  ops.value.splice(i + delta, 0, item)
  mark(true)
}
async function saveOps() {
  if (saving.value) return
  saving.value = true
  try {
    await s.api(
      '/characters/' +
        cid.value +
        '/versions/' +
        props.generation +
        '/' +
        aid.value +
        '?expected_revision=' +
        revision.value,
      'PUT',
      ops.value,
    )
    await reload()
    ElMessage.success('属性操作已保存')
  } finally {
    saving.value = false
  }
}
async function openVersion(r: Row) {
  const detail = await s.api<Detail>('/turns/' + r.turn_id)
  versionText.value = detail.versions.find((v) => v.id === r.generation_id)?.output_text ?? ''
  versionTitle.value = '第 ' + r.sequence + ' 轮 · V' + r.version
}
</script>
<template>
  <section class="panel state-panel">
    <template v-if="!generation">
      <h1>角色属性</h1>
      <h2>属性配置</h2>
      <button @click="editDefinition()">新增属性</button>
      <table>
        <tbody>
          <tr v-for="d in defs" :key="d.id">
            <td>{{ d.sort_order }}</td>
            <th>{{ d.name }}</th>
            <td>{{ d.description }}</td>
            <td>{{ d.enabled ? '启用' : '停用' }}</td>
            <td>
              <button @click="editDefinition(d)">编辑</button>
              <button @click="handle(() => remove(d))">删除</button>
            </td>
          </tr>
        </tbody>
      </table>
      <el-dialog
        :model-value="!!editing"
        title="属性配置"
        :close-on-click-modal="false"
        @close="closeDialog"
        ><form v-if="editing" @submit.prevent="handle(saveDef)">
          <label>名称<input v-model="editing.name" required /></label
          ><label>说明<input v-model="editing.description" /></label>
          <label>排序<input type="number" v-model.number="editing.sort_order" /></label
          ><label><input type="checkbox" v-model="editing.enabled" />启用</label>
          <button>保存</button>
          <button
            type="button"
            @click="closeDialog"
          >
            取消
          </button>
        </form></el-dialog
      >
      <h2>人物属性</h2></template
    >
    <label v-if="!generation"
      ><input
        type="checkbox"
        v-model="showArchived"
        @change="cid = visible[0]?.id ?? ''"
      />包含已归档人物</label
    >
    <input v-model="search" placeholder="搜索姓名或设定路径" aria-label="搜索人物" />
    <button :disabled="saving || dirty || loadingProfiles" @click="handle(catalogue)">刷新人物列表</button>
    <el-tree v-if="directory.length" :key="searchTerm" class="person-directory"
      aria-label="人物目录" :data="directory" node-key="id"
      :default-expanded-keys="[cid]" :default-expand-all="!!searchTerm" @node-click="choosePerson">
      <template #default="{ data }">
        <span :class="{ 'current-person': data.id === cid }" :title="data.person?.path">
          {{ data.label }}{{ data.person?.archived ? '（已归档）' : data.person && loaded(data.person) ? '（本轮引用）' : '' }}
        </span>
      </template>
    </el-tree>
    <p v-if="loadingProfiles">正在读取人物设定…</p>
    <p v-else-if="catalogueError" role="alert">{{ catalogueError }}</p>
    <p v-else-if="!visible.length && searchTerm">没有匹配的人物，试试文件名或子目录名。</p>
    <p v-else-if="!visible.length">当前作品「{{ s.projects.find(p => p.id === s.pid)?.name || s.pid }}」没有可选人物。请核对左侧的当前作品，或在人物设定中创建文件。</p>
    <p v-if="profile && !visible.some(p=>p.id===cid)">当前查看：{{ profile.path }}</p>
    <template v-if="cid && state && !generation">
      <section v-if="profile?.archived">
        <p>原文件已归档、被替换或移动。确认人物身份后可重新关联到尚无属性记录的设定文件。</p>
        <select v-model="replacement">
          <option value="">选择设定文件</option>
          <option v-for="p in profiles.filter((p) => !p.archived)" :value="p.id">
            {{ p.path }}
          </option>
        </select>
        <button :disabled="!replacement" @click="handle(relink)">重新关联</button>
      </section>
      <p>当前属性截至第 {{ latest }} 轮</p>
      <table>
        <thead>
          <tr>
            <th>属性</th>
            <th>初始值</th>
            <th>当前值</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="d in defs" :key="d.id">
            <th>{{ d.name }}</th>
            <td>
              {{ format(state.history.find((r) => !r.sequence && r.attribute_id === d.id)?.value) }}
            </td>
            <td>{{ format(state.values[d.id]) }}</td>
            <td>
              <button :disabled="profile?.archived" @click="editInitial(d)">修改初始值</button>
            </td>
          </tr>
        </tbody>
      </table>
      <el-dialog
        :model-value="!!initialEdit"
        title="修改初始值"
        :close-on-click-modal="false"
        @close="closeDialog"
        ><template v-if="initialEdit"
          ><p>保存后将重算整个有效时间线。留空可清除初始值。</p>
          <label>{{ initialEdit.name }} <input v-model="initialEdit.value" /></label
          ><button @click="handle(saveInitial)">保存</button>
          <button
            @click="closeDialog"
          >
            取消
          </button></template
        ></el-dialog
      >
      <p v-for="r in state.history.filter((r) => r.warning)">
        第 {{ r.sequence }} 轮 · {{ names[r.attribute_id] }} · {{ r.warning }}
      </p>
      <button @click="historyOpen = !historyOpen">变化历史</button>
      <section v-if="historyOpen">
        <select v-model="filter">
          <option value="">全部属性</option>
          <option v-for="d in defs" :value="d.id">{{ d.name }}</option>
        </select>
        <label><input v-model="inactive" type="checkbox" />包含归档和未选版本</label>
        <table>
          <thead>
            <tr>
              <th>轮次 / 版本</th>
              <th>属性</th>
              <th>变化前</th>
              <th>操作</th>
              <th>变化后</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in state.history.filter((r) => !filter || r.attribute_id === filter)">
              <td>
                <button v-if="r.sequence" @click="handle(() => openVersion(r))">
                  {{ r.sequence }} · V{{ r.version }}</button
                ><span v-else>初始</span>
              </td>
              <td>{{ names[r.attribute_id] }}</td>
              <td>{{ r.status === 'active' ? format(r.before) : '—' }}</td>
              <td>{{ label[r.operation] }} {{ format(r.value) }}</td>
              <td>{{ r.status === 'active' ? format(r.after) : '—' }}</td>
              <td>{{ r.warning || statuses[r.status] }}</td>
            </tr>
          </tbody>
        </table>
        <el-dialog :model-value="!!versionTitle" :title="versionTitle" @close="versionTitle = ''">
          <pre>{{ versionText }}</pre>
        </el-dialog>
      </section></template
    >
    <template v-if="generation && cid"
      ><fieldset :disabled="saving">
        <legend>本轮属性操作</legend>
        <select :value="aid" @change="choose($event, 'attribute')" aria-label="属性">
          <option v-for="d in defs.filter((d) => d.enabled)" :value="d.id">{{ d.name }}</option>
        </select>
        <template v-if="aid && versionActive"
          ><p>
            轮前 {{ format(beforeRound) }} → 轮后
            {{ format(previews.length ? previews[previews.length - 1]?.after : beforeRound) }}
          </p>
          <div v-for="(op, i) in ops" class="op">
            <select v-model="op.operation" @change="mark(true)">
              <option
                v-for="k in [
                  'DIRECT',
                  'DELTA',
                  'SUBTRACT',
                  'MULTIPLY',
                  'DIVIDE',
                  ...(op.operation === 'SET' ? ['SET'] : []),
                ]"
                :value="k"
                :disabled="
                  !['DIRECT', 'SET'].includes(k) && typeof previews[i]?.before !== 'number'
                "
              >
                {{ label[k] }}
              </option></select
            ><input v-model="op.value" @input="mark(true)" aria-label="操作参数" /><span>{{
              previews[i]?.warning || format(previews[i]?.after)
            }}</span>
            <button :disabled="!i" @click="move(i, -1)">↑</button
            ><button :disabled="i === ops.length - 1" @click="move(i, 1)">↓</button
            ><button
              @click="changeOperations(ops.filter((_, index) => i !== index))"
            >
              删除
            </button>
          </div>
          <button
            @click="changeOperations([...ops, { operation: 'DIRECT', value: '' }])"
          >
            添加操作
          </button>
          <button
            @click="changeOperations([])"
          >
            清空
          </button>
          <button :disabled="!dirty" @click="handle(saveOps)">保存操作</button></template
        ><button @click="(!dirty || s.permitDiscard()) && handle(reload)">重新载入</button>
      </fieldset></template
    >
  </section>
</template>
<style scoped>
.person-directory { max-height: 19rem; overflow: auto; margin: .5rem 0; }
.current-person { font-weight: 700; color: var(--el-color-primary); }
.state-panel {
  padding: 1.4rem;
  overflow: auto;
}
.state-panel input,
.state-panel select,
.state-panel button {
  padding: 0.4rem;
  margin: 0.2rem;
  border: 1px solid #bbb;
  border-radius: 4px;
  background: var(--paper, #fff);
  color: inherit;
}
.state-panel table {
  border-collapse: collapse;
  margin: 1rem 0;
}
.state-panel td,
.state-panel th {
  text-align: left;
  padding: 0.45rem;
  border-bottom: 1px solid #ccc;
}
.state-panel dialog {
  position: fixed;
  inset: 15% auto auto 50%;
  transform: translateX(-50%);
  z-index: 20;
  max-width: 80vw;
  max-height: 70vh;
  overflow: auto;
}
.state-panel dialog label {
  display: block;
}
.state-panel pre {
  white-space: pre-wrap;
}
</style>
