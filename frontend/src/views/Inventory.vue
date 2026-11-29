<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElDialog, ElMessage } from 'element-plus'
import { Folder } from '@element-plus/icons-vue'
import { compareFilePaths, kindName, useStudio, type Detail, type Version } from '../lib'

const props = defineProps<{ generation?: string; sequence?: number }>()
const emit = defineEmits<{ dirty: [value: boolean] }>()
const studio = useStudio()
type Definition = { id: string; name: string; folder_path: string; sort_order: number; enabled: boolean }
type ItemState = { quantity: number; description: string }
type OperationType = 'SET_QUANTITY' | 'DELTA_QUANTITY' | 'SET_DESCRIPTION'
type Operation = { operation: OperationType; value: string | number }
type DraftOperation = { operation: OperationType; value: string; key: number }
type Change = {
  item_id: string
  sequence: number
  turn_id: string
  generation_id: string
  version: number
  operation_order: number
  operation: OperationType
  value: string | number
  before: ItemState
  after: ItemState
  status: 'active' | 'archived' | 'inactive'
  warning: string
}
type Catalogue = {
  definitions: Definition[]
  initial: Record<string, ItemState>
  values: Record<string, ItemState>
  sequence: number
  warnings: Change[]
}
type VersionState = {
  active: boolean
  before: ItemState
  operations: Operation[]
  revision: string
}
type SaveResult = { revision: string; warnings: Change[] }
const operationLabels: Record<OperationType, string> = {
  DELTA_QUANTITY: '增减数量',
  SET_QUANTITY: '设置数量',
  SET_DESCRIPTION: '设置描述',
}
const statusLabels = { active: '有效', inactive: '未选版本', archived: '已归档' }
const empty: ItemState = { quantity: 0, description: '' }
const catalogue = ref<Catalogue>()
const search = ref('')
const hideZero = ref(false)
const activeFolder = ref<string | null>(null)
const itemId = ref('')
const version = ref<VersionState>()
const operations = ref<DraftOperation[]>([])
const definition = ref<Definition>()
const initialForm = ref<{ item: Definition; quantity: string; description: string }>()
const operationDirty = ref(false)
const dirty = computed(() => operationDirty.value || !!definition.value || !!initialForm.value)
const error = ref('')
const savedWarnings = ref<Change[]>([])
let operationKey = 0

watch(
  dirty,
  (value) => {
    if (props.generation) emit('dirty', value)
    else studio.dirty = value
  },
  { flush: 'sync' },
)

const historyOpen = ref(false)
const historyItem = ref('')
const historyStatus = ref<'all' | Change['status']>('all')
const historyRows = ref<Change[]>([])
const reader = ref<Version>()
const readerSequence = ref(0)
const readerOpen = ref(false)
const folderItems = computed(() => {
  const groups = new Map<string, Definition[]>()
  for (const item of catalogue.value?.definitions ?? []) {
    const items = groups.get(item.folder_path)
    if (items) items.push(item)
    else groups.set(item.folder_path, [item])
  }
  return groups
})
const folderPaths = computed(() => {
  const paths = new Set<string>()
  for (const folder of folderItems.value.keys()) {
    const parts = folder.split('/')
    for (let i = 1; i <= parts.length; i++) paths.add(parts.slice(0, i).join('/'))
  }
  return [...paths].sort(compareFilePaths)
})
const childFolders = computed(() =>
  folderPaths.value.filter((path) => parentFolder(path) === activeFolder.value),
)
const breadcrumbs = computed(() =>
  activeFolder.value?.split('/').map((_, index, parts) => parts.slice(0, index + 1).join('/')) ?? [],
)
const query = computed(() => search.value.trim().toLowerCase())
const visible = computed(() => {
  const items = query.value ? catalogue.value?.definitions :
    activeFolder.value === null ? undefined : folderItems.value.get(activeFolder.value)
  return (items ?? []).filter(
    (item) =>
      item.name.toLowerCase().includes(query.value) &&
      (!hideZero.value || (catalogue.value?.values[item.id]?.quantity ?? 0) > 0),
  )
})

function parentFolder(path: string) {
  const split = path.lastIndexOf('/')
  return split < 0 ? null : path.slice(0, split)
}

function folderName(path: string) {
  return path.slice(path.lastIndexOf('/') + 1) || '未归类'
}

