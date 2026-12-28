<script setup lang="ts">
import { ref, onMounted, computed } from 'vue'
import { ElMessage } from 'element-plus'
import ErrorState from '../../components/feedback/ErrorState.vue'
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
const settingsError = ref('')
const savingKey = ref<string | null>(null)
const intervalInput = ref<number>()

async function loadSettings(): Promise<void> {
  settingsLoading.value = true
  try {
    const updated = await getConstructionSettings()
    settings.value = updated
    intervalInput.value = updated.report_interval_seconds
    settingsError.value = ''
  } catch (e) {
    settingsError.value = extractApiError(e) ?? '加载上报设置失败'
  } finally {
    settingsLoading.value = false
  }
}

async function toggleSetting(
  key: keyof ConstructionSettings,
  value: boolean | number | null,
): Promise<void> {
  if (!settings.value || savingKey.value || settingsLoading.value) return
  savingKey.value = String(key)
  try {
    const updated = await updateConstructionSettings({ [key]: value })
    settings.value = updated
    ElMessage.success('已保存')
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '保存失败')
  } finally {
    savingKey.value = null
  }
}

const canSaveInterval = computed(() => typeof intervalInput.value === 'number'
  && Number.isInteger(intervalInput.value) && intervalInput.value > 0
  && intervalInput.value !== settings.value?.report_interval_seconds)
async function saveInterval(): Promise<void> {
  if (!canSaveInterval.value || intervalInput.value === undefined) return
  await toggleSetting('report_interval_seconds', intervalInput.value)
}

const officialEnabled = computed(() => settings.value?.official_tracker_enabled)

const modSources = ref<ServerModSourceEntry[]>([])
const sourcesLoading = ref(false)
const sourcesError = ref('')
const registerVisible = ref(false)
const newName = ref('')
const newNotes = ref('')
const adding = ref(false)
const togglingName = ref<string | null>(null)
const removingName = ref<string | null>(null)

async function loadModSources(): Promise<void> {
  sourcesLoading.value = true
  try {
    modSources.value = await listServerModSources()
    sourcesError.value = ''
  } catch (e) {
    sourcesError.value = extractApiError(e) ?? '加载已登记插件失败'
  } finally {
    sourcesLoading.value = false
  }
}

async function addSource(): Promise<void> {
  if (!newName.value.trim() || adding.value) return
  adding.value = true
  try {
    await createServerModSource(newName.value.trim(), newNotes.value.trim() || undefined)
    ElMessage.success('已登记插件')
    newName.value = ''
    newNotes.value = ''
    registerVisible.value = false
    await loadModSources()
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '添加失败')
  } finally {
    adding.value = false
  }
}

async function removeSource(name: string): Promise<void> {
  if (removingName.value || togglingName.value) return
  removingName.value = name
  try {
    if (!await confirmAction({
      title: '移除服务器插件',
      message: `移除「${name}」后，将不再接收它的施工上报。只想暂时停用时，请关闭上报开关。`,
      confirmText: '移除插件',
      danger: true,
    })) return
    await deleteServerModSource(name)
    ElMessage.success('已移除')
    await loadModSources()
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '删除失败')
  } finally {
    removingName.value = null
  }
}

async function toggleSourceEnabled(name: string, enabled: boolean): Promise<void> {
  if (togglingName.value || removingName.value) return
  togglingName.value = name
  try {
    const updated = await setServerModSourceEnabled(name, enabled)
    modSources.value = modSources.value.map((m) => (m.name === name ? updated : m))
    ElMessage.success(enabled ? '已启用' : '已停用')
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '切换失败')
  } finally {
    togglingName.value = null
  }
}

const switchPlayerUuid = ref('')
const switchVisible = ref(false)
const switchSourceType = ref<'mcdr' | 'server_mod'>('mcdr')
const switchSourceId = ref('')
const switching = ref(false)

const enabledPluginNames = computed(() => modSources.value.filter((m) => m.enabled).map((m) => m.name))

