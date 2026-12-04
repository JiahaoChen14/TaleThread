import { createRouter, createWebHistory } from 'vue-router'
import { useStudio } from '../lib'
import Writing from '../views/Writing.vue'
import History from '../views/History.vue'
import Feedback from '../views/Feedback.vue'
import CharacterState from '../views/CharacterState.vue'
import Inventory from '../views/Inventory.vue'
import RagStudio from '../views/RagStudio.vue'
import Memory from '../views/Memory.vue'
import Settings from '../views/Settings.vue'
const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/characters', component: CharacterState, meta: { title: '角色属性' } },
    { path: '/inventory', component: Inventory, meta: { title: '角色物品' } },
    { path: '/', component: Writing, meta: { title: '写作台' } },
    {
      path: '/history',
      component: History,
      meta: { title: '创作历史' },
    },
    { path: '/feedback', component: Feedback, meta: { title: '写作反馈' } },
    {
      path: '/rag',
      component: RagStudio,
      meta: { title: 'RAG Studio' },
    },
    { path: '/memory', component: Memory, meta: { title: '记忆库' } },
    {
      path: '/settings',
      component: Settings,
      meta: { title: '工作室设置' },
    },
  ],
})
router.beforeEach((to, from) => {
  const store = useStudio()
  if (from.matched.length && to.fullPath !== from.fullPath) {
    if (store.busy || !store.permitDiscard()) return false
    store.dirty = false
  }
})
export default router
