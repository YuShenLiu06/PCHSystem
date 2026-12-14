<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { ElMessage } from 'element-plus'
import PageHeader from '../../components/layout/PageHeader.vue'
import { confirmAction } from '../../composables/useConfirm'
import { extractApiError } from '../../utils/error'
import {
  getConstructionSettings,
  updateConstructionSettings,
  listServerModSources,
  createServerModSource,
  deleteServerModSource,
  setServerModSourceEnabled,
  switchServerSource,
  type ConstructionSettings,
  type ServerModSourceEntry,
} from '../../api/construction'

// --- 设置 ---
const settings = ref<ConstructionSettings | null>(null)
const settingsLoading = ref(false)
const savingKey = ref<string | null>(null)

async function loadSettings(): Promise<void> {
  settingsLoading.value = true
  try {
    settings.value = await getConstructionSettings()
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '加载设置失败')
  } finally {
    settingsLoading.value = false
  }
}

async function toggleSetting(
  key: keyof ConstructionSettings,
  value: boolean | number | null,
): Promise<void> {
  if (!settings.value) return
  savingKey.value = String(key)
  try {
    const updated = await updateConstructionSettings({ [key]: value })
    settings.value = updated
    ElMessage.success('已保存')
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '保存失败')
    await loadSettings()
  } finally {
    savingKey.value = null
  }
}

// report_interval_seconds 单独处理（数字输入）
const intervalInput = computed({
  get: () => settings.value?.report_interval_seconds ?? 30,
  set: (v: number) => {
    if (settings.value) settings.value = { ...settings.value, report_interval_seconds: v }
  },
})
async function saveInterval(): Promise<void> {
  await toggleSetting('report_interval_seconds', intervalInput.value)
}

// --- 服务器上报源（插件管理）---
// 官方 MCDR 追踪器 = 默认插件（settings.official_tracker_enabled）；
// 第三方服务端 mod = server_mod_sources 白名单（逐源 enabled）。前端统一为「插件卡片」。
const officialEnabled = computed(() => settings.value?.official_tracker_enabled ?? true)

const modSources = ref<ServerModSourceEntry[]>([])
const newName = ref('')
const newNotes = ref('')
const adding = ref(false)
// 逐源启停 per-name loading + 失败回滚，与 toggleSetting 同范式
const togglingName = ref<string | null>(null)

const enabledPluginCount = computed(
  () => (officialEnabled.value ? 1 : 0) + modSources.value.filter((m) => m.enabled).length,
)
const totalPluginCount = computed(() => 1 + modSources.value.length)

async function loadModSources(): Promise<void> {
  try {
    modSources.value = await listServerModSources()
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '加载插件失败')
  }
}

async function addSource(): Promise<void> {
  if (!newName.value.trim()) return
  adding.value = true
  try {
    await createServerModSource(newName.value.trim(), newNotes.value.trim() || undefined)
    ElMessage.success('已登记插件')
    newName.value = ''
    newNotes.value = ''
    await loadModSources()
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '添加失败')
  } finally {
    adding.value = false
  }
}

async function removeSource(name: string): Promise<void> {
  if (!await confirmAction({
    title: '移除服务器插件',
    message: `移除「${name}」后，将不再接收它的施工上报。只想暂时停用时，请关闭上报开关。`,
    confirmText: '移除插件',
    danger: true,
  })) return
  try {
    await deleteServerModSource(name)
    ElMessage.success('已移除')
    await loadModSources()
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '删除失败')
  }
}

async function toggleSourceEnabled(name: string, enabled: boolean): Promise<void> {
  togglingName.value = name
  try {
    const updated = await setServerModSourceEnabled(name, enabled)
    modSources.value = modSources.value.map((m) => (m.name === name ? updated : m))
    ElMessage.success(enabled ? '已启用' : '已停用')
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '切换失败')
    await loadModSources() // 失败回滚
  } finally {
    togglingName.value = null
  }
}

const switchPlayerUuid = ref('')
const switchSourceType = ref<'mcdr' | 'server_mod'>('mcdr')
const switchSourceId = ref('')
const switching = ref(false)

const enabledPluginNames = computed(() =>
  modSources.value.filter((m) => m.enabled).map((m) => m.name),
)

async function doSwitchServer(): Promise<void> {
  if (!switchPlayerUuid.value.trim()) {
    ElMessage.warning('请填玩家 UUID')
    return
  }
  const player_uuid = switchPlayerUuid.value.trim()
  const source_type = switchSourceType.value
  const source_id = source_type === 'server_mod' ? switchSourceId.value : null
  if (source_type === 'server_mod' && (!source_id || !enabledPluginNames.value.includes(source_id))) {
    ElMessage.warning('请选择已启用的插件')
    return
  }
  const target = source_id ? `服务端模组「${source_id}」` : '官方追踪器'
  if (!await confirmAction({
    title: '切换玩家的施工上报源',
    message: `玩家 ${player_uuid} 将改由「${target}」统计施工，原上报源将不再生效。`,
    confirmText: '切换上报源',
  })) return
  switching.value = true
  try {
    await switchServerSource({ player_uuid, source_type, source_id })
    ElMessage.success(`已切换到${target}`)
    switchPlayerUuid.value = ''
    switchSourceId.value = ''
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '切换失败')
  } finally {
    switching.value = false
  }
}

