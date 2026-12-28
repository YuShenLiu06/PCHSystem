<script setup lang="ts">
import { computed, ref } from 'vue'
import { UserFilled } from '@element-plus/icons-vue'

const props = defineProps<{ name?: string; portrait?: boolean }>()
const loaded = ref('')
const url = computed(() => {
  if (!props.name || !/^[a-zA-Z0-9_]{3,16}$/.test(props.name)) return ''
  return props.portrait
    ? `https://mc-heads.net/head/${props.name}/384/right`
    : `https://mc-heads.net/avatar/${props.name}/64`
})
</script>

<template>
  <span class="skin" :class="{ portrait }" aria-hidden="true">
    <el-icon v-if="!url || loaded !== url"><UserFilled /></el-icon>
    <img v-if="url" v-show="loaded === url" :key="url" :src="url" alt=""
      referrerpolicy="no-referrer" crossorigin="anonymous" decoding="async" @load="loaded = url" />
  </span>
</template>

<style scoped>
.skin {
  display: inline-grid;
  place-items: center;
  flex-shrink: 0;
  width: 32px;
  height: 32px;
  border-radius: var(--pch-radius-sm);
  color: var(--pch-text-muted);
  background: var(--pch-bg-raised);
  font-size: 18px;
  overflow: hidden;
}
.portrait {
  width: 88px;
  height: 88px;
  font-size: 48px;
  background: transparent;
}
img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  min-height: 0;
  image-rendering: pixelated;
}
.portrait img { image-rendering: auto; }
</style>
