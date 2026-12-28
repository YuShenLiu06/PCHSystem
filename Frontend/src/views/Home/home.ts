import { onMounted, ref, shallowRef } from 'vue'

export function use_panel<T>(read: () => Promise<T>, immediate = true) {
  const data = shallowRef<T>()
  const loading = ref(false)
  const failed = ref(false)
  async function load() {
    if (loading.value) return
    loading.value = true
    failed.value = false
    try {
      data.value = await read()
    } catch {
      failed.value = true
    } finally {
      loading.value = false
    }
  }
  if (immediate) onMounted(load)
  return { data, loading, failed, load }
}

const roles: Record<string, string> = { owner: '服主', admin: '管理员', user: '玩家', player: '玩家' }
export function role_name(role: string) {
  return roles[role] ?? role
}

const date_format = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', month: 'numeric', day: 'numeric',
})
const time_format = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit',
})
export function display_date(value: string, full = false) {
  const stamp = Date.parse(value)
  return Number.isNaN(stamp) ? value : (full ? time_format : date_format).format(stamp)
}
