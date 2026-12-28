import { defineStore } from 'pinia'
import { useSheetStore } from './sheet'
import type { AccountBrief, PlayerBrief } from '../api/identity'

interface AuthState {
  accessToken: string
  refreshToken: string
  player: PlayerBrief | null
  account: AccountBrief | null
}

export const useAuthStore = defineStore('auth', {
  state: (): AuthState => ({
    accessToken: localStorage.getItem('access_token') ?? '',
    refreshToken: localStorage.getItem('refresh_token') ?? '',
    player: JSON.parse(localStorage.getItem('player') ?? 'null') as PlayerBrief | null,
    account: JSON.parse(localStorage.getItem('account') ?? 'null') as AccountBrief | null,
  }),
  getters: {
    isAuthenticated: (s) => !!s.accessToken,
    isTemporaryAccount: (s) => !!s.account?.is_temporary,
  },
  actions: {
    // player 可空：无绑定玩家的托管管理账号（ADMIN_* 环境同步，owner）登录时为 null
    set(
      tokens: { access_token: string; refresh_token: string },
      player: PlayerBrief | null,
      account: AccountBrief,
    ) {
      this.accessToken = tokens.access_token
      this.refreshToken = tokens.refresh_token
      localStorage.setItem('access_token', this.accessToken)
      localStorage.setItem('refresh_token', this.refreshToken)
      this.set_identity(player, account)
    },
    set_identity(player: PlayerBrief | null, account: AccountBrief) {
      if (this.account?.id !== account.id || this.player?.uuid !== player?.uuid) useSheetStore().$reset()
      this.player = player
      this.account = account
      localStorage.setItem('player', JSON.stringify(player))
      localStorage.setItem('account', JSON.stringify(account))
    },
    clear() {
      useSheetStore().$reset()
      this.accessToken = ''
      this.refreshToken = ''
      this.player = null
      this.account = null
      localStorage.removeItem('access_token')
      localStorage.removeItem('refresh_token')
      localStorage.removeItem('player')
      localStorage.removeItem('account')
    },
  },
})
