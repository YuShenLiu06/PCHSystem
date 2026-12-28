<script setup lang="ts">
import { nextTick, ref, useTemplateRef } from 'vue'

defineProps<{ registration?: boolean; busy: boolean }>()
const username = defineModel<string>('username', { required: true })
const password = defineModel<string>('password', { required: true })
const usernameInput = useTemplateRef<HTMLInputElement>('username')
const passwordInput = useTemplateRef<HTMLInputElement>('password')
const showPassword = ref(false)
const usernameError = ref('')
const passwordError = ref('')
const usernameRule = '3–32 位，可用英文字母、数字、下划线和连字符'
const passwordRule = '8–128 位'

function validate(): boolean {
  usernameError.value = /^[A-Za-z0-9_-]{3,32}$/.test(username.value.trim())
    ? ''
    : username.value.trim() ? `用户名需 ${usernameRule}。` : '请输入用户名。'
  passwordError.value = password.value.length >= 8 && password.value.length <= 128
    ? ''
    : password.value ? `密码长度需 ${passwordRule}。` : '请输入密码。'

  const invalidInput = usernameError.value ? usernameInput : passwordError.value ? passwordInput : null
  if (!invalidInput) return true
  void nextTick(() => invalidInput.value?.focus())
  return false
}

defineExpose({ validate })
</script>

<template>
  <div class="pch-identity__field">
    <label for="identity-username">用户名</label>
    <input
      id="identity-username"
      ref="username"
      v-model="username"
      class="pch-identity__input"
      :aria-invalid="usernameError ? true : undefined"
      :aria-describedby="usernameError ? 'identity-username-error' : registration ? 'identity-username-rule' : undefined"
      :readonly="busy"
      maxlength="32"
      autocomplete="username"
      autocapitalize="none"
      spellcheck="false"
      required
      @input="usernameError = ''"
    />
    <p v-if="usernameError" id="identity-username-error" class="pch-identity__field-error">
      {{ usernameError }}
    </p>
    <p v-else-if="registration" id="identity-username-rule" class="pch-identity__hint">{{ usernameRule }}</p>
  </div>
  <div class="pch-identity__field">
    <label for="identity-password">密码</label>
    <div class="pch-identity__password">
      <input
        id="identity-password"
        ref="password"
        v-model="password"
        class="pch-identity__input"
        :type="showPassword ? 'text' : 'password'"
        :aria-invalid="passwordError ? true : undefined"
        :aria-describedby="passwordError ? 'identity-password-error' : registration ? 'identity-password-rule' : undefined"
        :readonly="busy"
        maxlength="128"
        :autocomplete="registration ? 'new-password' : 'current-password'"
        autocapitalize="none"
        spellcheck="false"
        required
        @input="passwordError = ''"
      />
      <button
        type="button"
        class="pch-identity__link"
        aria-controls="identity-password"
        @click="showPassword = !showPassword"
      >{{ showPassword ? '隐藏密码' : '显示密码' }}</button>
    </div>
    <p v-if="passwordError" id="identity-password-error" class="pch-identity__field-error">
      {{ passwordError }}
    </p>
    <p v-else-if="registration" id="identity-password-rule" class="pch-identity__hint">{{ passwordRule }}</p>
  </div>
</template>
