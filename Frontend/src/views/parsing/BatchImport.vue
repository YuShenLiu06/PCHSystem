<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import type { UploadUserFile } from 'element-plus'
import { previewBatch, type BatchFilePreview, type PreviewItem } from '../../api/parsing'
import { createSheetFromItems } from '../../api/sheets'
import PageHeader from '../../components/layout/PageHeader.vue'
import { formatQty } from '../../utils/qty'
import { detectParseKind } from '../../utils/parseKind'
import { aggregateItems } from '../../utils/batchAggregate'

// mode=0 即 lock（锁定/二元备齐），与 SheetEditor 新增行默认一致
const MODE_LOCK = 0
// POST /sheets/from-items 的 items max_length=2000：聚合后种类超此禁用生成
const FROM_ITEMS_MAX = 2000
const TABLE_MAX_HEIGHT = 240

const router = useRouter()

const title = ref('')
const uploads = ref<UploadUserFile[]>([])
const selectedFiles = computed(() => uploads.value.flatMap(file => file.raw ? [file.raw] : []))
const needsReparse = ref(false)
const loading = ref(false)
const generating = ref(false)

// 解析结果（index 与 multipliers / perFile* / removedFiles 对齐）
const fileResults = ref<BatchFilePreview[]>([])
const multipliers = ref<number[]>([])
// 每文件可编辑副本（count 可改——解析纠正在源头；聚合表只读，由它驱动，避免编辑被倍数覆盖）
const perFileBlocks = ref<PreviewItem[][]>([])
const perFileContainers = ref<PreviewItem[][]>([])
const removedFiles = ref<Set<number>>(new Set())
const removedItems = ref<Set<string>>(new Set())

function errorMessage(e: unknown): string {
  if (typeof e === 'object' && e !== null && 'response' in e) {
    const resp = (e as { response?: { data?: { detail?: string } } }).response
    return resp?.data?.detail ?? '请求失败'
  }
  return '请求失败'
}

function updateFiles(files: UploadUserFile[]): void {
  const valid = files.filter(file => file.raw && detectParseKind(file.raw) !== null)
  if (valid.length !== files.length) ElMessage.warning('仅支持 .litematic 和 .nbt 文件')
  if (valid.length === uploads.value.length && valid.every((f, i) => f.uid === uploads.value[i]?.uid)) {
    if (files.length !== valid.length) uploads.value = valid
    return
  }
  uploads.value = valid
  needsReparse.value = !!valid.length && (needsReparse.value || loading.value || !!fileResults.value.length)
  fileResults.value = []
}

function onParse(): void {
  if (selectedFiles.value.length === 0) {
    ElMessage.warning('请先选择至少一个 .litematic / .nbt 文件')
    return
  }
  if (loading.value || generating.value) return
  const files = selectedFiles.value
  loading.value = true
  previewBatch(files)
    .then((data) => {
      if (files !== selectedFiles.value) return
      needsReparse.value = false
      fileResults.value = data.files
      multipliers.value = data.files.map(() => 1)
      perFileBlocks.value = data.files.map((f) =>
        f.preview ? f.preview.blocks.map((b) => ({ ...b })) : [],
      )
      perFileContainers.value = data.files.map((f) =>
        f.preview ? f.preview.container_items.map((c) => ({ ...c })) : [],
      )
      removedFiles.value = new Set()
      removedItems.value = new Set()
      const okCount = data.files.filter((f) => f.status === 'ok').length
      const errCount = data.files.length - okCount
      const parts: string[] = [`成功 ${okCount}`]
      if (errCount > 0) parts.push(`失败 ${errCount}`)
      ElMessage.success(`解析完成（${parts.join(' / ')}）`)
    })
    .catch((e: unknown) => {
      if (files === selectedFiles.value) ElMessage.error(errorMessage(e))
    })
    .finally(() => {
      loading.value = false
    })
}

// 可见文件列表：从 fileResults 派生，剔除已「移除」的 idx——removedFiles 仅过滤聚合，
// 这里同步过滤卡片显示，避免「移除该文件」后幽灵卡片仍可见/可编辑（数据视图一致）。
const visibleFiles = computed(() =>
  fileResults.value
    .map((file, idx) => ({ file, idx }))
    .filter((x) => !removedFiles.value.has(x.idx)),
)

