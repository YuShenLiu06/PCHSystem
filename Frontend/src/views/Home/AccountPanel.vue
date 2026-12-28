<script setup lang="ts">
import { nextTick, ref, useTemplateRef } from 'vue'
import { ElMessage } from 'element-plus'
import { updateMyDisplayName, type AccountBrief, type MeResponse } from '../../api/identity'
import PlayerSkin from '../../components/PlayerSkin.vue'
import { role_name } from './home'

const props = defineProps<{ me: MeResponse }>()
const emit = defineEmits<{ updated: [account: AccountBrief] }>()
const editing = ref(false)
const draft = ref('')
const saving = ref(false)
const error = ref('')
const nickname = useTemplateRef<HTMLInputElement>('nickname')
const edit_button = useTemplateRef<HTMLButtonElement>('edit_button')

async function edit_name(open: boolean) {
  if (saving.value) return
  editing.value = open
  draft.value = props.me.account.display_name ?? ''
  error.value = ''
  await nextTick()
  if (open) nickname.value?.select()
  else edit_button.value?.focus()
}

async function save_name() {
  if (saving.value) return
  const name = draft.value.trim()
  if (!name) {
    error.value = '请输入昵称'
    nickname.value?.focus()
    return
  }
  saving.value = true
  try {
    const { account } = await updateMyDisplayName(name)
    emit('updated', account)
    ElMessage.success('昵称已更新')
  } catch {
    error.value = '未能保存昵称，请重试。'
    return
  } finally {
    saving.value = false
  }
  await edit_name(false)
}

async function copy_uuid(uuid: string) {
  try {
    await navigator.clipboard.writeText(uuid)
    ElMessage.success('已复制 UUID')
  } catch {
    ElMessage.info('请选中 UUID 手动复制')
  }
}
</script>

<template>
  <section class="home-panel">
    <div class="panel-head">
      <h2>账号信息</h2>
      <RouterLink to="/mod-auth">地图模组授权码</RouterLink>
    </div>
    <dl>
      <dt>用户名</dt><dd>{{ me.account.username || '未设置' }}</dd>
      <dt><label v-if="editing" for="nickname">昵称</label><template v-else>昵称</template></dt>
      <dd>
        <form v-if="editing" @submit.prevent="save_name" @keydown.esc.prevent="edit_name(false)">
          <input id="nickname" ref="nickname" v-model="draft" maxlength="64" :readonly="saving" @input="error = ''" />
          <el-button type="primary" native-type="submit" :loading="saving">保存</el-button>
          <el-button :disabled="saving" @click="edit_name(false)">取消</el-button>
          <p v-if="error" role="alert" class="pch-text-danger">{{ error }}</p>
        </form>
        <template v-else>
          {{ me.account.display_name || '未设置' }}
          <button ref="edit_button" class="edit" type="button" @click="edit_name(true)">修改昵称</button>
        </template>
      </dd>
      <dt>账号 ID</dt><dd>{{ me.account.id }}</dd>
      <dt>账号类型</dt><dd>{{ me.account.is_temporary ? '临时账号' : '永久账号' }} · {{ role_name(me.account.role) }}</dd>
    </dl>
    <div class="panel-head players-head">
      <h2>游戏身份</h2>
      <RouterLink v-if="!me.account.is_temporary" to="/bind/confirm">绑定新身份</RouterLink>
    </div>
    <p v-if="!me.players.length" class="panel-empty">暂无绑定的游戏身份</p>
    <template v-else>
      <ul class="players">
        <li v-for="player in me.players" :key="player.uuid">
          <PlayerSkin :name="player.name" />
          <details>
            <summary>
              <strong>{{ player.name }}</strong>
              <span v-if="player.uuid === me.active_uuid" class="pch-text-accent">当前身份</span>
              <span class="panel-note">查看 UUID</span>
            </summary>
            <code>{{ player.uuid }}</code>
            <el-button link :aria-label="`复制 ${player.name} 的 UUID`" @click="copy_uuid(player.uuid)">复制 UUID</el-button>
          </details>
        </li>
      </ul>
      <p class="panel-note">MCHeads 按游戏名匹配公开皮肤，可能与离线服中的外观不同。</p>
    </template>
  </section>
</template>

<style scoped>
dl {
  display: grid;
  align-items: baseline;
  grid-template-columns: 76px minmax(0, 1fr);
  margin: 24px 0;
  gap: 12px;
}
dt { color: var(--pch-text-muted); }
dd { margin: 0; }
.edit {
  margin-left: 8px;
  border: 0;
  background: none;
  color: var(--pch-accent);
  font-size: inherit;
  cursor: pointer;
}
.edit:hover { text-decoration: underline; }
form { display: flex; flex-wrap: wrap; gap: 8px; }
form .el-button { margin: 0; }
input {
  min-width: 0;
  width: 100%;
  max-width: 240px;
  min-height: 36px;
  padding: 4px 12px;
  border-radius: var(--pch-radius-md);
  border: 1px solid var(--pch-gray-4);
  background: var(--pch-bg-raised);
  color: var(--pch-text-strong);
  font-size: inherit;
}
.players-head { border-top: 1px solid var(--pch-hairline); padding-top: 24px; }
.players { padding: 0; margin: 12px 0; list-style: none; }
.players li { display: flex; align-items: start; gap: 12px; padding: 12px 0; }
.players li + li { border-top: 1px solid var(--pch-hairline-light); }
details { min-width: 0; flex: 1; }
summary { cursor: pointer; padding: 4px 0; }
summary span { margin-left: 8px; font-size: var(--pch-text-sm); }
code { user-select: all; display: inline-block; margin-block: 8px; }
</style>
