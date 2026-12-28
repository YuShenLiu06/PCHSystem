import { http } from '../utils/http'

// 与 Backend/app/schemas 对齐的 TS 类型

/** 账号简要信息 */
export interface AccountBrief {
  id: number
  is_temporary: boolean
  username: string | null
  display_name: string | null
  role: string
}

/** 玩家简要信息 */
export interface PlayerBrief {
  uuid: string
  name: string
  role: string
}

/** 认证响应（exchange / login / register / claim-bind 共用 shape）
 *  player 与后端 TokenExchangeResponse 对齐为可空（register/claim 边界场景、
 *  无绑定玩家的托管管理账号登录均无 player）；消费方须 null guard 后再读 .name。 */
export interface AuthResponse {
  access_token: string
  refresh_token: string
  token_type: 'Bearer'
  player: PlayerBrief | null
  account: AccountBrief
}

/** /me 响应（active_uuid 可空：无绑定玩家的托管管理账号，issue #74） */
export interface MeResponse {
  account: AccountBrief
  players: PlayerBrief[]
  active_uuid: string | null
}

/** /web-accounts/me 响应 */
export interface MyAccountResponse {
  account: AccountBrief
  players: PlayerBrief[]
}

/** 绑定短码响应 */
export interface BindCodeResponse {
  short_code: string
  expires_in: number
  bind_url?: string
}

/** 绑定确认响应 */
export interface BindResultResponse {
  player: PlayerBrief
  account: AccountBrief
}

/** 一次性客户端模组授权码响应（POST /auth/mod-code） */
export interface ModAuthCodeResponse {
  code: string
  mod_id: string
  expires_in: number
  expires_at: string
}

/** POST /auth/exchange —— 一次性 token 换 JWT pair */
export async function exchangeToken(token: string): Promise<AuthResponse> {
  const { data } = await http.post<AuthResponse>('/auth/exchange', { token })
  return data
}

/** POST /auth/login —— 用户名密码登录 */
export async function passwordLogin(username: string, password: string): Promise<AuthResponse> {
  const { data } = await http.post<AuthResponse>('/auth/login', { username, password })
  return data
}

/** POST /auth/refresh —— 用 refresh token 续签，返回新 JWT pair（滑动 7 天，#42）
 *  由 utils/http.ts 的 401 拦截器调用（access 过期自动续签 + 重放），业务代码通常不直接调。 */
export async function refreshToken(refreshToken: string): Promise<AuthResponse> {
  const { data } = await http.post<AuthResponse>('/auth/refresh', { refresh_token: refreshToken })
  return data
}

/** GET /me —— 取当前身份信息（账号 + 绑定的玩家列表 + 当前激活 uuid） */
export async function fetchMe(): Promise<MeResponse> {
  const { data } = await http.get<MeResponse>('/me')
  return data
}

/** POST /web-accounts/register —— 注册永久账号（临时会话转正） */
export async function register(username: string, password: string): Promise<AuthResponse> {
  const { data } = await http.post<AuthResponse>('/web-accounts/register', { username, password })
  return data
}

/** GET /web-accounts/me —— 取账号详情（含绑定玩家列表） */
export async function getMyAccount(): Promise<MyAccountResponse> {
  const { data } = await http.get<MyAccountResponse>('/web-accounts/me')
  return data
}

/** PATCH /web-accounts/me —— 设置自定义昵称（display_name，sheets 三端显示名主源） */
export async function updateMyDisplayName(displayName: string): Promise<MyAccountResponse> {
  const { data } = await http.patch<MyAccountResponse>('/web-accounts/me', {
    display_name: displayName,
  })
  return data
}

/** POST /bind/issue —— 申请绑定短码 */
export async function issueBindCode(): Promise<BindCodeResponse> {
  const { data } = await http.post<BindCodeResponse>('/bind/issue')
  return data
}

/** POST /bind/confirm —— 确认绑定（输入游戏内 !!PCH bind 给的短码） */
export async function confirmBind(shortCode: string): Promise<BindResultResponse> {
  const { data } = await http.post<BindResultResponse>('/bind/confirm', { short_code: shortCode })
  return data
}

/** POST /bind/claim —— 临时会话下绑定到已有永久账号 */
export async function claimBind(username: string, password: string): Promise<AuthResponse> {
  const { data } = await http.post<AuthResponse>('/bind/claim', { username, password })
  return data
}

/** POST /auth/mod-code —— 签发一次性客户端模组授权码（支持临时与永久账号） */
export async function issueModAuthCode(
  modId = 'voxelmap',
  ttlSeconds = 300,
): Promise<ModAuthCodeResponse> {
  const { data } = await http.post<ModAuthCodeResponse>('/auth/mod-code', {
    mod_id: modId,
    ttl_seconds: ttlSeconds,
  })
  return data
}

/** 解析并校验合法的本机回环回调端口（仅允许非特权端口 1024-65535） */
export function parseModLoopbackPort(raw: unknown): number | null {
  if (typeof raw !== 'string' || !/^\d{4,5}$/.test(raw)) return null
  const port = Number(raw)
  return Number.isInteger(port) && port >= 1024 && port <= 65535 ? port : null
}

/** 构造本机 127.0.0.1 临时回调地址（仅携带短时一次性授权码与防伪 state） */
export function buildModLoopbackUrl(
  port: number,
  code: string,
  state: string,
  returnTo?: string,
): string {
  const params = new URLSearchParams({ code, state })
  if (returnTo) {
    params.set('return_to', returnTo)
  }
  return `http://127.0.0.1:${port}/callback?${params.toString()}`
}

export interface MyContributions {
  daily: { day: string; net_blocks: number; activity_count: number }[]
  activity: {
    day: string
    kind: 'construction' | 'materials' | 'joined'
    sheet_id: number
    sheet_title: string
  }[]
  materials: {
    sheet_id: number
    sheet_title: string
    item_name: string
    quantity: number
    row_updated_at: string
  }[]
}

export async function get_my_contributions(day?: string): Promise<MyContributions> {
  const { data } = await http.get<MyContributions>('/me/contributions', { params: { days: day ? 1 : 365, day } })
  return data
}

export async function get_home_pins(): Promise<number[]> {
  const { data } = await http.get<{ sheet_ids: number[] }>('/me/pins')
  return data.sheet_ids
}

export async function save_home_pins(sheet_ids: number[]): Promise<number[]> {
  const { data } = await http.put<{ sheet_ids: number[] }>('/me/pins', { sheet_ids })
  return data.sheet_ids
}

export interface ProjectProgress {
  sheet_id: number
  status: 'collecting' | 'constructing'
  completed: number
  required: number
}

export async function get_project_progress(sheet_ids: number[]): Promise<ProjectProgress[]> {
  const params = new URLSearchParams()
  for (const id of sheet_ids) params.append('sheet_ids', String(id))
  const { data } = await http.get<ProjectProgress[]>('/me/project-progress', { params })
  return data
}
