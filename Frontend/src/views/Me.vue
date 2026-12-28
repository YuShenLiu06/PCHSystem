<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowLeft } from '@element-plus/icons-vue'
import { fetchMe, get_my_contributions } from '../api/identity'
import { useAuthStore } from '../stores/auth'
import { resolveDisplayName } from '../utils/identity'
import PlayerSkin from '../components/PlayerSkin.vue'
import ErrorState from '../components/feedback/ErrorState.vue'
import { use_panel, role_name } from './Home/home'
import MyConstruction from './Home/MyConstruction.vue'
import ContributionCalendar from './Home/ContributionCalendar.vue'
import RecentActivity from './Home/RecentActivity.vue'
import MyContributions from './Home/MyContributions.vue'
import RecentProjects from './Home/RecentProjects.vue'
import AccountPanel from './Home/AccountPanel.vue'
import SourceSettings from './Home/SourceSettings.vue'

const auth = useAuthStore()
const route = useRoute()
const settings = computed(() => route.query.panel === 'account')
const { data: me, failed, load } = use_panel(fetchMe)
const details = computed(() => route.query.panel === 'contributions' && !!me.value?.players.length)
const player = computed(() => me.value?.players.find(p => p.uuid === me.value?.active_uuid) ?? null)
const {
  data: summary, failed: summary_failed, loading: summary_loading, load: load_summary,
} = use_panel(get_my_contributions, false)
const selected_day = ref('')
const materials_only = computed(() => summary.value?.materials.length &&
  !summary.value.activity.some(event => event.kind === 'construction'))
watch(() => route.query.panel, () => { selected_day.value = '' })
watch([() => !!me.value?.players.length, settings], ([has_players, in_settings]) => {
  if (has_players && !in_settings) void load_summary()
})
watch(me, value => {
  if (value && auth.account?.id === value.account.id) auth.set_identity(player.value, value.account)
})
</script>

<template>
  <div class="home" :class="{ 'home--dashboard': !settings && !details && me }">
    <ErrorState v-if="failed" message="账号信息加载失败" @retry="load" />
    <p v-else-if="!me" role="status" class="pch-muted">正在读取账号信息…</p>
    <template v-else>
      <el-alert v-if="me.account.is_temporary" type="warning" title="当前是临时账号" :closable="false">
        <div class="temporary">
          <span>注册可保留当前账号记录。绑定已有账号只转移游戏身份，施工记录仍归原账号。</span>
          <RouterLink to="/register">注册永久账号</RouterLink>
          <RouterLink to="/bind/claim">绑定已有账号</RouterLink>
        </div>
      </el-alert>

      <template v-if="settings">
        <div class="settings-head">
          <RouterLink to="/me"><el-icon><ArrowLeft /></el-icon> 返回首页</RouterLink>
          <h1>账号与身份</h1>
        </div>
        <div class="settings-grid">
          <AccountPanel :me="me" @updated="me = { ...me, account: $event }" />
          <SourceSettings v-if="player" />
        </div>
      </template>

      <template v-else-if="details">
        <div class="settings-head">
          <RouterLink to="/me"><el-icon><ArrowLeft /></el-icon> 返回首页</RouterLink>
          <h1>贡献明细</h1>
        </div>
        <MyContributions :has_player="!!player" :summary="summary" :summary_loading="summary_loading"
          :summary_failed="summary_failed" @reload="load_summary" />
      </template>

      <div v-else class="dashboard">
        <header class="profile">
          <PlayerSkin :name="player?.name" portrait />
          <div class="identity">
            <h1>{{ resolveDisplayName(me.account, player) || '账号 #' + me.account.id }}</h1>
            <p class="meta">
              <span v-if="player && player.name !== resolveDisplayName(me.account, player)">{{ player.name }}</span>
              <span>{{ role_name(me.account.role) }}</span>
            </p>
          </div>
          <RouterLink to="/me?panel=account" class="account-link">账号与身份</RouterLink>
          <MyConstruction v-if="player" />
          <div v-else class="unbound">
            <p>{{ me.players.length ? '重新登录后可使用已绑定的游戏身份。' : '暂无绑定的游戏身份' }}</p>
            <RouterLink v-if="!me.players.length && !me.account.is_temporary" to="/bind/confirm">绑定游戏身份</RouterLink>
          </div>
        </header>

        <div class="overview">
          <RecentProjects />
          <section v-if="me.players.length" aria-labelledby="contribution-title">
            <div class="panel-head">
              <h2 id="contribution-title">我的贡献</h2>
              <RouterLink :to="materials_only ? '/me?panel=contributions&tab=materials' : '/me?panel=contributions'">
                查看明细
              </RouterLink>
            </div>
            <ErrorState v-if="summary_failed" :message="summary ? '未能更新贡献，以下为上次读取的内容' : '贡献汇总加载失败'"
              @retry="load_summary" />
            <ContributionCalendar v-if="summary" v-model:day="selected_day" :days="summary.daily" />
            <p v-else-if="summary_loading" role="status" class="panel-empty">正在读取贡献…</p>
          </section>
          <RecentActivity v-if="summary" v-model:day="selected_day" :summary="summary" />
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.home {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  width: 100%;
  max-width: 1216px;
  margin: 12px auto 0;
  gap: 24px;
  overflow-wrap: anywhere;
}
.home--dashboard {
  margin-block: 0;
  --profile-border: color-mix(in srgb, var(--pch-hairline) 88%, var(--pch-gray-3));
}
.dashboard {
  display: grid;
  grid-template-columns: clamp(212px, 22vw, 296px) minmax(0, 1fr);
  align-items: start;
  gap: 24px;
}
.overview { display: grid; grid-template-columns: minmax(0, 1fr); gap: 32px; }
.home :deep(.home-panel) {
  min-width: 0;
  padding: 24px;
  background: var(--pch-bg-panel);
  border: 1px solid var(--pch-hairline);
  border-radius: var(--pch-radius-md);
}
.home :deep(.panel-head), .temporary, .meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 12px;
}
.home :deep(.panel-head) { justify-content: space-between; margin-bottom: 8px; }
.home :deep(.panel-head a), .settings-head a {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  min-height: 36px;
}
.home :deep(h2) { font-weight: 600; }
.overview :deep(h2) { font-size: 16px; }
.overview :deep(.panel-head a) { font-size: var(--pch-text-sm); }
.home :deep(.pch-error) { padding: 16px; }
.home :deep(.panel-note) {
  color: var(--pch-text-muted);
  font-size: var(--pch-text-sm);
}
.home :deep(.panel-empty) { padding-block: 20px; color: var(--pch-text-muted); }

