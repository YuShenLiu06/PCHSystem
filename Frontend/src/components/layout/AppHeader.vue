<script setup lang="ts">
// 顶栏：徽标 + 导航 + 用户区；≤1024px 折叠为抽屉（拍板方案）。
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import BrandLogo from '../BrandLogo.vue'
import AppNav from './AppNav.vue'
import UserMenu from './UserMenu.vue'
import { Close } from '@element-plus/icons-vue'
import { useAuthStore } from '../../stores/auth'

const route = useRoute()
const auth = useAuthStore()
const drawerOpen = ref(false)

// 路由变化关抽屉（点导航项后不残留）
watch(() => route.fullPath, () => (drawerOpen.value = false))
</script>

<template>
  <header class="pch-header">
    <div class="pch-header__inner">
      <!-- 汉堡键只在有导航可展开时出现（未登录页无导航项） -->
      <button
        v-if="auth.isAuthenticated"
        type="button"
        class="pch-burger"
        aria-label="打开导航"
        :aria-expanded="drawerOpen"
        @click="drawerOpen = true"
      >
        <svg aria-hidden="true" viewBox="0 0 20 20" width="20" height="20" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">
          <path d="M3 5h14M3 10h14M3 15h14" />
        </svg>
      </button>

      <RouterLink to="/me" class="pch-header__brand" aria-label="PCHSystem 首页">
        <BrandLogo :height="32" />
      </RouterLink>

      <AppNav v-if="auth.isAuthenticated" class="pch-header__nav" />
      <span v-else class="pch-header__spacer" />

      <div class="pch-header__tail">
        <UserMenu />
      </div>
    </div>

    <el-drawer
      v-if="auth.isAuthenticated"
      v-model="drawerOpen"
      direction="ltr"
      size="264px"
      :with-header="false"
      title="站点导航"
      append-to-body
      class="pch-drawer"
    >
      <div class="pch-drawer__head">
        <BrandLogo :height="28" />
        <button type="button" class="pch-burger" aria-label="关闭导航" @click="drawerOpen = false">
          <el-icon :size="18" aria-hidden="true"><Close /></el-icon>
        </button>
      </div>
      <AppNav vertical @navigate="drawerOpen = false" />
    </el-drawer>
  </header>
</template>

<style scoped>
.pch-header {
  position: sticky;
  top: 0;
  z-index: 200;
  background-color: var(--pch-bg-panel);
  border-bottom: 1px solid var(--pch-hairline);
}

.pch-header__inner {
  display: flex;
  align-items: center;
  gap: var(--pch-space-3);
  height: calc(var(--pch-header-h) - 1px);
  max-width: var(--pch-content-max);
  margin: 0 auto;
  padding: 0 var(--pch-page-gutter);
}

.pch-header__brand {
  display: flex;
  align-items: center;
  flex: 0 0 auto;
}

.pch-header__brand:hover {
  text-decoration: none;
}

.pch-header__nav {
  flex: 1 1 auto;
  margin-left: var(--pch-space-3);
}

/* 未登录时占位，把用户区推到右侧 */
.pch-header__spacer {
  flex: 1 1 auto;
}

.pch-header__tail {
  display: flex;
  align-items: center;
  gap: var(--pch-space-3);
  margin-left: auto;
}

.pch-burger {
  display: none;
  width: 40px;
  height: 40px;
  padding: 0;
  border: 0;
  border-radius: var(--pch-radius-md);
  background-color: transparent;
  color: var(--pch-text);
  cursor: pointer;
}

.pch-drawer__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--pch-hairline);
  margin-bottom: var(--pch-space-3);
}

@media (max-width: 1024px) {
  .pch-header__inner {
    padding-inline: var(--pch-page-gutter);
    gap: var(--pch-space-2);
  }

  .pch-burger {
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  .pch-header__nav {
    display: none;
  }

  .pch-header__brand :deep(img) {
    width: 116px;
    height: auto;
  }

  .pch-burger {
    margin-left: -8px;
  }
}
@media (max-width: 360px) {
  .pch-header__brand :deep(img) { width: 112px; }
}
</style>