// 聚合（只读 computed）：未移除文件 × 各自倍数（含源头 qty 纠正），扣除 removedItems
const aggregated = computed<PreviewItem[]>(() => {
  const inputs = fileResults.value
    .map((file, idx) => {
      if (removedFiles.value.has(idx) || file.status !== 'ok' || !file.preview) return null
      const edited: BatchFilePreview = {
        ...file,
        preview: {
          ...file.preview,
          blocks: perFileBlocks.value[idx] ?? file.preview.blocks,
          container_items: perFileContainers.value[idx] ?? file.preview.container_items,
        },
      }
      return { file: edited, multiplier: multipliers.value[idx] ?? 1 }
    })
    .filter((x): x is { file: BatchFilePreview; multiplier: number } => x !== null)
  const merged = aggregateItems(inputs)
  return merged.filter((r) => !removedItems.value.has(r.item_id))
})

const aggregatedTotal = computed(() => aggregated.value.reduce((s, r) => s + r.count, 0))
const overLimit = computed(() => aggregated.value.length > FROM_ITEMS_MAX)
const canGenerate = computed(() => {
  if (loading.value || generating.value || needsReparse.value || !title.value.trim()) return false
  if (aggregated.value.length === 0 || aggregated.value.some(item => !Number.isSafeInteger(item.count))) return false
  if (visibleFiles.value.some(({ file, idx }) => file.preview && !multipliers.value[idx])) return false
  if (overLimit.value) return false
  return true
})

function removeFile(idx: number): void {
  removedFiles.value = new Set(removedFiles.value).add(idx)
}

function removeAggregatedItem(id: string): void {
  removedItems.value = new Set([...removedItems.value, id])
}

// 单次生成单张项目表（无 suffix、无两段 reduce）：方块与容器物品合并为单一材料清单
function onGenerate(): void {
  if (!canGenerate.value) return
  generating.value = true
  const items = aggregated.value.map((r, i) => ({
    item_name: r.item_name,
    registry_id: r.item_id, // 透传 registry id，供游戏内一键提交精确匹配
    need_qty: r.count,
    mode: MODE_LOCK,
    sort_order: i,
  }))
  createSheetFromItems({ title: title.value.trim(), items })
    .then((created) => {
      ElMessage.success(`已生成「${created.title}」`)
      router.push(`/sheets/${created.id}`)
    })
    .catch((e: unknown) => ElMessage.error(errorMessage(e)))
    .finally(() => {
      generating.value = false
    })
}
</script>

