<script setup lang="ts">
defineProps<{
  name: string
  primary?: '认领' | '上交材料' | '标记备齐'
  has_actions: boolean
}>()

defineEmits<{
  act: []
  details: []
}>()
</script>

<template>
  <div class="material-actions">
    <el-button v-if="primary" type="primary" plain @click="$emit('act')">{{ primary }}</el-button>
    <el-button
      link
      :aria-label="`${has_actions ? '更多操作' : '详情'}：${name}`"
      @click="$emit('details')"
    >{{ has_actions ? '更多' : '详情' }}</el-button>
  </div>
</template>

<style scoped>
.material-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.material-actions .el-button + .el-button {
  margin-left: 0;
}

@media (max-width: 920px) {
  .material-actions .el-button {
    min-height: 40px;
  }
}
</style>
