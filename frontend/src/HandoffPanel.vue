<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { ApiError, loadHandoffPreview, sendHandoff } from './api'
import type { components } from './api-schema'

const props = defineProps<{ token: string; threadId: string; requestId: string; disabled: boolean }>()
type Schemas = components['schemas']
const opened = ref(false)
const pending = ref(false)
const confirmed = ref(false)
const notice = ref('')
const preview = shallowRef<Schemas['HandoffPreview'] | null>(null)
const receipt = shallowRef<Schemas['HandoffReceipt'] | null>(null)
let controller: AbortController | null = null

function start() {
  if (controller || props.disabled) return null
  controller = new AbortController()
  pending.value = true
  notice.value = ''
  return controller
}

function finish(operation: AbortController) {
  if (controller !== operation) return
  controller = null
  pending.value = false
}

async function openPreview() {
  const operation = start()
  if (!operation) return
  opened.value = true
  confirmed.value = false
  try {
    const loaded = await loadHandoffPreview(props.token, props.threadId, props.requestId, operation.signal)
    if (controller === operation) preview.value = loaded
  } catch {
    if (controller === operation) notice.value = '暂时无法读取交接内容，请重试。'
  } finally {
    finish(operation)
  }
}

async function confirmHandoff() {
  const summary = preview.value?.summary
  if (!confirmed.value || !summary || receipt.value) return
  const operation = start()
  if (!operation) return
  try {
    const result = await sendHandoff(props.token, props.threadId, props.requestId, {
      confirmed: true, summary,
    }, operation.signal)
    if (controller === operation) receipt.value = result
  } catch (error) {
    if (controller !== operation) return
    confirmed.value = false
    if (error instanceof ApiError && error.status === 409) {
      preview.value = null
      notice.value = '交接内容已有更新，请重新查看并确认。'
    } else {
      notice.value = '暂未取得客服工单，可重试。'
    }
  } finally {
    finish(operation)
  }
}

function close() {
  controller?.abort()
  controller = null
  pending.value = false
  confirmed.value = false
  opened.value = false
  preview.value = null
  notice.value = ''
}

onBeforeUnmount(close)
</script>

<template>
  <div class="handoff-panel">
    <template v-if="receipt">
      <p role="status">{{ receipt.status === 'queued' ? '客服已排队' : '客服已受理' }}</p>
      <p>工单号 <strong>{{ receipt.ticket_id }}</strong></p>
    </template>
    <button v-else-if="!opened" class="button secondary" type="button" :disabled="disabled" @click="openPreview">联系人工客服</button>
    <template v-else>
      <p v-if="pending" role="status">{{ preview ? '正在提交交接…' : '正在读取交接内容…' }}</p>
      <p v-if="preview?.status === 'unavailable'" role="status">人工客服暂未接入。</p>
      <template v-if="preview?.summary">
        <p>{{ preview.summary.text }}</p>
        <ul v-if="preview.summary.sources.length" aria-label="拟发送资料来源">
          <li v-for="source in preview.summary.sources" :key="JSON.stringify(source)">
            <strong>{{ source.title }}</strong> · {{ source.source }} · {{ source.version }}
          </li>
        </ul>
        <label class="handoff-confirm">
          <input v-model="confirmed" type="checkbox" :disabled="disabled || pending">
          同意发送以上摘要与来源
        </label>
        <button class="button primary" type="button" :disabled="disabled || pending || !confirmed" @click="confirmHandoff">确认交接</button>
      </template>
      <p v-if="notice" class="notice" role="alert">{{ notice }}</p>
      <button v-if="!preview && !pending" class="button secondary" type="button" :disabled="disabled" @click="openPreview">重新查看交接内容</button>
      <button class="button secondary" type="button" @click="close">关闭交接</button>
    </template>
  </div>
</template>