async function doSwitchServer(): Promise<void> {
  if (switching.value) return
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
  switching.value = true
  try {
    if (!await confirmAction({
      title: '切换玩家的施工上报源',
      message: `玩家 ${player_uuid} 将改由${target}统计施工，原上报源将不再生效。`,
      confirmText: '切换上报源',
    })) return
    await switchServerSource({ player_uuid, source_type, source_id })
    ElMessage.success(`已切换到${target}`)
    switchPlayerUuid.value = ''
    switchSourceType.value = 'mcdr'
    switchSourceId.value = ''
    switchVisible.value = false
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
    <section class="settings-panel source-panel" aria-labelledby="server-sources">
      <div class="panel-heading">
        <h2 id="server-sources">服务器上报源</h2>
        <el-button @click="registerVisible = true">登记插件</el-button>
      </div>
      <div class="source-row">
        <div class="source-info">
          <h3>官方 MCDR 追踪器</h3>
          <p class="pch-note">默认上报源</p>
        </div>
        <el-switch
          v-if="settings" :model-value="officialEnabled" aria-label="官方追踪器上报"
          :active-text="officialEnabled ? '已启用' : '已停用'" :disabled="!!savingKey"
          :loading="savingKey === 'official_tracker_enabled'"
          @change="(v: boolean) => toggleSetting('official_tracker_enabled', v)"
        />
        <span v-else class="pch-note">{{ settingsLoading ? '读取中' : '状态未知' }}</span>
      </div>
      <el-skeleton v-if="sourcesLoading && !modSources.length" :rows="2" animated />
      <ErrorState v-else-if="sourcesError" :message="sourcesError" @retry="loadModSources" />
      <template v-if="!sourcesError">
        <div v-for="src in modSources" :key="src.name" class="source-row">
          <div class="source-info">
            <h3>{{ src.name }}</h3>
            <p v-if="src.notes">{{ src.notes }}</p>
            <p class="pch-note">登记于 {{ formatApprovedAt(src.approved_at) }}</p>
          </div>
          <div class="source-actions">
            <el-switch
              :model-value="src.enabled" :aria-label="src.name + ' 上报'"
              :active-text="src.enabled ? '已启用' : '已停用'" :disabled="!!togglingName || !!removingName || sourcesLoading"
              :loading="togglingName === src.name" @change="(v: boolean) => toggleSourceEnabled(src.name, v)"
            />
            <el-button
              type="danger" text :aria-label="'移除插件 ' + src.name"
              :loading="removingName === src.name" :disabled="!!togglingName || !!removingName || sourcesLoading"
              @click="removeSource(src.name)"
            >移除</el-button>
          </div>
        </div>
      </template>
      <div class="source-footer">
        <p v-if="!sourcesLoading && !sourcesError && !modSources.length" class="pch-note">暂无服务端插件</p>
        <el-button @click="switchVisible = true">切换玩家上报源</el-button>
      </div>
    </section>

    <section class="settings-panel" aria-labelledby="report-settings">
      <div class="panel-heading">
        <h2 id="report-settings">上报设置</h2>
      </div>
      <el-skeleton v-if="settingsLoading" :rows="2" animated />
      <ErrorState v-else-if="settingsError" :message="settingsError" @retry="loadSettings" />
      <template v-else-if="settings">
        <div class="setting-row">
          <label for="client-mods">允许玩家客户端模组上报</label>
          <el-switch
            id="client-mods" :model-value="settings.allow_client_mods"
            :disabled="!!savingKey" :loading="savingKey === 'allow_client_mods'"
            @change="(v: boolean) => toggleSetting('allow_client_mods', v)"
          />
        </div>
        <el-form label-position="top" class="interval" @submit.prevent="saveInterval">
          <el-form-item label="追踪器上报间隔（秒）">
            <el-input-number
              v-model="intervalInput" :min="1" :step="5" :precision="0"
              controls-position="right" :disabled="!!savingKey"
            />
          </el-form-item>
          <el-button
            native-type="submit" :disabled="!canSaveInterval || !!savingKey"
            :loading="savingKey === 'report_interval_seconds'"
          >保存间隔</el-button>
        </el-form>
      </template>
    </section>
  </div>

  <el-dialog
    v-model="registerVisible" title="登记服务端插件" width="min(420px, calc(100vw - 32px))"
    :show-close="!adding" :close-on-press-escape="!adding" :close-on-click-modal="!adding"
  >
    <el-form label-position="top" :disabled="adding" @submit.prevent="addSource">
      <el-form-item label="插件名" required><el-input v-model="newName" /></el-form-item>
      <el-form-item label="备注（可选）"><el-input v-model="newNotes" /></el-form-item>
      <div class="dialog-actions">
        <el-button :disabled="adding" @click="registerVisible = false">取消</el-button>
        <el-button type="primary" native-type="submit" :disabled="!newName.trim()" :loading="adding">登记插件</el-button>
      </div>
    </el-form>
  </el-dialog>

  <el-dialog
    v-model="switchVisible" title="切换玩家上报源" width="min(420px, calc(100vw - 32px))"
    :show-close="!switching" :close-on-press-escape="!switching" :close-on-click-modal="!switching"
  >
    <el-form label-position="top" :disabled="switching" @submit.prevent="doSwitchServer">
      <el-form-item label="玩家 UUID" required><el-input v-model="switchPlayerUuid" /></el-form-item>
      <el-form-item label="上报源">
        <el-radio-group v-model="switchSourceType">
          <el-radio value="mcdr">官方追踪器</el-radio>
          <el-radio value="server_mod">服务端模组</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="switchSourceType === 'server_mod'" label="插件" required>
        <el-select v-model="switchSourceId" placeholder="选择已启用的插件" :no-data-text="sourcesError ? '插件列表加载失败' : '暂无已启用的插件'">
          <el-option v-for="n in enabledPluginNames" :key="n" :label="n" :value="n" />
        </el-select>
      </el-form-item>
      <div class="dialog-actions">
        <el-button :disabled="switching" @click="switchVisible = false">取消</el-button>
        <el-button
          type="primary" native-type="submit" :loading="switching"
          :disabled="!switchPlayerUuid.trim() || (switchSourceType === 'server_mod' && !enabledPluginNames.includes(switchSourceId))"
        >核对切换</el-button>
      </div>
    </el-form>
  </el-dialog>
</template>

<style scoped>
.settings {
  display: grid;
  gap: 16px;
  grid-template-columns: minmax(0, 1fr);
  align-content: start;
  align-items: start;
}
.settings-panel {
  padding: 16px;
  border: 1px solid var(--pch-hairline);
  border-radius: var(--pch-radius-md);
  background: var(--pch-bg-panel);
}
.panel-heading, .setting-row, .source-row, .source-actions, .source-footer, .dialog-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.panel-heading, .setting-row, .source-row { justify-content: space-between; }
.settings-panel h2, .source-info h3 { margin: 0; color: var(--pch-text-strong); font-weight: 600; }
.settings-panel h2 { font-size: var(--pch-text-md); }
.source-info h3 { font-size: var(--pch-text-base); }
.source-info { flex: 1 1 140px; min-width: 0; overflow-wrap: anywhere; }
.source-info p { margin: 4px 0 0; }
.source-row { padding: 12px 0; border-top: 1px solid var(--pch-hairline); }
.source-footer { padding-top: 8px; border-top: 1px solid var(--pch-hairline); }
.source-footer .el-button { margin-inline-start: auto; }
.source-panel .panel-heading { margin-bottom: 12px; }
.source-actions .el-button { margin: 0; }
.setting-row { padding: 12px 0; }
.interval { display: flex; flex-wrap: wrap; gap: 8px; align-items: end; border-top: 1px solid var(--pch-hairline); padding-top: 12px; }
.interval .el-form-item { margin: 0; }
.interval :deep(.el-input-number) { width: 128px; }
.dialog-actions { justify-content: end; margin-top: 16px; }
.dialog-actions .el-button { margin: 0; }
@media (min-width: 960px) {
  .settings { grid-template-columns: minmax(0, 3fr) minmax(304px, 2fr); }
}
@media (max-width: 440px) {
  .settings-panel { padding: 12px; }
  .source-actions { flex-basis: 100%; justify-content: space-between; }
}
</style>
