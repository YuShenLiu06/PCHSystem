<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { confirmBind } from '../../api/identity'
import { extractApiError } from '../../utils/error'
import { useAuthStore } from '../../stores/auth'
import './identity.css'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const shortCode = ref((route.query.code as string) || '')
const loading = ref(false)

async function onConfirm(): Promise<void> {
  if (loading.value) return
  const code = shortCode.value.trim()
  if (!code) {
    ElMessage.warning('请输入短码')
    return
  }
  loading.value = true
  try {
    const resp = await confirmBind(code)
    ElMessage.success(`绑定成功：${resp.player.name}`)
    router.replace('/me')
  } catch (e: unknown) {
    ElMessage.error(extractApiError(e) ?? '绑定失败')
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <el-card class="pch-identity">
    <template #header>确认绑定</template>
    <p class="pch-identity__lead">
      将游戏身份绑定到 <strong>{{ auth.account?.username || auth.player?.name || '当前账号' }}</strong>。
      在游戏内执行 <code>!!PCH bind</code> 获取绑定码
    </p>
    <el-form label-position="top" @submit.prevent="onConfirm">
      <el-form-item label="6 位绑定码">
        <el-input
          v-model="shortCode"
          class="pch-input-code"
          maxlength="6"
          autocomplete="one-time-code"
        />
      </el-form-item>
      <el-button type="primary" :loading="loading" native-type="submit">确认绑定</el-button>
    </el-form>
  </el-card>
</template>
