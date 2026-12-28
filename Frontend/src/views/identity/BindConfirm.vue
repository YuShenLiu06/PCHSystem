<script setup lang="ts">
import { nextTick, ref, useTemplateRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { confirmBind } from '../../api/identity'
import { useAuthStore } from '../../stores/auth'
import { identity_error } from './identity-feedback'
import './identity.css'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const shortCode = ref('')
const loading = ref(false)
const error = ref('')
const invalidCode = ref(false)
const codeInput = useTemplateRef<HTMLInputElement>('codeInput')

watch(() => route.query.code, value => {
  shortCode.value = typeof value === 'string' ? value : ''
  error.value = ''
  invalidCode.value = false
}, { immediate: true })

function clearError(): void {
  error.value = ''
  invalidCode.value = false
}

async function onConfirm(): Promise<void> {
  if (loading.value) return
  clearError()
  const code = shortCode.value.trim().toUpperCase()
  if (!/^[A-Z0-9]{6}$/.test(code)) {
    invalidCode.value = true
    error.value = '请输入 6 位绑定码。'
    await nextTick()
    codeInput.value?.focus()
    return
  }

  loading.value = true
  try {
    const resp = await confirmBind(code)
    ElMessage.success(`已绑定 ${resp.player.name}`)
    void router.replace('/me?panel=account')
  } catch (e: unknown) {
    error.value = identity_error(e, '绑定失败，请核对绑定码，或在游戏内获取新码。')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="pch-identity" aria-labelledby="bind-title">
    <header class="pch-identity__head">
      <h1 id="bind-title">绑定游戏身份</h1>
      <p class="pch-identity__lead">
        游戏身份将绑定到 <strong>{{ auth.account?.username || auth.player?.name || '当前账号' }}</strong>。
      </p>
    </header>
    <form class="pch-identity__form" novalidate :aria-busy="loading" @submit.prevent="onConfirm">
      <div class="pch-identity__field">
        <label for="identity-bind-code">6 位绑定码</label>
        <input
          id="identity-bind-code"
          ref="codeInput"
          v-model="shortCode"
          class="pch-identity__input pch-identity__input--code"
          :aria-describedby="invalidCode ? 'bind-code-hint bind-error' : 'bind-code-hint'"
          :aria-invalid="invalidCode ? true : undefined"
          :readonly="loading"
          maxlength="6"
          autocomplete="one-time-code"
          autocapitalize="characters"
          spellcheck="false"
          required
          @input="clearError"
        />
        <p id="bind-code-hint" class="pch-identity__hint">在游戏内输入 <code>!!PCH bind</code> 获取绑定码。</p>
      </div>
      <p v-if="error" id="bind-error" class="pch-identity__error" role="alert">{{ error }}</p>
      <el-button class="pch-identity__primary" type="primary" :loading="loading" native-type="submit">
        {{ loading ? '正在绑定…' : '确认绑定' }}
      </el-button>
    </form>
    <div class="pch-identity__footer">
      <RouterLink class="pch-identity__link" to="/me?panel=account">返回账号与游戏身份</RouterLink>
    </div>
  </section>
</template>