.profile, .unbound, .settings-head { display: grid; gap: 16px; }
.profile { grid-template-columns: minmax(0, 1fr); padding-top: 12px; }
.profile :deep(.portrait) { width: min(80%, 216px); height: auto; aspect-ratio: 1; justify-self: center; }
.identity h1 { font-size: 24px; }
.meta { color: var(--pch-gray-2); margin-top: 4px; }
.meta span + span { border-left: 1px solid var(--pch-hairline); padding-left: 12px; }
.account-link {
  display: grid;
  place-items: center;
  min-height: 36px;
  font-weight: 500;
  color: var(--pch-text);
  background: var(--pch-bg-raised);
  border: 1px solid var(--profile-border);
  border-radius: var(--pch-radius-md);
}
.account-link:hover { text-decoration: none; border-color: var(--pch-gray-4); }
.unbound { border-top: 1px solid var(--pch-hairline); padding-top: 16px; }
.settings-head { justify-items: start; gap: 8px; }
.settings-head a { color: var(--pch-text-muted); }
.settings-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-items: start;
  gap: 24px;
}
@media (max-width: 960px) {
  .settings-grid { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 880px) {
  .dashboard { grid-template-columns: minmax(0, 1fr); gap: 20px; }
  .profile { grid-template-columns: 64px minmax(0, 1fr) auto; align-items: center; padding-top: 0; }
  .profile > :last-child { grid-column: 1 / -1; }
  .profile :deep(.portrait) { width: 64px; }
  .identity h1 { font-size: 22px; }
  .account-link { padding-inline: 12px; min-height: 40px; }
  .overview { gap: 20px; }
  .overview :deep(.panel-head) { margin-bottom: 4px; }
  .home, .settings-grid { gap: 16px; margin-top: 0; }
  .home :deep(.home-panel) { padding: 16px; }
  .home :deep(.el-button) { min-height: 40px; }
}
@media (max-width: 440px) {
  .profile { gap: 12px; grid-template-columns: 48px minmax(0, 1fr) auto; }
  .profile :deep(.portrait) { width: 48px; }
  .identity h1 { font-size: 20px; }
  .meta span + span { display: none; }
  .account-link { border: 0; background: none; padding-inline: 0; color: var(--pch-accent); }
  .meta { font-size: var(--pch-text-sm); margin-top: 0; }
}
</style>