function formatApprovedAt(iso: string): string {
  // 测试阶段精简日期（RS-1）
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const mm = String(d.getMonth() + 1).padStart(2, '0')
  const dd = String(d.getDate()).padStart(2, '0')
  return `${d.getFullYear()}-${mm}-${dd}`
}

onMounted(() => {
  loadSettings()
  loadModSources()
})
</script>

<template>
  <PageHeader title="施工管理" />
  <div class="settings">
    <el-card header="客户端上报" shadow="never" v-loading="settingsLoading">
      <div class="setting-row">
        <label for="client-mods">允许玩家客户端模组上报</label>
        <el-switch id="client-mods" :model-value="settings?.allow_client_mods"
          :disabled="!settings" :loading="savingKey === 'allow_client_mods'"
          @change="(v: boolean) => toggleSetting('allow_client_mods', v)" />
      </div>
      <div class="setting-row">
        <label for="interval">上报间隔（秒）</label>
        <el-input-number id="interval" v-model="intervalInput" :min="1" :step="5" :disabled="!settings" />
        <el-button :disabled="!settings" :loading="savingKey === 'report_interval_seconds'" @click="saveInterval">保存间隔</el-button>
      </div>
    </el-card>
    <el-card shadow="never">
      <template #header>
        <div class="setting-row">服务器上报源 <span class="pch-note">已启用 {{ enabledPluginCount }} / {{ totalPluginCount }}</span></div>
      </template>
      <div class="plugin">
        <div><strong>官方 MCDR 追踪器</strong><p class="pch-note">默认插件</p></div>
        <el-switch :model-value="officialEnabled" :disabled="!settings" aria-label="官方追踪器上报"
          :active-text="officialEnabled ? '已启用' : '已停用'" :loading="savingKey === 'official_tracker_enabled'"
          @change="(v: boolean) => toggleSetting('official_tracker_enabled', v)" />
      </div>
      <div v-for="src in modSources" :key="src.name" class="plugin">
        <div>
          <strong>{{ src.name }}</strong>
          <p v-if="src.notes">{{ src.notes }}</p>
          <p class="pch-note">登记于 {{ formatApprovedAt(src.approved_at) }}</p>
        </div>
        <el-switch :model-value="src.enabled" :aria-label="src.name + ' 上报'" :active-text="src.enabled ? '已启用' : '已停用'"
          :loading="togglingName === src.name" @change="(v: boolean) => toggleSourceEnabled(src.name, v)" />
        <el-button type="danger" text :aria-label="'移除插件 ' + src.name" @click="removeSource(src.name)">移除</el-button>
      </div>
      <el-form label-position="top" class="register" @submit.prevent="addSource">
        <el-form-item label="插件名"><el-input v-model="newName" /></el-form-item>
        <el-form-item label="备注（可选）"><el-input v-model="newNotes" /></el-form-item>
        <el-button type="primary" native-type="submit" :disabled="!newName.trim()" :loading="adding">登记插件</el-button>
      </el-form>
    </el-card>
    <el-collapse>
      <el-collapse-item name="switch-server" title="切换玩家的施工上报源">
        <el-form label-position="top" @submit.prevent="doSwitchServer">
          <el-form-item label="玩家 UUID"><el-input v-model="switchPlayerUuid" /></el-form-item>
          <el-form-item label="上报源">
            <el-radio-group v-model="switchSourceType">
              <el-radio value="mcdr">官方追踪器</el-radio>
              <el-radio value="server_mod">服务端模组</el-radio>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="switchSourceType === 'server_mod'" label="已启用的插件">
            <el-select v-model="switchSourceId" placeholder="选择插件">
              <el-option v-for="n in enabledPluginNames" :key="n" :label="n" :value="n" />
            </el-select>
          </el-form-item>
          <el-button native-type="submit" :loading="switching">核对切换</el-button>
        </el-form>
      </el-collapse-item>
    </el-collapse>
  </div>
</template>

<style scoped>
.settings { display: grid; gap: 20px; grid-template-columns: minmax(0, 1fr); }
.setting-row, .plugin, .register { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
.setting-row { justify-content: space-between; }
.setting-row + .setting-row { margin-top: 16px; }
.setting-row label { flex: 1 1 160px; }
.plugin { padding: 12px 0; border-bottom: 1px solid var(--pch-hairline); }
.plugin:first-child { padding-top: 0; }
.plugin > div:first-child { flex: 1 1 240px; overflow-wrap: anywhere; }
.register { align-items: end; margin-top: 16px; }
.register .el-form-item { flex: 1 1 240px; margin: 0; }
.el-collapse .el-form { max-width: 480px; padding: 12px; }
@media (max-width: 640px) {
  .register, .setting-row + .setting-row { display: grid; grid-template-columns: minmax(0, 1fr); }
  .plugin > div:first-child { flex-basis: 100%; }
  .plugin .el-button { margin-left: auto; }
}
</style>