function browseFolder(path: string | null) {
  activeFolder.value = path
  search.value = ''
}

function quantity(raw: string) {
  const text = raw.trim()
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i.test(text)) return NaN
  return Number(text)
}

function decimalParts(value: number) {
  const [mantissa = '', exponent = '0'] = String(value).split('e')
  const [whole = '', fraction = ''] = mantissa.split('.')
  return { digits: BigInt(whole + fraction), scale: Number(exponent) - fraction.length }
}

function addQuantity(left: number, right: number) {
  const a = decimalParts(left)
  const b = decimalParts(right)
  const scale = Math.min(a.scale, b.scale)
  const total =
    a.digits * 10n ** BigInt(a.scale - scale) + b.digits * 10n ** BigInt(b.scale - scale)
  return Number(total + 'e' + scale)
}

const initialQuantity = computed(() => quantity(initialForm.value?.quantity ?? ''))
const previews = computed(() => {
  let state = version.value?.before ?? empty
  return operations.value.map((op) => {
    if (op.operation === 'SET_DESCRIPTION') {
      state = { ...state, description: op.value }
      return { state, warning: '' }
    }
    const amount = quantity(op.value)
    const result =
      op.operation === 'DELTA_QUANTITY' && Number.isFinite(amount)
        ? addQuantity(state.quantity, amount)
        : amount
    const warning = !Number.isFinite(result)
      ? '请输入有限数量，且操作结果必须有限'
      : result < 0
        ? '操作会使物品数量为负，已跳过'
        : ''
    if (!warning) state = { ...state, quantity: result }
    return { state, warning }
  })
})
const after = computed(
  () => previews.value[previews.value.length - 1]?.state ?? version.value?.before ?? empty,
)
const canSave = computed(
  () =>
    version.value?.active &&
    operationDirty.value &&
    !previews.value.some((result) => result.warning),
)

async function action(label: string, work: () => Promise<void>) {
  await studio.run(label, async () => {
    error.value = ''
    try {
      await work()
    } catch (e) {
      error.value = e instanceof Error ? e.message : '请求失败'
      throw e
    }
  })
}

async function loadCatalogue() {
  catalogue.value = await studio.api<Catalogue>('/inventory')
}

function versionUrl() {
  return '/inventory/versions/' + props.generation + '/' + itemId.value
}

async function loadOperations() {
  version.value = undefined
  operations.value = []
  operationDirty.value = false
  savedWarnings.value = []
  if (!itemId.value) return
  const result = await studio.api<VersionState>(versionUrl())
  version.value = result
  operations.value = result.operations.map((op) => ({
    ...op,
    value: String(op.value),
    key: ++operationKey,
  }))
}

onMounted(() =>
  action('读取角色物品', async () => {
    await loadCatalogue()
    if (props.generation) {
      itemId.value =
        catalogue.value?.definitions.find((item) => item.enabled)?.id ??
        catalogue.value?.definitions[0]?.id ??
        ''
      await loadOperations()
    }
  }),
)

function confirmOperations() {
  return !operationDirty.value || window.confirm('放弃尚未保存的物品操作？')
}

function selectItem(event: Event) {
  const target = event.target as HTMLSelectElement
  if (studio.busy || !confirmOperations()) {
    target.value = itemId.value
    return
  }
  itemId.value = target.value
  void action('读取物品操作', loadOperations)
}

function editDefinition(item?: Definition) {
  definition.value = item
    ? { ...item }
    : {
        id: '',
        name: '',
        folder_path: activeFolder.value ?? '',
        sort_order: catalogue.value?.definitions.length ?? 0,
        enabled: true,
      }
}

async function saveDefinition() {
  const item = definition.value
  if (!item) return
  const url = '/inventory/definitions' + (item.id ? '/' + item.id : '')
  const saved = await studio.api<Definition>(url, item.id ? 'PUT' : 'POST', item)
  definition.value = undefined
  if (!props.generation) activeFolder.value = saved.folder_path
  await loadCatalogue()
  if (props.generation && !item.id && !operationDirty.value) {
    itemId.value = saved.id
    await loadOperations()
  }
}

