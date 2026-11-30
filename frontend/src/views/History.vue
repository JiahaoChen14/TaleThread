<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElButton, ElIcon, ElSelect, ElOption, ElMessage, ElMessageBox } from 'element-plus'
import { Clock } from '@element-plus/icons-vue'
import { fmtDate, kindName, num, stateName, useStudio, type Detail, type Turn } from '../lib'
const s = useStudio(),
  list = ref<Turn[]>([]),
  current = ref<Detail>(),
  preview = ref(''),
  filter = ref('当前时间线')
const visible = computed(() =>
  list.value.filter(
    (t) =>
      filter.value === '全部' ||
      (filter.value === '已归档' ? t.status === 'archived' : t.status !== 'archived'),
  ),
)
const version = computed(() => current.value?.versions.find((v) => v.id === preview.value))
async function load(id?: string) {
  list.value = await s.api<Turn[]>('/history')
  const target = id || visible.value[0]?.id
  if (target) await open(target)
  else current.value = undefined
}
async function open(id: string) {
  current.value = await s.api<Detail>('/turns/' + id)
  preview.value = current.value.selected_generation_id || ''
}
function filterTurns(value: string) {
  filter.value = value
  return s.run('筛选轮次', () => load())
}
async function rollback() {
  if (!current.value) return
  try {
    await ElMessageBox.confirm(
      '保留第 ' + current.value.sequence + ' 轮，并归档其后的创作。相关总结将标记为过期。',
      '回滚到这一轮',
      { confirmButtonText: '确认回滚', cancelButtonText: '取消', type: 'warning' },
    )
  } catch {
    return
  }
  await s.run('回滚时间线', async () => {
    const result = await s.api<Turn & { warning?: string }>('/history/rollback', 'POST', {
      turn_id: current.value!.id,
    })
    if (result.warning) ElMessage.warning(result.warning)
    await load(current.value!.id)
  })
}
async function select() {
  await s.run('设置有效版本', async () => {
    await s.api('/turns/' + current.value!.id + '/select-version', 'POST', {
      generation_id: preview.value,
    })
    await load(current.value!.id)
  })
}
async function archivePending() {
  const turn = current.value
  if (turn?.status !== 'pending') return
  await s.run('归档待生成轮次', async () => {
    await s.api('/turns/' + turn.id + '/archive', 'POST')
    await load(filter.value === '全部' ? turn.id : undefined)
  })
}
onMounted(() => s.run('读取创作历史', () => load()))
</script>
<template>
  <div class="page-heading">
    <div><h1>创作历史</h1></div>
    <span class="folio">{{ visible.length }} 个轮次</span>
  </div>
  <div class="library-grid">
    <section class="panel">
      <h2>创作轮次</h2>
      <div class="tabs wrap">
        <button
          v-for="f in ['全部', '当前时间线', '已归档']"
          :key="f"
          :class="{ active: filter === f }"
          @click="filterTurns(f)"
        >
          {{ f }}
        </button>
      </div>
      <div v-if="!visible.length" class="mini-empty">暂无轮次</div>
      <button
        v-for="t in visible"
        :key="t.id"
        class="list-item"
        :class="{ picked: current?.id === t.id }"
        :disabled="!!s.busy"
        @click="s.run('读取轮次', () => open(t.id))"
      >
        <strong
          >第 {{ num(t.sequence) }} 轮 <small>{{ stateName[t.status] }}</small></strong
        ><span>{{ t.outline }}</span
        ><small>{{ fmtDate(t.created_at) }}</small>
      </button>
    </section>
    <section v-if="current" class="panel">
      <header class="panel-head">
        <h2>第 {{ num(current.sequence) }} 轮</h2>
        <span class="folio">{{ stateName[current.status] }}</span>
      </header>
      <label v-if="current.versions.length"
        >版本预览<el-select v-model="preview" aria-label="预览版本"
          ><el-option
            v-for="v in current.versions"
            :key="v.id"
            :value="v.id"
            :label="
              'V' +
              v.version +
              ' · ' +
              kindName[v.kind] +
              (v.id === current.selected_generation_id ? ' · 当前有效' : '')
            " /></el-select></label
      >
      <div v-if="current.status !== 'archived'" class="actions">
        <el-button
          v-if="version && preview !== current.selected_generation_id"
          @click="select"
          :disabled="!!s.busy"
          >采用此版本</el-button
        ><router-link class="button-link" :to="{ path: '/', query: { turn: current.id } }"
          >在写作台打开</router-link
        ><el-button v-if="current.status === 'active'" :disabled="!!s.busy" @click="rollback"
          >回滚到此轮</el-button
        >
        <el-button v-if="current.status === 'pending'" :disabled="!!s.busy" @click="archivePending"
          >归档待生成</el-button
        >
      </div>
      <h3>剧情粗纲</h3>
      <p class="preserve">{{ version?.outline || current.outline }}</p>
      <template v-if="version">
        <p class="hint">{{ version.model_name }} · {{ fmtDate(version.created_at) }}</p>
        <p v-if="version.revision_prompt">修改要求 · {{ version.revision_prompt }}</p>
        <pre class="reading">{{ version.output_text }}</pre>
      </template>
    </section>
    <section v-else class="panel centered">
      <el-icon class="big-icon"><Clock /></el-icon>
      <h3>还没有创作记录</h3>
      <router-link to="/">前往写作台</router-link>
    </section>
  </div>
</template>
