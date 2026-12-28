import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'

function isAdmin(): boolean {
  const auth = useAuthStore()
  return auth.account?.role === 'admin' || auth.account?.role === 'owner'
}

// meta.narrow = 居中窄栏布局（身份类单卡片页）；meta.title = 浏览器标签页标题
export const router = createRouter({
  history: createWebHistory(),
  scrollBehavior(to, from, saved) {
    if (saved) return saved
    if (to.path !== from.path || to.query.panel !== from.query.panel) return { top: 0 }
  },
  routes: [
    // 公开路由（无需登录即可访问）
    {
      path: '/auth',
      component: () => import('../views/AuthExchange.vue'),
      meta: { public: true, narrow: true, title: '登录中' },
    },
    {
      path: '/login',
      component: () => import('../views/identity/Login.vue'),
      meta: { public: true, narrow: true, title: '登录' },
    },
    // /register 需登录（注册=临时账号转永久，须先有临时会话 JWT；未登录直访由守卫重定向 /auth，
    // 避免空 Authorization 头触发后端 401 "missing authorization"）
    {
      path: '/register',
      component: () => import('../views/identity/Register.vue'),
      meta: { narrow: true, title: '注册永久账号' },
    },
    // 以下身份相关路由均需登录（除 /auth /login 外无 meta.public）
    // /bind/confirm 需永久账号 JWT（输入游戏内 !!PCH bind 给的短码）；/bind/claim 需临时会话 JWT
    {
      path: '/bind/confirm',
      component: () => import('../views/identity/BindConfirm.vue'),
      meta: { narrow: true, title: '绑定游戏身份' },
    },
    {
      path: '/bind/claim',
      component: () => import('../views/identity/ClaimBind.vue'),
      meta: { narrow: true, title: '挂接已有账号' },
    },
    {
      path: '/mod-auth',
      component: () => import('../views/identity/ModAuth.vue'),
      meta: { narrow: true, title: '客户端模组授权' },
    },
    { path: '/me', component: () => import('../views/Me.vue'), meta: { title: '首页' } },
    {
      path: '/sheets',
      component: () => import('../views/sheets/SheetList.vue'),
      meta: { title: '项目' },
    },
    {
      path: '/sheets/:id',
      component: () => import('../views/sheets/SheetEditor.vue'),
      meta: { title: '项目详情' },
    },
    {
      path: '/parsing/batch',
      component: () => import('../views/parsing/BatchImport.vue'),
      meta: { title: '解析投影' },
    },
    {
      path: '/map',
      component: () => import('../views/worldmap/WorldMap.vue'),
      meta: { title: '全服地图', fullBleed: true },
    },
    // admin 模块（仅可见性；真实拒绝靠后端 RBAC 403，R-9/RS-2）
    {
      path: '/admin/construction',
      component: () => import('../views/admin/ConstructionSettings.vue'),
      meta: { requiresAdmin: true, title: '施工管理' },
    },
    {
      path: '/admin/scoring',
      component: () => import('../views/admin/ScoringAdmin.vue'),
      meta: { requiresAdmin: true, title: '积分管理' },
    },
    { path: '/', redirect: '/me' },
    // catch-all 兜底：错误地址此前静默空白页
    {
      path: '/:pathMatch(.*)*',
      component: () => import('../views/NotFound.vue'),
      meta: { title: '页面不存在' },
    },
  ],
})

router.beforeEach((to) => {
  const auth = useAuthStore()
  if (!to.meta.public && !auth.isAuthenticated) {
    // 未登录 → 跳 /auth，带 redirect 参数让登录后回到原页面（issue #54 bind 链接场景）
    return `/auth?redirect=${encodeURIComponent(to.fullPath)}`
  }
  // admin 守卫：非 admin/owner 访问 admin 路由 → 回 /me（后端 RBAC 仍会 403 兜底）
  if (to.meta.requiresAdmin && !isAdmin()) return '/me'
})

const TITLE_BASE = 'PCHSystem'

router.afterEach((to) => {
  const panel = to.path === '/me' ? to.query.panel : undefined
  const title = panel === 'account' ? '账号与身份' : panel === 'contributions' ? '贡献明细' : to.meta.title
  document.title = title ? `${title} · ${TITLE_BASE}` : TITLE_BASE
})