async function removeDefinition(item: Definition) {
  if (!window.confirm('删除物品「' + item.name + '」？')) return
  await studio.api('/inventory/definitions/' + item.id, 'DELETE')
  await loadCatalogue()
  while (activeFolder.value !== null && !folderPaths.value.includes(activeFolder.value)) {
    activeFolder.value = parentFolder(activeFolder.value)
  }
  if (historyItem.value === item.id) historyItem.value = ''
  if (historyOpen.value) await loadHistory()
}

function editInitial(item: Definition) {
  const state = catalogue.value?.initial[item.id] ?? empty
  initialForm.value = { item, quantity: String(state.quantity), description: state.description }
}

async function saveInitial() {
  if (!initialForm.value) return
  const { item, description } = initialForm.value
  await studio.api('/inventory/initial/' + item.id, 'PUT', {
    quantity: initialQuantity.value,
    description,
  })
  initialForm.value = undefined
  await loadCatalogue()
  if (historyOpen.value) await loadHistory()
}

function changeOperation(op: DraftOperation, type: OperationType) {
  op.operation = type
  op.value = type === 'SET_DESCRIPTION' ? '' : '0'
  operationDirty.value = true
}

function addOperation(type: OperationType) {
  const op = { key: ++operationKey, operation: type, value: '' }
  changeOperation(op, type)
  operations.value.push(op)
}

function move(index: number, offset: number) {
  const [op] = operations.value.splice(index, 1)
  if (!op) return
  operations.value.splice(index + offset, 0, op)
  operationDirty.value = true
}

function removeOperation(index: number) {
  operations.value.splice(index, 1)
  operationDirty.value = true
}

function clearOperations() {
  operations.value = []
  operationDirty.value = true
}

async function saveOperations() {
  if (!version.value || !canSave.value) return
  const url = versionUrl() + '?expected_revision=' + encodeURIComponent(version.value.revision)
  const items = operations.value.map((op) => ({
    operation: op.operation,
    value: op.operation === 'SET_DESCRIPTION' ? op.value : quantity(op.value),
  }))
  const result = items.length
    ? await studio.api<SaveResult>(url, 'PUT', items)
    : await studio.api<SaveResult>(url, 'DELETE')
  version.value.revision = result.revision
  savedWarnings.value = result.warnings
  operationDirty.value = false
  ElMessage.success('物品操作已保存')
}

async function loadHistory() {
  const params = new URLSearchParams({ status: historyStatus.value })
  if (historyItem.value) params.set('item_id', historyItem.value)
  const result = await studio.api<{ history: Change[] }>('/inventory/history?' + params)
  historyRows.value = result.history
  historyOpen.value = true
}

function showHistory(id = '') {
  historyItem.value = id
  void action('读取物品历史', loadHistory)
}

async function read(row: Change) {
  const turn = await studio.api<Detail>('/turns/' + row.turn_id)
  const found = turn.versions.find((item) => item.id === row.generation_id)
  if (!found) throw new Error('找不到该正文版本')
  reader.value = found
  readerSequence.value = turn.sequence
  readerOpen.value = true
}

function itemName(id: string) {
  return catalogue.value?.definitions.find((item) => item.id === id)?.name ?? id
}

function stateText(state: ItemState) {
  return state.quantity + (state.description ? ' · ' + state.description : '')
}

function changeKey(row: Change) {
  return [row.generation_id, row.item_id, row.operation_order].join('-')
}
</script>

