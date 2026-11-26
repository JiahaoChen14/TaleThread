<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElButton, ElInput, ElSelect, ElOption, ElIcon, ElMessage } from 'element-plus'
import { EditPen, MagicStick, Notebook, Plus, Tickets } from '@element-plus/icons-vue'
import { count, fmtDate, kindName, num, useStudio, type Detail, type Turn } from '../lib'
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
const unlocked = computed(() => turn.value?.status !== 'archived' && !s.busy)
const remembered = computed(() =>
  ['世界观', '相关设定与状态', '最近剧情', '检索记忆'].filter((k) => snapshot.value[k]),
)
const next = ref(1)
watch(
  [outline, body, revision],
  () => {
    s.dirty =
      outline.value !== (turn.value?.outline || '') ||
      body.value !== (selected.value?.output_text || '') ||
      !!revision.value
  },
  { flush: 'sync' },
)
function show(d: Detail) {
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
  turn.value = undefined
  outline.value = ''
  body.value = ''
  revision.value = ''
  tab.value = 'text'
  err.value = ''
  s.dirty = false
}
async function generate() {
  if (body.value !== (selected.value?.output_text || '') && !s.permitDiscard()) return
  await action('正在生成正文', async () => {
    if (!turn.value) {
      const t = await s.api<Turn>('/turns', 'POST', { outline: outline.value })
      turn.value = { ...t, versions: [], warning: '' }
    }
    show(
      await s.api<Detail>('/turns/' + turn.value.id + '/generate', 'POST', {
        outline: outline.value,
        expected_generation_id: selected.value?.id || '',
      }),
    )
    next.value = Math.max(next.value, turn.value.sequence + 1)
    tab.value = 'text'
  })
}
async function update(op: string, data: Record<string, string>, label: string) {
  if (!turn.value) return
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
  if (s.permitDiscard()) update('select-version', { generation_id: id }, '切换版本')
}
</script>
<template>
  <div class="page-heading">
    <div><h1>写作台</h1></div>
    <el-button :icon="Plus" @click="fresh" :disabled="!!s.busy">新一轮</el-button>
  </div>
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
          <button :class="{ active: tab === 'text' }" @click="tab = 'text'">正文</button
          ><button :class="{ active: tab === 'sources' }" @click="tab = 'sources'">
            引用记忆 <small>{{ remembered.length }}</small></button
          ><el-select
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
        <div v-else class="sources">
          <template v-if="remembered.length"
            ><details v-for="key in remembered" :key="key" open>
              <summary>{{ key }}</summary>
              <pre>{{ snapshot[key] }}</pre>
            </details></template
          >
          <p v-else class="muted">本轮还没有引用记忆。</p>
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
        <el-button
          class="wide"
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
        <p class="hint">基于当前选中的完整正文创建新版本。</p>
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
            body !== selected.output_text ||
            outline !== turn?.outline
          "
          @click="update('rewrite', { revision_prompt: revision }, '正在重写正文')"
          >重写正文</el-button
        >
      </section>
      <p v-if="err" class="error" role="alert">
        {{ err }} <router-link to="/settings">查看设置</router-link>
      </p>
    </aside>
  </div>
</template>
