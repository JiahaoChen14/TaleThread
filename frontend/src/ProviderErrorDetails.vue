<script setup lang="ts">
import { debugDetail } from './lib'
</script>
<template>
  <details
    v-if="debugDetail"
    :key="JSON.stringify(debugDetail)"
    class="panel"
    aria-label="服务商错误详情"
  >
    <summary role="button">查看原始错误</summary>
    <dl>
      <template v-for="(value, field) in debugDetail" :key="field"
        ><dt>{{ field }}</dt>
        <dd>{{ value }}</dd></template
      >
    </dl>
  </details>
</template>