<template>
  <div v-if="!generation" class="page-heading"><h1>角色物品</h1></div>
  <section :class="['inventory', generation ? 'inventory-embedded' : 'panel']">
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div class="inventory-actions">
      <button
        type="button"
        :disabled="!!studio.busy || !!definition || !!initialForm"
        @click="editDefinition()"
      >
        新增物品
      </button>
      <template v-if="!generation">
        <input
          v-model="search"
          type="search"
          placeholder="搜索物品名称"
          aria-label="搜索物品名称"
        />
        <label class="check"><input v-model="hideZero" type="checkbox" />隐藏零数量</label>
        <button type="button" :disabled="!!studio.busy" @click="showHistory()">全部变化历史</button>
        <span class="muted">{{
          catalogue?.sequence ? '截至第 ' + catalogue.sequence + ' 轮' : '初始状态'
        }}</span>
      </template>
    </div>

    <form
      v-if="definition"
      class="inventory-form"
      @submit.prevent="action('保存物品', saveDefinition)"
    >
      <label
        >物品名称<input
          v-model="definition.name"
          required
          maxlength="100"
          :disabled="!!studio.busy"
      /></label>
      <label>
        所在目录
        <input
          v-model="definition.folder_path"
          list="inventory-folders"
          maxlength="500"
          placeholder="例如 补给/饮品，留空为未归类"
          :disabled="!!studio.busy"
        />
      </label>
      <datalist id="inventory-folders">
        <option v-for="path in folderPaths.filter(Boolean)" :key="path" :value="path" />
      </datalist>
      <template v-if="!generation">
        <label
          >排序<input
            v-model.number="definition.sort_order"
            required
            type="number"
            min="-2147483648"
            max="2147483647"
            :disabled="!!studio.busy"
        /></label>
        <label class="check"
          ><input
            v-model="definition.enabled"
            type="checkbox"
            :disabled="!!studio.busy"
          />启用</label
        >
      </template>
      <div class="inventory-actions">
        <button type="submit" :disabled="!!studio.busy || !definition.name.trim()">保存物品</button>
        <button type="button" :disabled="!!studio.busy" @click="definition = undefined">
          取消
        </button>
      </div>
    </form>
    <form
      v-if="initialForm"
      class="inventory-form"
      @submit.prevent="action('保存初始状态', saveInitial)"
    >
      <strong>{{ initialForm.item.name }}的初始状态</strong>
      <label
        >初始数量<input
          v-model="initialForm.quantity"
          required
          inputmode="decimal"
          :disabled="!!studio.busy"
      /></label>
      <label
        >初始描述<textarea v-model="initialForm.description" rows="2" :disabled="!!studio.busy" />
      </label>
      <div class="inventory-actions">
        <button
          type="submit"
          :disabled="!!studio.busy || !Number.isFinite(initialQuantity) || initialQuantity < 0"
        >
          保存初始状态
        </button>
        <button type="button" :disabled="!!studio.busy" @click="initialForm = undefined">
          取消
        </button>
      </div>
    </form>

    <template v-if="generation">
      <div class="inventory-actions">
        <label
          >选择物品
          <select
            aria-label="选择物品"
            :value="itemId"
            :disabled="!!studio.busy"
            @change="selectItem"
          >
            <option value="" disabled>请选择物品</option>
            <optgroup v-for="[path, items] in folderItems" :key="path" :label="path || '未归类'">
              <option v-for="item in items" :key="item.id" :value="item.id">
                {{ item.name }}{{ item.enabled ? '' : '（已停用）' }}
              </option>
            </optgroup>
          </select>
        </label>
        <button
          v-if="itemId"
          type="button"
          :disabled="!!studio.busy"
          @click="confirmOperations() && action('读取物品操作', loadOperations)"
        >
          重新加载操作
        </button>
      </div>
      <p v-if="version && !version.active" class="muted">此正文版本已失效。请重新打开该轮次。</p>
      <template v-if="version">
        <dl class="inventory-totals">
          <div>
            <dt>第 {{ sequence }} 轮前</dt>
            <dd>{{ stateText(version.before) }}</dd>
          </div>
          <div>
            <dt>轮后预览</dt>
            <dd data-test="after">{{ stateText(after) }}</dd>
          </div>
        </dl>
        <ol v-if="operations.length" class="inventory-operations">
          <li v-for="(op, i) in operations" :key="op.key">
            <select
              :aria-label="'操作 ' + (i + 1)"
              :value="op.operation"
              :disabled="!!studio.busy || !version.active"
              @change="
                changeOperation(op, ($event.target as HTMLSelectElement).value as OperationType)
              "
            >
              <option v-for="(label, type) in operationLabels" :key="type" :value="type">
                {{ label }}
              </option>
            </select>
            <textarea
              v-if="op.operation === 'SET_DESCRIPTION'"
              v-model="op.value"
              :aria-label="'描述 ' + (i + 1)"
              rows="2"
              :disabled="!!studio.busy || !version.active"
              placeholder="留空会清除描述"
              @input="operationDirty = true"
            />
            <input
              v-else
              v-model="op.value"
              :aria-label="'数量 ' + (i + 1)"
              inputmode="decimal"
              :disabled="!!studio.busy || !version.active"
              placeholder="负数表示减少"
              @input="operationDirty = true"
            />
            <div class="inventory-actions">
              <button
                type="button"
                :disabled="i === 0 || !!studio.busy || !version.active"
                @click="move(i, -1)"
              >
                上移
              </button>
              <button
                type="button"
                :disabled="i === operations.length - 1 || !!studio.busy || !version.active"
                @click="move(i, 1)"
              >
                下移
              </button>
              <button
                type="button"
                :disabled="!!studio.busy || !version.active"
                @click="removeOperation(i)"
              >
                删除操作
              </button>
            </div>
            <p v-if="previews[i]?.warning" class="error">{{ previews[i]?.warning }}</p>
          </li>
        </ol>
        <div v-if="version.active" class="inventory-actions">
          <button
            v-for="(label, type) in operationLabels"
            :key="type"
            type="button"
            :disabled="!!studio.busy"
            @click="addOperation(type)"
          >
            {{ label }}
          </button>
          <button
            type="button"
            :disabled="!!studio.busy || !operations.length"
            @click="clearOperations"
          >
            清空操作
          </button>
          <button
            type="button"
            :disabled="!!studio.busy || !canSave"
            @click="action('保存物品操作', saveOperations)"
          >
            保存操作
          </button>
        </div>
      </template>
    </template>
    <template v-else>
      <div v-if="catalogue?.definitions.length && !query" class="inventory-directory">
        <div class="inventory-actions" aria-label="物品目录路径">
          <strong v-if="activeFolder === null">物品目录</strong>
          <button v-else type="button" @click="browseFolder(null)">物品目录</button>
          <template v-for="(path, index) in breadcrumbs" :key="path">
            <span aria-hidden="true">/</span>
            <strong v-if="index === breadcrumbs.length - 1">{{ folderName(path) }}</strong>
            <button v-else type="button" @click="browseFolder(path)">{{ folderName(path) }}</button>
          </template>
        </div>
        <ul v-if="childFolders.length" class="inventory-folders" aria-label="当前目录下的文件夹">
          <li v-for="path in childFolders" :key="path">
            <button type="button" :title="path || '未归类'" @click="browseFolder(path)">
              <Folder aria-hidden="true" />{{ folderName(path) }}
            </button>
          </li>
        </ul>
      </div>
      <div class="inventory-table">
        <table v-if="visible.length">
          <thead>
            <tr>
              <th>物品</th>
              <th>排序</th>
              <th>初始数量</th>
              <th>当前数量</th>
              <th>当前描述</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in visible" :key="item.id">
              <td>
                {{ item.name }} <small v-if="!item.enabled" class="muted">已停用</small>
                <button v-if="query" type="button" class="inventory-link item-folder"
                  @click="browseFolder(item.folder_path)">{{ item.folder_path || '未归类' }}</button>
              </td>
              <td>{{ item.sort_order }}</td>
              <td>{{ catalogue?.initial[item.id]?.quantity ?? 0 }}</td>
              <td>{{ catalogue?.values[item.id]?.quantity ?? 0 }}</td>
              <td class="item-description">{{ catalogue?.values[item.id]?.description || '—' }}</td>
              <td>
                <div class="inventory-actions">
                  <button
                    type="button"
                    :disabled="!!studio.busy || !!definition || !!initialForm"
                    @click="editDefinition(item)"
                  >
                    编辑
                  </button>
                  <button
                    type="button"
                    :disabled="!!studio.busy || !!definition || !!initialForm"
                    @click="editInitial(item)"
                  >
                    初始状态
                  </button>
                  <button type="button" :disabled="!!studio.busy" @click="showHistory(item.id)">
                    历史
                  </button>
                  <button
                    type="button"
                    :disabled="!!studio.busy || !!definition || !!initialForm"
                    @click="action('删除物品', () => removeDefinition(item))"
                  >
                    删除
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-else-if="catalogue && (query || activeFolder !== null || !catalogue.definitions.length)" class="muted">
          {{ query ? '没有匹配的物品。'
            : activeFolder !== null ? '当前目录没有可显示的物品。' : '当前作品还没有物品。' }}
        </p>
      </div>
      <section v-if="historyOpen" class="inventory-history">
        <div class="inventory-actions">
          <h2>变化历史</h2>
          <select
            v-model="historyItem"
            aria-label="历史物品"
            :disabled="!!studio.busy"
            @change="showHistory(historyItem)"
          >
            <option value="">全部物品</option>
            <option v-for="item in catalogue?.definitions" :key="item.id" :value="item.id">
              {{ item.name }}
            </option>
          </select>
          <select
            v-model="historyStatus"
            aria-label="历史状态"
            :disabled="!!studio.busy"
            @change="showHistory(historyItem)"
          >
            <option value="all">全部状态</option>
            <option v-for="(label, status) in statusLabels" :key="status" :value="status">
              {{ label }}
            </option>
          </select>
        </div>
        <div class="inventory-table">
          <table v-if="historyRows.length">
            <thead>
              <tr>
                <th>轮次与版本</th>
                <th>物品</th>
                <th>变化前</th>
                <th>操作</th>
                <th>变化后</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in historyRows" :key="changeKey(row)">
                <td>
                  <button
                    type="button"
                    class="inventory-link"
                    :disabled="!!studio.busy"
                    @click="action('读取历史正文', () => read(row))"
                  >
                    第 {{ row.sequence }} 轮 · V{{ row.version }}
                  </button>
                </td>
                <td>{{ itemName(row.item_id) }}</td>
                <td class="item-description">{{ stateText(row.before) }}</td>
                <td class="item-description">
                  {{ operationLabels[row.operation] }} · {{ row.value === '' ? '清空' : row.value }}
                </td>
                <td class="item-description">{{ stateText(row.after) }}</td>
                <td>
                  {{ statusLabels[row.status]
                  }}<span v-if="row.warning" class="error"> · {{ row.warning }}</span>
                </td>
              </tr>
            </tbody>
          </table>
          <p v-else class="muted">当前筛选下没有物品操作。</p>
        </div>
      </section>
      <ElDialog
        v-model="readerOpen"
        :title="
          '第 ' +
          readerSequence +
          ' 轮 · V' +
          reader?.version +
          ' · ' +
          (kindName[reader?.kind ?? ''] ?? '')
        "
        width="min(48rem, 94vw)"
      >
        <div v-if="reader" class="inventory-reader">{{ reader.output_text }}</div>
      </ElDialog>
    </template>
    <ul
      v-if="(generation ? savedWarnings : catalogue?.warnings)?.length"
      class="error"
      aria-label="物品回放警告"
      role="status"
    >
      <li v-for="row in generation ? savedWarnings : catalogue?.warnings" :key="changeKey(row)">
        第 {{ row.sequence }} 轮 · V{{ row.version }} · {{ itemName(row.item_id) }}：{{
          row.warning
        }}
      </li>
    </ul>
  </section>
