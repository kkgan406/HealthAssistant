<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import { ApiError, loadCitation } from './api'
import type { components } from './api-schema'
import type { Citation } from './consultation'

const props = defineProps<{ citation: Citation; panelId: string }>()
const expanded = ref(false)
const content = shallowRef<components['schemas']['Evidence'] | null>(null)
const state = ref<'loading' | 'unavailable' | 'failed' | 'ready'>('loading')
let pending: AbortController | null = null

async function toggle() {
  expanded.value = !expanded.value
  pending?.abort()
  content.value = null
  if (!expanded.value) return

  const operation = new AbortController()
  pending = operation
  state.value = 'loading'
  try {
    const detail = await loadCitation(props.citation, operation.signal)
    if (!operation.signal.aborted) {
      content.value = detail
      state.value = 'ready'
    }
  } catch (error) {
    if (!operation.signal.aborted) {
      state.value = error instanceof ApiError && error.status === 404 ? 'unavailable' : 'failed'
    }
  }
}

onBeforeUnmount(() => pending?.abort())
</script>

<template>
  <div class="reference">
    <button
      class="reference-toggle" type="button" :aria-expanded="expanded"
      :aria-controls="panelId" @click="toggle"
    >
      <span>
        <strong>{{ citation.title }}</strong>
        <small>{{ citation.source }} · {{ citation.version }}</small>
      </span>
      <span class="reference-indicator" aria-hidden="true">{{ expanded ? '−' : '+' }}</span>
    </button>
    <div v-if="expanded" :id="panelId" class="reference-content" aria-live="polite">
      <p v-if="state === 'loading'">正在核对引用…</p>
      <p v-else-if="state === 'unavailable'">这条引用当前不可用。</p>
      <p v-else-if="state === 'failed'">暂时无法读取引用。关闭后重新展开可以重试。</p>
      <template v-else-if="content">
        <small>{{ content.section }}</small>
        <p>{{ content.content }}</p>
      </template>
    </div>
  </div>
</template>
