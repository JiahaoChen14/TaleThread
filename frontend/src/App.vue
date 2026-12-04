<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElButton, ElDialog, ElInput, ElMessage, ElOption, ElSelect, ElIcon } from 'element-plus'
import {
  EditPen,
  Clock,
  Collection,
  Setting,
  Plus,
  Reading,
  FolderOpened,
} from '@element-plus/icons-vue'
import ProviderErrorDetails from './ProviderErrorDetails.vue'
import { useStudio, groups } from './lib'
const store = useStudio(),
  route = useRoute(),
  router = useRouter()
const nav = [
  { path: '/', label: '写作台', icon: EditPen },
  { path: '/history', label: '创作历史', icon: Clock },
  { path: '/feedback', label: '写作反馈', icon: EditPen },
  ...Object.entries(groups).map(([key, label]) => ({
    path: '/memory?group=' + key,
    label,
    icon: Collection,
  })),
  { path: '/characters', label: '角色属性', icon: Collection },
  { path: '/inventory', label: '角色物品', icon: Collection },
  { path: '/rag', label: 'RAG Studio', icon: Collection },
  { path: '/settings', label: '工作室设置', icon: Setting },
]

const dialog = ref(false),
  name = ref(''),
  ready = ref(false)
const projectName = computed(
  () => store.projects.find((p) => p.id === store.pid)?.name || '我的小说',
)
async function init() {
  await store.run('连接工作室', store.refresh)
  ready.value = store.online
}
onMounted(init)
function protectDraft(event: BeforeUnloadEvent) {
  if (store.dirty) event.preventDefault()
}
onMounted(() => window.addEventListener('beforeunload', protectDraft))
onUnmounted(() => window.removeEventListener('beforeunload', protectDraft))
async function change(id: string) {
  if (!store.permitDiscard()) return
  await openProject(id, route.path)
}
async function openProject(id: string, path: string) {
  ready.value = false
  try {
    store.dirty = false
    await router.replace({ path })
    store.select(id)
  } finally {
    ready.value = true
  }
}
async function add() {
  const id = 'book-' + crypto.randomUUID().slice(0, 12)
  await store.run('新建项目', async () => {
    await store.api('/projects', 'POST', { id, name: name.value.trim() })
    await store.refresh()
    dialog.value = false
    name.value = ''
    ElMessage.success('已新建小说项目')
  })
  if (!dialog.value) {
    await openProject(id, '/')
  }
}
</script>
<template>
  <div class="shell">
    <aside class="rail">
      <div class="brand">
        <span class="brandmark"
          ><el-icon><Reading /></el-icon></span
        ><span>TaleThread</span>
      </div>
      <div class="project-label">当前作品</div>
      <div class="project-select">
        <el-select
          aria-label="当前作品"
          :model-value="store.pid"
          @update:model-value="change"
          :disabled="!!store.busy"
          ><el-option
            v-for="p in store.projects"
            :key="p.id"
            :label="p.name"
            :value="p.id" /></el-select
        ><button
          title="新建作品"
          aria-label="新建作品"
          @click="store.permitDiscard() && (dialog = true)"
          :disabled="!!store.busy"
        >
          <el-icon><Plus /></el-icon>
        </button>
      </div>
      <nav>
        <template v-for="n in nav" :key="n.path"
          ><small v-if="n.path === '/'">创作</small
          ><small v-if="n.path === '/memory?group=memory/world'">小说设定</small
          ><small v-if="n.path === '/rag'">开发工具</small
          ><small v-if="n.path === '/settings'">设置</small
          ><router-link
            :to="n.path"
            exact-active-class=""
            :class="{ selected: route.fullPath === n.path }"
            ><el-icon><component :is="n.icon" /></el-icon>{{ n.label }}</router-link
          >
        </template>
      </nav>
      <div class="rail-bottom">
        <span class="dot" :class="{ on: store.online }"></span
        >{{ store.online ? '本地服务已连接' : '正在连接本地服务' }}
      </div>
    </aside>
    <div class="workspace">
      <header class="crumb">
        <el-icon><FolderOpened /></el-icon>{{ projectName }}<span>/</span
        ><strong>{{ route.meta.title }}</strong
        ><small v-if="store.busy">{{ store.busy }}…</small>
      </header>
      <ProviderErrorDetails />
      <main v-if="ready"><router-view :key="store.pid + route.fullPath" /></main>
      <div v-else class="panel">
        <p>{{ store.busy ? '正在打开工作室…' : '暂时无法连接本地后端。' }}</p>
        <el-button v-if="!store.busy" @click="init">重新连接</el-button>
      </div>
    </div>
  </div>
  <el-dialog v-model="dialog" title="新建作品" width="min(420px, 90vw)"
    ><label
      >作品名称<el-input
        v-model="name"
        maxlength="100"
        @keyup.enter="name.trim() && add()" /></label
    ><template #footer
      ><el-button @click="dialog = false">取消</el-button
      ><el-button type="primary" :disabled="!name.trim()" :loading="!!store.busy" @click="add"
        >创建作品</el-button
      ></template
    ></el-dialog
  >
</template>