</template>

<style scoped>
.inventory {
  display: grid;
  gap: 1rem;
}
.inventory-embedded {
  padding: 1rem;
}
.inventory-actions {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.inventory button {
  padding: 0.3rem 0.65rem;
}
.inventory input[type='checkbox'] {
  width: auto;
}
.check {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
}
.inventory-form {
  display: grid;
  gap: 0.65rem;
  max-width: 32rem;
}
.inventory-form label:not(.check) {
  display: grid;
  gap: 0.25rem;
}
.inventory-directory {
  display: grid;
  gap: 0.75rem;
}
.inventory-folders {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  list-style: none;
  padding: 0;
  margin: 0;
}
.inventory-folders button {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  overflow-wrap: anywhere;
}
.inventory-folders svg {
  width: 1rem;
  height: 1rem;
  flex-shrink: 0;
}
.item-folder {
  display: block;
  overflow-wrap: anywhere;
}
.inventory-table {
  overflow-x: auto;
}
.inventory-table table {
  width: 100%;
  border-collapse: collapse;
}
.inventory-table th,
.inventory-table td {
  padding: 0.5rem;
  text-align: left;
  border-bottom: 1px solid var(--line, #ddd);
}
.inventory-history {
  display: grid;
  gap: 0.75rem;
}
.inventory-totals {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem;
  margin: 0;
}
.inventory-totals dd {
  margin: 0.25rem 0 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.inventory-operations {
  display: grid;
  gap: 0.75rem;
  padding-left: 1.4rem;
  margin: 0;
}
.inventory-operations li > :is(input, textarea, select) {
  display: block;
  margin-bottom: 0.35rem;
}
.item-description,
.inventory-reader {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.inventory-reader {
  max-height: 65vh;
  overflow: auto;
}
.inventory .inventory-link {
  padding: 0;
  border: 0;
  background: transparent;
  text-decoration: underline;
}
</style>
