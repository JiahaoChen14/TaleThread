import { createRouter, createWebHistory } from 'vue-router'
import { useStudio } from '../lib'
const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: () => import('../views/Writing.vue'), meta: { title: '写作台' } },
    {
      path: '/history',
      component: () => import('../views/History.vue'),
      meta: { title: '创作历史' },
    },
    {
      path: '/rag',
      component: () => import('../views/RagStudio.vue'),
      meta: { title: 'RAG Studio' },
    },
    { path: '/memory', component: () => import('../views/Memory.vue'), meta: { title: '记忆库' } },
    {
      path: '/settings',
      component: () => import('../views/Settings.vue'),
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
