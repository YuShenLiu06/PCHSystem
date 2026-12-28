<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowDown } from '@element-plus/icons-vue'
import { useCompactLayout } from '../../composables/useCompactLayout'
import { ElMessage, ElMessageBox } from 'element-plus'
import { getMyConstruction, leaveConstruction } from '../../api/construction'
import ErrorState from '../../components/feedback/ErrorState.vue'
import { extractApiError } from '../../utils/error'
import { display_date, use_panel } from './home'

const { data, failed, load } = use_panel(getMyConstruction)
const active = computed(() => data.value?.active)
const leaving = ref(false)
const compact = useCompactLayout(720)

async function leave() {
  if (leaving.value || !active.value?.sheet_id) return
  const target = active.value.sheet_id
  const title = active.value.sheet_title || '项目 #' + target
  try {
    await ElMessageBox.confirm(
      '已有贡献会保留。新放置的方块不再自动计入。',
      `退出“${title}”的施工？`,
      {
        confirmButtonText: '退出施工',
        confirmButtonType: 'danger',
        cancelButtonText: '取消',
        showClose: false,
        autofocus: false,
      },
    )
  } catch {
    return
  }
  leaving.value = true
  try {
    data.value = await getMyConstruction()
    if (data.value.active.sheet_id !== target) {
      ElMessage.info('施工项目已变更，请核对当前项目后再操作。')
      return
    }
    data.value = await leaveConstruction()
    ElMessage.success('已退出施工项目')
  } catch (e) {
    ElMessage.error(extractApiError(e) ?? '退出失败')
  } finally {
    leaving.value = false
  }
}
</script>

<template>
  <section class="current" aria-labelledby="current-title">
    <div>
      <p id="current-title" class="panel-note">当前施工项目</p>
      <ErrorState v-if="failed" message="当前施工项目加载失败" @retry="load" />
      <p v-else-if="!active" role="status">正在读取施工项目…</p>
      <template v-else-if="active.sheet_id">
        <h2>{{ active.sheet_title || '项目 #' + active.sheet_id }}</h2>
        <p class="panel-note">
          <span v-if="active.joined_at" :title="display_date(active.joined_at, true)">{{ display_date(active.joined_at) }} </span>
          {{ active.join_source === 'auto' ? '认领或上交后自动加入' : '手动加入' }}
        </p>
      </template>
      <p v-else>尚未加入施工</p>
    </div>
    <div v-if="active" class="actions" :class="{ split: compact && active.sheet_id }">
      <el-button v-if="active.sheet_id && !compact" link :loading="leaving" @click="leave">退出施工</el-button>
      <RouterLink :to="active.sheet_id ? '/sheets/' + active.sheet_id : '/sheets'" class="open">
        {{ active.sheet_id ? '进入项目' : '浏览项目' }}
      </RouterLink>
      <el-dropdown v-if="active.sheet_id && compact" trigger="click" placement="bottom-end" @command="leave">
        <button type="button" class="toggle" aria-label="当前施工操作" :disabled="leaving">
          <el-icon aria-hidden="true"><ArrowDown /></el-icon>
        </button>
        <template #dropdown>
          <el-dropdown-menu><el-dropdown-item command="leave">退出施工</el-dropdown-item></el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>
  </section>
</template>

<style scoped>
.current, .actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 16px;
}
.current {
  display: grid;
  border-top: 1px solid var(--pch-hairline);
  margin-top: 4px;
  padding-top: 20px;
}
.current > div:first-child { flex: 1 1 180px; display: grid; gap: 4px; }
.current h2 { font-size: var(--pch-text-lg); }
.actions { flex-direction: row-reverse; justify-content: flex-end; }
.open {
  padding: 8px 20px;
  background: var(--pch-accent);
  color: var(--pch-text-invert);
  border-radius: var(--pch-radius-md);
  font-weight: 500;
  transition: background-color var(--pch-dur-fast) var(--pch-ease);
}
.open:hover { text-decoration: none; background: var(--el-color-primary-dark-2); }
@media (max-width: 880px) {
  .current { display: flex; padding: 12px 0 0; gap: 8px; margin: 0; }
  .current > div:first-child { flex-basis: 116px; }
  .current h2 { font-size: var(--pch-text-md); }
  .current h2 + .panel-note { display: none; }
  .actions { flex-direction: row; gap: 12px; margin-left: auto; }
  .open { padding-inline: 12px; }
  .split { gap: 0; }
  .split .open { border-radius: var(--pch-radius-md) 0 0 var(--pch-radius-md); line-height: 24px; }
  .toggle {
    display: grid;
    place-items: center;
    width: 36px;
    height: 40px;
    padding: 0;
    border: 0;
    border-left: 1px solid color-mix(in srgb, var(--pch-text-invert) 36%, transparent);
    border-radius: 0 var(--pch-radius-md) var(--pch-radius-md) 0;
    background: var(--pch-accent);
    color: var(--pch-text-invert);
    cursor: pointer;
  }
}
</style>
