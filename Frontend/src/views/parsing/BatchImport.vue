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
import { extractApiError } from '../../utils/error'

// mode=0 即 lock（锁定/二元备齐），与 SheetEditor 新增行默认一致
const MODE_LOCK = 0
// POST /sheets/from-items 的 items max_length=2000：聚合后种类超此禁用生成
const FROM_ITEMS_MAX = 2000

const router = useRouter()

const title = ref('')
const uploads = ref<UploadUserFile[]>([])
const selectedFiles = computed(() => uploads.value.flatMap(file => file.raw ? [file.raw] : []))
const needsReparse = ref(false)
const loading = ref(false)
const generating = ref(false)
const parseError = ref('')
const createError = ref('')

// 解析结果（index 与 multipliers / perFile* / removedFiles 对齐）
const fileResults = ref<BatchFilePreview[]>([])
const multipliers = ref<number[]>([])
// 每文件可编辑副本（count 可改——解析纠正在源头；聚合表只读，由它驱动，避免编辑被倍数覆盖）
const perFileBlocks = ref<PreviewItem[][]>([])
const perFileContainers = ref<PreviewItem[][]>([])
const removedFiles = ref<Set<number>>(new Set())
const removedItems = ref<Set<string>>(new Set())

function updateFiles(files: UploadUserFile[]): void {
  const valid = files.filter(file => file.raw && detectParseKind(file.raw) !== null)
  if (valid.length !== files.length) ElMessage.warning('仅支持 .litematic 和 .nbt 文件')
  if (valid.length === uploads.value.length && valid.every((f, i) => f.uid === uploads.value[i]?.uid)) {
    if (files.length !== valid.length) uploads.value = valid
    return
  }
  uploads.value = valid
  parseError.value = ''
  createError.value = ''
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
  parseError.value = ''
  createError.value = ''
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
    })
    .catch((e: unknown) => {
      if (files === selectedFiles.value) parseError.value = extractApiError(e) ?? '解析失败，请重试。'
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
const unsafeCount = computed(() => aggregated.value.some(item => !Number.isSafeInteger(item.count)))
const canGenerate = computed(() => {
  if (loading.value || generating.value || needsReparse.value || !title.value.trim()) return false
  if (aggregated.value.length === 0 || unsafeCount.value) return false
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
  createError.value = ''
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
    .catch((e: unknown) => { createError.value = extractApiError(e) ?? '创建失败，请重试。' })
    .finally(() => {
      generating.value = false
    })
}
</script>

<template>
  <PageHeader title="投影解析">
    <template #meta>
      <p class="pch-note">提取投影或蓝图的材料清单并创建项目。</p>
    </template>
  </PageHeader>

  <div class="import-flow">
    <section class="import-upload" aria-label="选择投影或蓝图">
      <el-upload
        drag multiple :auto-upload="false" :limit="10" :disabled="generating"
        :on-exceed="() => ElMessage.warning('最多 10 个文件')"
        accept=".litematic,.nbt" :file-list="uploads" @update:file-list="updateFiles"
      >
        <span class="upload-label">选择或拖入文件</span>
        <p class="pch-note">.litematic 或 .nbt，最多 10 个文件</p>
        <template #file="{ file }">
          <div class="upload-item">
            <span>{{ file.name }}</span>
            <el-button
              text :aria-label="'移除文件 ' + file.name" :disabled="generating"
              @click="updateFiles(uploads.filter(item => item.uid !== file.uid))"
            >移除</el-button>
          </div>
        </template>
      </el-upload>
      <p v-if="parseError" class="notice pch-text-danger" role="alert">{{ parseError }}</p>
      <p v-else-if="needsReparse" class="notice pch-note" role="status">文件已变化，请重新解析。</p>
      <div v-if="selectedFiles.length" class="parse-actions">
        <el-button
          :type="fileResults.length ? 'default' : 'primary'" :loading="loading"
          :disabled="generating" @click="onParse"
        >
          {{ fileResults.length || needsReparse ? '重新解析' : '解析文件' }}
        </el-button>
      </div>
    </section>

    <div v-if="fileResults.length" class="import-results">
      <section class="import-panel file-results" aria-labelledby="parsed-files">
        <div class="panel-header">
          <h2 id="parsed-files">文件明细</h2>
          <span v-if="visibleFiles.length < fileResults.length" class="pch-note" role="status">
            已排除 {{ fileResults.length - visibleFiles.length }} 个文件
          </span>
        </div>
        <p v-if="visibleFiles.length === 0" class="pch-note">文件已全部排除。重新解析可恢复。</p>
        <article v-for="{ file, idx } in visibleFiles" :key="idx" class="file-result">
          <h3>{{ file.filename }}</h3>
          <p v-if="!file.preview" class="pch-text-danger">{{ file.error || '文件解析失败' }}</p>
          <div class="file-actions">
            <label v-if="file.preview" :for="'copies-' + idx">建造份数</label>
            <el-input-number
              v-if="file.preview" :id="'copies-' + idx" v-model="multipliers[idx]" :value-on-clear="1"
              :aria-label="file.filename + ' 建造份数'" :min="1" :precision="0" controls-position="right"
              :disabled="generating"
            />
            <el-button
              text :disabled="generating" :aria-label="'从本次清单排除 ' + file.filename" @click="removeFile(idx)"
            >排除</el-button>
          </div>
          <details v-if="file.preview" class="file-details">
            <summary>查看或修改单份材料</summary>
            <p class="pch-note">原文件含 {{ file.preview.meta.total_blocks }} 个方块</p>
            <template v-for="group in [
              { label: '方块', items: perFileBlocks[idx] },
              { label: '容器物品', items: perFileContainers[idx] },
            ]" :key="group.label">
              <div v-if="group.items?.length" class="materials">
                <div class="line heading"><span>{{ group.label }}</span><span>数量</span></div>
                <div v-for="row in group.items" :key="row.item_id" class="line">
                  <div>{{ row.item_name }}<small class="pch-registry">{{ row.item_id }}</small></div>
                  <div class="quantity">
                    <el-input-number
                      v-model="row.count" :value-on-clear="0" :min="0" :precision="0" controls-position="right"
                      :aria-label="file.filename + ' ' + group.label + ' ' + row.item_name + ' 数量'" :disabled="generating"
                    />
                    <small v-if="row.count >= 64" class="pch-note">{{ formatQty(row.count) }}</small>
                  </div>
                </div>
              </div>
            </template>
          </details>
        </article>
      </section>

      <section class="import-panel result-panel" aria-labelledby="merged-materials">
        <div class="panel-header">
          <h2 id="merged-materials">合并材料清单</h2>
          <span class="pch-note" role="status">{{ aggregated.length }} 种 · {{ aggregatedTotal }} 个</span>
        </div>
        <p v-if="overLimit" class="notice pch-text-danger" role="alert">
          超过 {{ FROM_ITEMS_MAX }} 种物品，请排除部分文件或材料。
        </p>
        <p v-if="unsafeCount" class="notice pch-text-danger" role="alert">
          材料数量过大，请减少建造份数或调整单份数量。
        </p>
        <p v-if="!aggregated.length" class="pch-note">没有可用材料。重新解析可恢复已排除的内容。</p>
        <div v-else class="materials merged-materials">
          <div class="line heading"><span>物品</span><span>总数</span><span>操作</span></div>
          <div v-for="row in aggregated" :key="row.item_id" class="line">
            <div>{{ row.item_name }}<small class="pch-registry">{{ row.item_id }}</small></div>
            <div class="quantity">
              {{ row.count }}<small v-if="row.count >= 64" class="pch-note">{{ formatQty(row.count) }}</small>
            </div>
            <el-button
              text :aria-label="'排除材料 ' + row.item_name" :disabled="generating" @click="removeAggregatedItem(row.item_id)"
            >排除</el-button>
          </div>
        </div>
        <el-form v-if="aggregated.length" label-position="top" class="create-project" @submit.prevent="onGenerate">
          <el-form-item label="项目标题" required>
            <el-input v-model="title" maxlength="128" :disabled="generating" />
          </el-form-item>
          <el-button type="primary" native-type="submit" :disabled="!canGenerate" :loading="generating">创建项目</el-button>
        </el-form>
        <p v-if="createError" class="notice pch-text-danger" role="alert">{{ createError }}</p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.import-flow, .import-results {
  display: grid;
  gap: 16px;
  align-items: start;
  grid-template-columns: minmax(0, 1fr);
}
.import-panel {
  min-width: 0;
  background: var(--pch-bg-panel);
  border: 1px solid var(--pch-hairline);
  border-radius: var(--pch-radius-md);
  padding: 16px;
}
.panel-header, .file-actions, .upload-item {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.panel-header, .upload-item { justify-content: space-between; }
.panel-header { margin-bottom: 12px; }
.panel-header h2, .file-result h3 {
  margin: 0;
  color: var(--pch-text-strong);
  font-size: var(--pch-text-base);
  font-weight: 600;
  overflow-wrap: anywhere;
}
.panel-header h2 { font-size: var(--pch-text-md); }
.import-upload :deep(.el-upload-dragger) { padding: 20px 12px; background: var(--pch-bg-panel); }
.parse-actions { display: flex; justify-content: end; margin-top: 8px; }
.upload-label { color: var(--pch-text-strong); font-weight: 600; }
.upload-item > span { min-width: 0; overflow-wrap: anywhere; }
.upload-item .el-button, .file-actions .el-button, .materials .el-button { min-height: 36px; }
.notice { margin-top: 12px; overflow-wrap: anywhere; }
.file-result { display: grid; gap: 8px; padding: 12px 0; border-top: 1px solid var(--pch-hairline); }
.file-result:last-child { padding-bottom: 0; }
.file-details summary { cursor: pointer; min-height: 36px; padding: 8px 0; color: var(--pch-accent); }
.file-actions .el-button { margin-left: auto; }
.materials { max-height: 240px; overflow: auto; margin-top: 8px; }
.merged-materials { max-height: 400px; }
.line {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
  align-items: center;
  padding: 8px 4px;
  border-bottom: 1px solid var(--pch-hairline);
  overflow-wrap: anywhere;
}
.merged-materials .line { grid-template-columns: minmax(0, 1fr) auto 56px; }
.heading {
  position: sticky;
  top: 0;
  z-index: 2;
  background: var(--pch-bg-raised);
  color: var(--pch-text-muted);
  font-size: var(--pch-text-xs);
}
.heading span:not(:first-child), .quantity { text-align: right; font-variant-numeric: tabular-nums; }
.heading span:nth-child(3) { text-align: center; }
small { display: block; }
.el-input-number { width: 104px; }
.create-project { display: flex; align-items: end; gap: 12px; margin-top: 16px; }
.create-project .el-form-item { flex: 1; min-width: 0; margin: 0; }
@media (min-width: 1000px) {
  .import-results { grid-template-columns: minmax(280px, 2fr) minmax(0, 3fr); }
}
@media (max-width: 440px) {
  .import-panel { padding: 12px; }
  .create-project { display: grid; }
}
</style>
