<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { getMyConstructionSource, switchSelfSource } from '../../api/construction'
import { extractApiError } from '../../utils/error'
import ErrorState from '../../components/feedback/ErrorState.vue'
import { display_date, use_panel } from './home'

const { data, loading, failed, load } = use_panel(getMyConstructionSource)
const mode = ref<'server' | 'local'>('server')
const choice = ref('')
const custom = ref('')
const saving = ref(false)
const error = ref('')
const current = computed(() => data.value?.active)
const active_client = computed(() => current.value?.source_type === 'client_mod' ? current.value.source_id : null)
const source_id = computed(() => mode.value === 'server' ? null : choice.value || custom.value.trim())
const unchanged = computed(() => mode.value === 'local'
  ? source_id.value === active_client.value
  : current.value?.source_type === 'mcdr')

watch(data, () => {
  mode.value = active_client.value ? 'local' : 'server'
  choice.value = active_client.value || ''
  custom.value = ''
})
watch([mode, source_id], () => { error.value = '' })

function describe(type: string | null, id: string | null) {
  if (!type) return '无活跃上报源'
  if (type === 'mcdr') return '官方方块追踪器'
  const label = type === 'client_mod' ? '客户端模组' : type === 'server_mod' ? '服务端模组' : type
  return id ? label + ' · ' + id : label
}

async function save() {
  if (saving.value || loading.value || failed.value || unchanged.value) return
  if (mode.value === 'local' && !source_id.value) {
    error.value = '请输入客户端模组标识'
    return
  }
  saving.value = true
  try {
    await switchSelfSource({ mode: mode.value, source_id: source_id.value })
    ElMessage.success('已切换上报源')
    await load()
  } catch (e) {
    error.value = extractApiError(e) ?? '切换失败，请重试。'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section class="home-panel source">
    <h2>施工上报源</h2>
    <ErrorState v-if="failed" message="施工上报源加载失败" @retry="load" />
    <p v-else-if="loading" role="status">正在读取上报源…</p>
    <template v-else-if="data && current">
      <p>{{ current.source_type ? '当前使用' : '' }}{{ describe(current.source_type, current.source_id) }}{{ current.is_default ? '（默认）' : '' }}</p>
      <form @submit.prevent="save">
        <el-radio-group v-model="mode" aria-label="施工上报方式" :disabled="saving">
          <el-radio value="server">服务器上报</el-radio>
          <el-radio value="local">客户端上报</el-radio>
        </el-radio-group>
        <template v-if="mode === 'local'">
          <p class="panel-note">切换后，官方追踪器将停止为你统计方块。</p>
          <el-radio-group v-if="data.dormant_sources.length || active_client" v-model="choice"
            aria-label="客户端模组" class="clients" :disabled="saving">
            <el-radio v-if="active_client" :value="active_client">{{ active_client }}（当前）</el-radio>
            <el-radio v-for="item in data.dormant_sources" :key="item.source_id" :value="item.source_id">
              {{ item.source_id }} · 上次使用于 {{ display_date(item.last_active_at, true) }}
            </el-radio>
            <el-radio value="">使用新模组</el-radio>
          </el-radio-group>
          <template v-if="!choice">
            <label for="source-id">模组标识（mod_id）</label>
            <el-input id="source-id" v-model="custom" :disabled="saving" placeholder="由客户端模组提供" />
          </template>
        </template>
        <p v-if="error" role="alert" class="pch-text-danger">{{ error }}</p>
        <el-button native-type="submit" type="primary" :loading="saving" :disabled="unchanged">切换上报源</el-button>
      </form>
      <details v-if="data.history.length">
        <summary>切换历史</summary>
        <div v-for="(entry, index) in data.history" :key="index">
          <time class="panel-note">{{ display_date(entry.switched_at, true) }}</time>
          <p>{{ describe(entry.from_type, entry.from_id) }} → {{ describe(entry.to_type, entry.to_id) }}</p>
          <p v-if="entry.reason" class="panel-note">{{ entry.reason }}</p>
        </div>
      </details>
    </template>
  </section>
</template>

<style scoped>
.source, form { display: grid; gap: 16px; }
form, .clients { justify-items: start; gap: 12px; }
.clients { display: grid; }
.source :deep(.el-radio) { white-space: normal; min-height: 36px; height: auto; }
details { border-top: 1px solid var(--pch-hairline); padding-top: 16px; }
summary { cursor: pointer; }
details div { padding-top: 12px; }
</style>
