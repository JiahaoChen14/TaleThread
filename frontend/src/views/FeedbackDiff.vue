<script setup lang="ts">
import { ref } from 'vue'
import { diffStatus, type DiffBlock, type TurnDiff } from '../feedback'
import { kindName, num, stateName } from '../lib'

defineProps<{ turn: TurnDiff; anchorPrefix: string }>()
const fullContext = ref(false)

function highlights(block: Exclude<DiffBlock, { change_type: 'equal' }>, side: 'before' | 'after') {
  const characters = Array.from(block[side])
  const fragments: { text: string; changed: boolean }[] = []
  let cursor = 0
  for (const edit of block.inline) {
    const start = side === 'before' ? edit.start : edit.after_start
    const end = side === 'before' ? edit.end : edit.after_end
    if (start > cursor)
      fragments.push({ text: characters.slice(cursor, start).join(''), changed: false })
    if (end > start) fragments.push({ text: characters.slice(start, end).join(''), changed: true })
    cursor = end
  }
  if (cursor < characters.length) {
    fragments.push({ text: characters.slice(cursor).join(''), changed: !block.inline.length })
  }
  return fragments
}
</script>

<template>
  <article class="turn-diff">
    <h3>第 {{ num(turn.sequence) }} 轮 · {{ stateName[turn.turn_status] }}</h3>
    <dl class="versions">
      <template
        v-for="(version, label) in { AI基准: turn.source, 作者选中: turn.target }"
        :key="label"
      >
        <dt>{{ label }}</dt>
        <dd v-if="version">
          V{{ version.version }} · {{ kindName[version.kind] }} · <code>{{ version.id }}</code>
        </dd>
        <dd v-else>无</dd>
      </template>
    </dl>
    <details>
      <summary>剧情纲领</summary>
      <pre>{{ turn.outline }}</pre>
    </details>
    <p v-if="!turn.blocks.length" class="hint">{{ diffStatus[turn.status] }}</p>
    <template v-else>
      <label class="context-toggle"
        ><input v-model="fullContext" type="checkbox" />显示完整上下文</label
      >
      <template v-for="(block, index) in turn.blocks" :key="index">
        <pre v-if="block.change_type === 'equal' && fullContext" class="equal">{{
          block.after
        }}</pre>
        <section
          v-if="block.change_type !== 'equal'"
          :id="anchorPrefix + block.diff_id"
          class="change"
          tabindex="-1"
        >
          <h4>
            修改 {{ block.diff_id.split(':').at(-1) }} ·
            {{ { insert: '新增', delete: '删除', replace: '替换' }[block.change_type] }}
          </h4>
          <pre v-if="!fullContext && block.context_before" class="equal">{{
            block.context_before
          }}</pre>
          <div class="comparison">
            <div v-for="side in ['before', 'after'] as const" :key="side" :class="side">
              <strong>{{ side === 'before' ? '− AI 原文' : '+ 作者修改' }}</strong>
              <pre
                v-if="block[side]"
              ><template v-for="(fragment, i) in highlights(block, side)" :key="i"><mark v-if="fragment.changed">{{ fragment.text }}</mark><template v-else>{{ fragment.text }}</template></template></pre>
              <p v-else class="hint">空</p>
            </div>
          </div>
          <pre v-if="!fullContext && block.context_after" class="equal">{{
            block.context_after
          }}</pre>
        </section>
      </template>
    </template>
  </article>
</template>

<style scoped>
.turn-diff {
  border-top: 1px solid var(--line, #ded8cd);
  padding: 16px 0;
  min-width: 0;
}
.versions {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 12px;
  overflow-wrap: anywhere;
}
.versions dd {
  margin: 0;
}
.context-toggle {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 12px 0;
}
.comparison {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.comparison > div,
pre.equal {
  padding: 8px 12px;
  border-radius: 6px;
}
.comparison .before {
  background: #fff0ee;
  color: #771e1e;
}
.comparison .after {
  background: #edf8f0;
  color: #155638;
}
.before mark {
  background: #ffd2cd;
  color: inherit;
}
.after mark {
  background: #bce8c8;
  color: inherit;
}
pre {
  margin: 6px 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font: inherit;
}
.equal {
  background: #f4f2ee;
}
.change:focus {
  outline: 2px solid currentColor;
  outline-offset: 4px;
}
.change {
  scroll-margin-top: 24px;
}
@media (max-width: 700px) {
  .comparison {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
