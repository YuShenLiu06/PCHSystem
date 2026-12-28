import { extractApiError } from '../../utils/error'
import { isNoBackendError } from '../../utils/http-error'

export function identity_error(error: unknown, fallback: string): string {
  if (isNoBackendError(error)) return '暂时无法连接服务器，请稍后重试。'

  const detail = extractApiError(error)
  if (typeof detail !== 'string') return fallback
  if (detail === 'invalid credentials') return '用户名或密码有误，请重试。'
  if (detail.startsWith('too many login attempts')) return '尝试次数过多，请稍后重试。'
  if (detail.includes('already taken') || detail.includes('web_accounts_username')) {
    return '用户名已被占用，请换一个。'
  }
  if (detail === 'account already permanent') return '当前账号已注册，可以使用用户名和密码登录。'
  if (detail === 'temporary accounts cannot bind players') return '请先注册永久账号，再绑定游戏身份。'
  if (detail === 'invalid or expired code') return '绑定码无效或已过期，请在游戏内获取新码。'
  return /[\u4e00-\u9fff]/u.test(detail) ? detail : fallback
}

export function identity_redirect(value: unknown): string | undefined {
  if (typeof value !== 'string' || !value.startsWith('/') || value.startsWith('//')) return undefined
  try {
    const origin = window.location.origin
    if (new URL(value, origin).origin === origin) return value
  } catch {
    return undefined
  }
}
