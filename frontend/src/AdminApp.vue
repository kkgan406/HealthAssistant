<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import AdminKnowledge from './AdminKnowledge.vue'
import AdminOperations from './AdminOperations.vue'
import { modelState, versions } from './adminApi'
import type { components } from './api-schema'
import { useAdminRequest } from './useAdminRequest'
import './admin.css'

type Schemas = components['schemas']
type Session =
  | { role: 'reviewer'; token: string; initial: Schemas['KnowledgeVersion'][] }
  | { role: 'operator'; token: string; initial: Schemas['ModelControlState'] }
const role = ref<Session['role']>('reviewer')
const token = ref('')
const session = shallowRef<Session | null>(null)
const { busy, error, run } = useAdminRequest()

function connect() {
  const credential = token.value.trim()
  if (!credential) return
  const selectedRole = role.value
  return run(async (signal) => {
    if (selectedRole === 'reviewer') {
      const page = await versions(credential, signal)
      if (!signal.aborted) session.value = { role: selectedRole, token: credential, initial: page.items }
    } else {
      const state = await modelState(credential, signal)
      if (!signal.aborted) session.value = { role: selectedRole, token: credential, initial: state }
    }
    if (!signal.aborted) token.value = ''
  })
}

function leave(message = '') {
  session.value = null
  token.value = ''
  error.value = message
}
</script>

<template>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand"><span class="brand-mark" aria-hidden="true">+</span><span>智康助手</span></div>
      <nav class="admin-nav" aria-label="页面导航">
        <a href="/">用户端</a>
        <button v-if="session" type="button" class="button secondary" @click="leave()">退出后台</button>
      </nav>
    </div>
  </header>
  <main class="admin-shell">
    <h1>运营后台</h1>
    <section v-if="!session" class="side-card admin-login">
      <h2>连接后台</h2>
      <div class="admin-actions" role="group" aria-label="选择后台角色">
        <button class="button" :class="role === 'reviewer' ? 'primary' : 'secondary'"
          type="button" :aria-pressed="role === 'reviewer'" :disabled="busy" @click="role = 'reviewer'; error = ''">知识审核</button>
        <button class="button" :class="role === 'operator' ? 'primary' : 'secondary'"
          type="button" :aria-pressed="role === 'operator'" :disabled="busy" @click="role = 'operator'; error = ''">运行监控</button>
      </div>
      <form class="admin-form" @submit.prevent="connect">
        <label for="admin-token">后台访问令牌</label>
        <input id="admin-token" v-model="token" type="password" autocomplete="off" :disabled="busy">
        <p v-if="error" class="notice" role="alert">{{ error }}</p>
        <button type="submit" class="button primary" :disabled="busy || !token.trim()">验证并进入</button>
      </form>
    </section>
    <AdminKnowledge v-else-if="session.role === 'reviewer'" :token="session.token" :initial="session.initial" @denied="leave" />
    <AdminOperations v-else :token="session.token" :initial="session.initial" @denied="leave" />
  </main>
</template>