<template>
  <PageHeader title="从投影或蓝图创建项目" />
  <div class="import-flow">
    <el-card v-loading="loading" shadow="never">
      <div class="inputs">
        <el-form label-position="top" @submit.prevent>
          <el-form-item label="项目标题">
            <el-input v-model="title" maxlength="128" placeholder="例如，北站仓库扩建" />
          </el-form-item>
          <el-button :type="fileResults.length ? 'default' : 'primary'"
            :disabled="!selectedFiles.length || generating" @click="onParse">
            {{ fileResults.length || needsReparse ? '重新解析' : '解析全部' }}
          </el-button>
        </el-form>
        <el-upload
          drag multiple :auto-upload="false" :limit="10" :disabled="generating"
          :on-exceed="() => ElMessage.warning('最多 10 个文件')"
          accept=".litematic,.nbt" :file-list="uploads" @update:file-list="updateFiles"
        >
          <span>选择文件或拖到这里</span>
          <p class="pch-note">.litematic 或 .nbt，最多 10 个文件</p>
          <template #file="{ file }">
            <div class="upload-item">
              <span>{{ file.name }}</span>
              <el-button text :aria-label="'移除文件 ' + file.name" :disabled="generating"
                @click="updateFiles(uploads.filter(item => item.uid !== file.uid))">移除</el-button>
            </div>
          </template>
        </el-upload>
      </div>
      <p v-if="needsReparse" role="status">文件已变化，请重新解析</p>
    </el-card>

    <el-card v-for="{ file, idx } in visibleFiles" :key="idx" shadow="never">
      <template #header>
        <div class="file-header">
          <h2>{{ file.filename }}</h2>
          <label v-if="file.preview" :for="'copies-' + idx">建造份数</label>
          <el-input-number v-if="file.preview" :id="'copies-' + idx" v-model="multipliers[idx]" :value-on-clear="1"
            :aria-label="file.filename + ' 建造份数'" :min="1" :precision="0" controls-position="right" />
          <el-button text @click="removeFile(idx)">从本次清单排除</el-button>
        </div>
      </template>
      <p v-if="!file.preview" class="pch-text-danger">{{ file.error || '文件解析失败' }}</p>
      <template v-else>
        <p class="pch-note">原投影共 {{ file.preview.meta.total_blocks }} 个方块，以下数量按单份填写</p>
        <template v-for="group in [
          { label: '方块', items: perFileBlocks[idx] },
          { label: '容器物品', items: perFileContainers[idx] },
        ]" :key="group.label">
          <div v-if="group.items?.length" class="materials" :style="{ maxHeight: TABLE_MAX_HEIGHT + 'px' }">
            <div class="line heading"><span>{{ group.label }}</span><span>数量</span></div>
            <div v-for="row in group.items" :key="row.item_id" class="line">
              <div>{{ row.item_name }}<small class="pch-registry">{{ row.item_id }}</small></div>
              <div class="quantity">
                <el-input-number v-model="row.count" :value-on-clear="0" :min="0" :precision="0" controls-position="right"
                  :aria-label="file.filename + ' ' + group.label + ' ' + row.item_name + ' 数量'" />
                <small class="pch-note">{{ formatQty(row.count) }}</small>
              </div>
            </div>
          </div>
        </template>
      </template>
    </el-card>

    <el-card v-if="fileResults.length" shadow="never">
      <template #header>
        <h2>合并材料清单</h2>
        <p class="pch-note">{{ aggregated.length }} 种，共 {{ aggregatedTotal }} 个（{{ formatQty(aggregatedTotal) }}），已按份数合并相同物品</p>
      </template>
      <el-alert v-if="overLimit" type="error" :closable="false"
        :title="'超过 ' + FROM_ITEMS_MAX + ' 种物品，请减少文件或移除部分材料'" />
      <p v-if="!aggregated.length" role="status">没有可用材料，可重新解析以恢复已排除的内容</p>
      <div v-else class="materials" :style="{ maxHeight: TABLE_MAX_HEIGHT + 'px' }">
        <div class="line heading"><span>物品与注册名</span><span>总数</span><span>操作</span></div>
        <div v-for="row in aggregated" :key="row.item_id" class="line">
          <div>{{ row.item_name }}<small class="pch-registry">{{ row.item_id }}</small></div>
          <div class="quantity">{{ row.count }}<small class="pch-note">{{ formatQty(row.count) }}</small></div>
          <el-button text type="danger" :aria-label="'移除' + row.item_name" @click="removeAggregatedItem(row.item_id)">移除</el-button>
        </div>
      </div>
      <template #footer>
        <el-button type="primary" :disabled="!canGenerate" :loading="generating" @click="onGenerate">用这份清单创建项目</el-button>
        <span v-if="!title.trim()" class="pch-note"> 请先填写项目标题</span>
      </template>
    </el-card>
  </div>
</template>

<style scoped>
.import-flow, .inputs { display: grid; gap: 16px; grid-template-columns: minmax(0, 1fr); }
.inputs { grid-template-columns: minmax(0, 1fr) minmax(0, 2fr); align-items: center; }
.inputs :deep(.el-upload-dragger) { padding: 28px 12px; }
.upload-item { display: flex; align-items: center; justify-content: space-between; gap: 12px; overflow-wrap: anywhere; color: var(--pch-text); }
.upload-item .el-button { min-height: 40px; }
.file-header { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.file-header h2 { margin-right: auto; overflow-wrap: anywhere; }
.materials { overflow: auto; margin-top: 12px; }
.line { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px; align-items: center; padding: 8px 4px; border-bottom: 1px solid var(--pch-hairline); overflow-wrap: anywhere; }
.line:has(> :nth-child(3)) { grid-template-columns: minmax(0, 1fr) auto 56px; }
.heading { position: sticky; top: 0; z-index: 2; background: var(--pch-bg-raised); color: var(--pch-text-muted); font-size: var(--pch-text-xs); }
.heading span:not(:first-child), .quantity { text-align: right; font-variant-numeric: tabular-nums; }
.heading span:nth-child(3) { text-align: center; }
small { display: block; }
.el-input-number { width: 120px; }
@media (max-width: 640px) {
  .inputs { grid-template-columns: minmax(0, 1fr); }
  .inputs .el-form { display: contents; }
  .inputs .el-button { order: 1; }
  .file-header h2 { width: 100%; }
  .file-header .el-button { margin-left: auto; }
  .line { gap: 8px; }
  .el-input-number { width: 104px; }
}
</style>
