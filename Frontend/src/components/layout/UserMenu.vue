<script setup lang="ts">
import { computed } from 'vue'
import { ArrowDown, Check, Monitor, Moon, Sunny } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../../stores/auth'
import { useTheme, type ThemeMode } from '../../composables/useTheme'
import { resolveDisplayName } from '../../utils/identity'
import { APP_VERSION } from '../../version'

const router = useRouter()
const auth = useAuthStore()
const { mode, setThemeMode } = useTheme()
const name = computed(() => auth.account ? resolveDisplayName(auth.account, auth.player) : auth.player?.name)
const themes = {
  auto: { label: '跟随系统', icon: Monitor },
  light: { label: '浅色', icon: Sunny },
  dark: { label: '深色', icon: Moon },
} satisfies Record<ThemeMode, unknown>

function logout() {
  auth.clear()
  router.push('/auth')
}
</script>

<template>
  <div class="pch-user">
    <el-dropdown trigger="click" placement="bottom-end" @command="setThemeMode">
      <button type="button" class="theme" :aria-label="'切换外观，当前' + themes[mode].label" title="切换外观">
        <el-icon :size="18" aria-hidden="true"><component :is="themes[mode].icon" /></el-icon>
      </button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item v-for="(theme, key) in themes" :key="key" :command="key">
            <el-icon><component :is="theme.icon" /></el-icon>{{ theme.label }}
            <el-icon v-if="mode === key" class="chosen"><Check /></el-icon>
          </el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
    <el-dropdown v-if="auth.isAuthenticated" trigger="click" placement="bottom-end">
      <button type="button" class="account" :aria-label="(name || '账号') + '，打开用户菜单'">
        <span class="name">{{ name || '账号' }}</span>
        <span v-if="auth.isTemporaryAccount" class="pch-note">临时</span>
        <el-icon aria-hidden="true"><ArrowDown /></el-icon>
      </button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item @click="router.push('/me?panel=account')">账号与身份</el-dropdown-item>
          <el-dropdown-item @click="router.push('/mod-auth')">地图模组授权码</el-dropdown-item>
          <el-dropdown-item v-if="auth.isTemporaryAccount" @click="router.push('/register')">注册永久账号</el-dropdown-item>
          <el-dropdown-item divided @click="logout">退出登录</el-dropdown-item>
          <el-dropdown-item disabled>前端 v{{ APP_VERSION }}</el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
  </div>
</template>

<style scoped>
.pch-user, .theme, .account {
  display: flex;
  align-items: center;
  gap: 8px;
}

.theme, .account {
  padding: 0 8px;
  height: 40px;
  max-width: 200px;
  border: 0;
  border-radius: var(--pch-radius-md);
  background: transparent;
  color: var(--pch-text);
  font-size: var(--pch-text-base);
  cursor: pointer;
}

.theme {
  justify-content: center;
  width: 40px;
  color: var(--pch-text-muted);
}

.theme:hover, .account:hover, [aria-expanded='true'] {
  background: var(--pch-bg-raised);
  color: var(--pch-text-strong);
}

.chosen {
  margin-left: 12px;
  color: var(--pch-accent);
}

.name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 640px) {
  .account { max-width: 140px; padding: 0; }
  .pch-user { gap: 4px; }
}
@media (max-width: 440px) {
  .account { max-width: clamp(64px, 22vw, 96px); gap: 4px; }
  .pch-note { display: none; }
  .account .el-icon { flex: none; }
}
</style>
