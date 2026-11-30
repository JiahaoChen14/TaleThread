<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElButton, ElDialog, ElIcon } from 'element-plus'
import { ArrowLeft, ArrowRight } from '@element-plus/icons-vue'
import { useStudio } from '../lib'

const studio = useStudio()
const open = defineModel<boolean>({ required: true })
const manuscript = ref<{ text: string; turn_count: number }>()
const loading = ref(false)
const error = ref('')
const flow = ref<HTMLElement>()
const page = ref(0)
const pageCount = ref(1)
const pageKey = computed(() => `talethread.manuscript.page.${studio.pid}`)
const downloadUrl = computed(() => `/api/manuscript/download?project_id=${encodeURIComponent(studio.pid)}`)
let requestId = 0

function setPage(next: number) {
  if (page.value === next) return
  page.value = next
  localStorage.setItem(pageKey.value, String(next))
}

watch(
  flow,
  (content, _, onCleanup) => {
    if (!content) return
    const project = studio.pid
    const measurePages = () => {
      if (!open.value || loading.value || studio.pid !== project) return
      const width = content.getBoundingClientRect().width
      if (!width) return
      // Each browser-laid-out column is one viewport wide.
      pageCount.value = Math.max(1, Math.round(content.scrollWidth / width))
      setPage(Math.min(page.value, pageCount.value - 1))
    }
    measurePages()
    const observer = new ResizeObserver(measurePages)
    observer.observe(content)
    onCleanup(() => observer.disconnect())
  },
  { flush: 'post' },
)

async function load() {
  const id = ++requestId
  loading.value = true
  error.value = ''
  const savedPage = Number(localStorage.getItem(pageKey.value))
  page.value = Number.isSafeInteger(savedPage) && savedPage >= 0 ? savedPage : 0
  pageCount.value = 1
  try {
    const result = await studio.api<{ text: string; turn_count: number }>('/manuscript')
    if (id === requestId) manuscript.value = result
  } catch (cause) {
    if (id === requestId) error.value = cause instanceof Error ? cause.message : '读取全文失败'
  } finally {
    if (id === requestId) loading.value = false
  }
}

watch([open, () => studio.pid], ([visible]) => {
  if (visible) void load()
  else ++requestId
}, { immediate: true })

function turnPage(offset: number) {
  if (!open.value || loading.value || error.value || !flow.value || pageCount.value < 2) return
  setPage(Math.max(0, Math.min(page.value + offset, pageCount.value - 1)))
}
</script>

<template>
  <el-dialog
    v-model="open"
    title="全文预览"
    width="min(44rem, 94vw)"
    top="4vh"
    destroy-on-close
    @keydown.left.prevent.stop="turnPage(-1)"
    @keydown.right.prevent.stop="turnPage(1)"
  >
    <p v-if="loading" role="status">正在拼合全文…</p>
    <div v-else-if="error">
      <p class="error" role="alert">{{ error }}</p>
      <el-button @click="load">重试</el-button>
    </div>
    <p v-else-if="!manuscript?.text">当前作品还没有已保存的正文。</p>
    <template v-else>
      <div class="book-header">
        <p class="book-source">当前时间线 · {{ manuscript.turn_count }} 轮 · 每轮最新保存版本</p>
        <el-button tag="a" :href="downloadUrl" download>下载 TXT</el-button>
      </div>
      <div class="book-paper">
        <div class="page-window">
          <div ref="flow" class="page-flow" :style="{ transform: `translateX(${-page * 100}%)` }">
            {{ manuscript.text }}
          </div>
        </div>
      </div>
      <nav class="page-controls" aria-label="全文翻页">
        <el-button :icon="ArrowLeft" :disabled="page === 0" @click="turnPage(-1)">上一页</el-button>
        <span role="status">{{ page + 1 }} / {{ pageCount }} 页</span>
        <el-button :disabled="page + 1 >= pageCount" @click="turnPage(1)">
          下一页 <el-icon class="el-icon--right"><ArrowRight /></el-icon>
        </el-button>
      </nav>
    </template>
  </el-dialog>
</template>

<style scoped>
.book-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 0.75rem;
}
.book-source {
  margin: 0;
  font-size: 0.875rem;
}
.book-paper {
  padding: clamp(1rem, 5vw, 3rem);
  padding-block: clamp(1rem, 4dvh, 2.25rem);
  background: #fbf6e9;
  border: 1px solid #e4d9c2;
  border-radius: 4px;
  box-shadow: inset 5px 0 10px #785c2612;
}
.page-window {
  overflow: clip;
}
.page-flow {
  height: clamp(8rem, 53dvh, 29rem);
  columns: 1;
  column-gap: 0;
  column-fill: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  color: #30291f;
  font: 1rem / 1.85 'Noto Serif SC', 'Songti SC', SimSun, serif;
}
.page-controls {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.5rem;
  margin-top: 0.875rem;
}
.page-controls span[role='status'] {
  font-variant-numeric: tabular-nums;
  text-align: center;
}
</style>
