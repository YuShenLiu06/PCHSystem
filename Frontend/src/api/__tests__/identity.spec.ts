import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// Mock utils/http 模块
vi.mock('../../utils/http', () => ({
  http: {
    get: vi.fn(),
    post: vi.fn(),
  },
}))

import { http } from '../../utils/http'
import {
  exchangeToken,
  passwordLogin,
  fetchMe,
  register,
  getMyAccount,
  issueBindCode,
  confirmBind,
  claimBind,
  issueModAuthCode,
  parseModLoopbackPort,
  buildModLoopbackUrl,
} from '../../api/identity'

const mocked = http as unknown as {
  get: ReturnType<typeof vi.fn>
  post: ReturnType<typeof vi.fn>
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  vi.restoreAllMocks()
})

// Fixtures
const playerBrief = { uuid: 'uuid-123', name: 'Steve', role: 'player' }
const accountBrief = { id: 1, is_temporary: false, username: 'steve', role: 'user' }
const authResponse = {
  access_token: 'acc',
  refresh_token: 'ref',
  token_type: 'Bearer' as const,
  player: playerBrief,
  account: accountBrief,
}

describe('identity API client', () => {
  describe('exchangeToken', () => {
    it('POST /auth/exchange 带 token', async () => {
      mocked.post.mockResolvedValue({ data: authResponse })
      const result = await exchangeToken('one-time-token')
      expect(mocked.post).toHaveBeenCalledWith('/auth/exchange', { token: 'one-time-token' })
      expect(result).toEqual(authResponse)
    })
  })

  describe('passwordLogin', () => {
    it('POST /auth/login 带 username + password', async () => {
      mocked.post.mockResolvedValue({ data: authResponse })
      const result = await passwordLogin('steve', 'password123')
      expect(mocked.post).toHaveBeenCalledWith('/auth/login', { username: 'steve', password: 'password123' })
      expect(result).toEqual(authResponse)
    })
  })

  describe('fetchMe', () => {
    it('GET /me 返回账号 + 玩家列表 + active_uuid', async () => {
      const meResponse = {
        account: accountBrief,
        players: [playerBrief],
        active_uuid: 'uuid-123',
      }
      mocked.get.mockResolvedValue({ data: meResponse })
      const result = await fetchMe()
      expect(mocked.get).toHaveBeenCalledWith('/me')
      expect(result).toEqual(meResponse)
    })
  })

  describe('register', () => {
    it('POST /web-accounts/register 带 username + password', async () => {
      mocked.post.mockResolvedValue({ data: authResponse })
      const result = await register('newuser', 'pass12345')
      expect(mocked.post).toHaveBeenCalledWith('/web-accounts/register', {
        username: 'newuser',
        password: 'pass12345',
      })
      expect(result).toEqual(authResponse)
    })
  })

  describe('getMyAccount', () => {
    it('GET /web-accounts/me 返回账号 + 玩家列表', async () => {
      const myAccountResponse = {
        account: accountBrief,
        players: [playerBrief],
      }
      mocked.get.mockResolvedValue({ data: myAccountResponse })
      const result = await getMyAccount()
      expect(mocked.get).toHaveBeenCalledWith('/web-accounts/me')
      expect(result).toEqual(myAccountResponse)
    })
  })

  describe('issueBindCode', () => {
    it('POST /bind/issue 返回 short_code + expires_in', async () => {
      const bindCodeResponse = { short_code: 'ABC123', expires_in: 300 }
      mocked.post.mockResolvedValue({ data: bindCodeResponse })
      const result = await issueBindCode()
      expect(mocked.post).toHaveBeenCalledWith('/bind/issue')
      expect(result).toEqual(bindCodeResponse)
    })
  })

  describe('confirmBind', () => {
    it('POST /bind/confirm 带 short_code', async () => {
      const bindResult = { player: playerBrief, account: accountBrief }
      mocked.post.mockResolvedValue({ data: bindResult })
      const result = await confirmBind('ABC123')
      expect(mocked.post).toHaveBeenCalledWith('/bind/confirm', { short_code: 'ABC123' })
      expect(result).toEqual(bindResult)
    })
  })

  describe('claimBind', () => {
    it('POST /bind/claim 带 username + password', async () => {
      mocked.post.mockResolvedValue({ data: authResponse })
      const result = await claimBind('steve', 'password123')
      expect(mocked.post).toHaveBeenCalledWith('/bind/claim', { username: 'steve', password: 'password123' })
      expect(result).toEqual(authResponse)
    })
  })
})

describe('模组授权码', () => {
  it('issueModAuthCode POST /auth/mod-code 带 mod_id 与 ttl', async () => {
    mocked.post.mockResolvedValueOnce({ data: { code: 'PCH-ABCD-EFGH', mod_id: 'voxelmap', expires_in: 120, expires_at: 'x' } })
    const r = await issueModAuthCode('voxelmap', 120)
    expect(mocked.post).toHaveBeenCalledWith('/auth/mod-code', { mod_id: 'voxelmap', ttl_seconds: 120 })
    expect(r.code).toBe('PCH-ABCD-EFGH')
  })

  it('parseModLoopbackPort 只接受 1024-65535 的纯数字端口', () => {
    expect(parseModLoopbackPort('55754')).toBe(55754)
    expect(parseModLoopbackPort('80')).toBeNull()
    expect(parseModLoopbackPort('70000')).toBeNull()
    expect(parseModLoopbackPort('5000; rm')).toBeNull()
    expect(parseModLoopbackPort(undefined)).toBeNull()
  })

  it('buildModLoopbackUrl 固定回环 127.0.0.1 并编码参数', () => {
    const url = buildModLoopbackUrl(55754, 'PCH-ABCD-EFGH', 'st1', 'http://h/mod-auth?done=1')
    expect(url.startsWith('http://127.0.0.1:55754/callback?')).toBe(true)
    const q = new URL(url).searchParams
    expect(q.get('code')).toBe('PCH-ABCD-EFGH')
    expect(q.get('state')).toBe('st1')
    expect(q.get('return_to')).toBe('http://h/mod-auth?done=1')
  })
})
