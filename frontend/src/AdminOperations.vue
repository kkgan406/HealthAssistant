<script setup lang="ts">
import { onMounted, shallowRef } from 'vue'
import { knowledgeAudit, metrics, modelAudit, modelState, updateModelState } from './adminApi'
import type { components } from './api-schema'
import { useAdminRequest } from './useAdminRequest'

type Schemas = components['schemas']
const props = defineProps<{ token: string; initial: Schemas['ModelControlState'] }>()
const emit = defineEmits<{ denied: [message: string] }>()
const { busy, error, run } = useAdminRequest((message) => emit('denied', message))
const control = shallowRef<Schemas['ModelControlState'] | null>(props.initial)
const snapshot = shallowRef<Schemas['MetricsSnapshot'] | null>(null)
const knowledgeEvents = shallowRef<Schemas['KnowledgeAuditPage'] | null>(null)
const modelEvents = shallowRef<Schemas['ModelControlPage'] | null>(null)
const pending = shallowRef<Schemas['ModelControlUpdate'] | null>(null)

async function loadMonitoring(signal: AbortSignal) {
  const [currentMetrics, knowledge, model] = await Promise.all([
    metrics(props.token, signal),
    knowledgeAudit(props.token, signal),
    modelAudit(props.token, signal),
  ])
  snapshot.value = currentMetrics
  knowledgeEvents.value = knowledge
  modelEvents.value = model
}

function refresh() {
  pending.value = null
  return run(async (signal) => {
    control.value = null
    control.value = await modelState(props.token, signal)
    await loadMonitoring(signal)
  })
}

function stageToggle() {
  if (!control.value) return
  pending.value = { enabled: !control.value.enabled, expected_version: control.value.version }
}

function confirmToggle() {
  const update = pending.value
  if (!update) return
  return run(async (signal) => {
    pending.value = null
    control.value = null
    control.value = await updateModelState(props.token, update, signal)
    modelEvents.value = await modelAudit(props.token, signal)
  })
}

function moreKnowledge(before: number) {
  return run(async (signal) => {
    const page = await knowledgeAudit(props.token, signal, before)
    knowledgeEvents.value = { ...page, items: [...(knowledgeEvents.value?.items ?? []), ...page.items] }
  })
}

function moreModel(before: number) {
  return run(async (signal) => {
    const page = await modelAudit(props.token, signal, before)
    modelEvents.value = { ...page, items: [...(modelEvents.value?.items ?? []), ...page.items] }
  })
}

onMounted(() => run(loadMonitoring))
</script>

<template>
  <p v-if="error" class="notice admin-error" role="alert">{{ error }}</p>
  <div class="admin-grid admin-monitor">
    <section class="side-card">
      <h2>外部模型</h2>
      <p v-if="control" role="status">{{ control.enabled ? '外部模型已启用' : '外部模型已停用' }}</p>
      <p v-if="control">配置版本 {{ control.version }}</p>
      <p v-else>请刷新以读取当前配置。</p>
      <div class="admin-actions">
        <button type="button" class="button secondary" :disabled="busy" @click="refresh">刷新运行数据</button>
        <button v-if="control" type="button" class="button secondary" :disabled="busy || !!pending" @click="stageToggle">
          {{ control.enabled ? '停用外部模型' : '启用外部模型' }}
        </button>
      </div>
      <div v-if="pending" class="admin-confirm" role="group" aria-label="确认模型操作">
        <p>{{ pending.enabled ? '启用' : '停用' }}外部模型，依据配置版本 {{ pending.expected_version }}。</p>
        <div class="admin-actions">
          <button type="button" class="button primary" :disabled="busy" @click="confirmToggle">
            {{ pending.enabled ? '确认启用' : '确认停用' }}
          </button>
          <button type="button" class="button secondary" :disabled="busy" @click="pending = null">取消</button>
        </div>
      </div>
    </section>
    <section class="side-card">
      <h2>进程指标与告警</h2>
      <template v-if="snapshot">
        <p>最近 {{ snapshot.window_minutes }} 分钟 · 告警阈值 {{ snapshot.alert_threshold }} 次失败</p>
        <ul v-if="snapshot.alerts.length" class="admin-list">
          <li v-for="alert in snapshot.alerts" :key="alert.kind + '/' + alert.name" class="notice">
            <strong>{{ alert.name }}</strong> · {{ alert.kind }} · {{ alert.failures }} 次失败
          </li>
        </ul>
        <p v-else>当前窗口无告警。</p>
        <ul v-if="snapshot.counts.length" class="admin-list">
          <li v-for="count in snapshot.counts" :key="count.kind + '/' + count.name + '/' + count.result">
            {{ count.kind }} · {{ count.name }} · {{ count.result }} · {{ count.count }} 次
          </li>
        </ul>
        <p v-else>当前窗口无计数。</p>
      </template>
      <p v-else>{{ busy ? '正在加载。' : '暂无指标数据。' }}</p>
    </section>
    <section class="side-card">
      <h2>知识审计</h2>
      <ul v-if="knowledgeEvents?.items.length" class="admin-list">
        <li v-for="event in knowledgeEvents.items" :key="event.event_id">
          <strong>{{ event.action }}</strong> · <span>{{ event.document_id }}</span>
          <p>{{ event.created_at }}<template v-if="event.actor_id"> · {{ event.actor_id }}</template></p>
          <p v-if="event.related_document_id">关联版本 {{ event.related_document_id }}</p>
        </li>
      </ul>
      <p v-else>{{ knowledgeEvents ? '暂无审计记录。' : '审计数据尚未加载。' }}</p>
      <button v-if="knowledgeEvents && knowledgeEvents.next_before_event_id !== null" class="button secondary"
        type="button" :disabled="busy" @click="moreKnowledge(knowledgeEvents.next_before_event_id)">加载更早的知识审计</button>
    </section>
    <section class="side-card">
      <h2>模型审计</h2>
      <ul v-if="modelEvents?.items.length" class="admin-list">
        <li v-for="event in modelEvents.items" :key="event.version">
          <strong>{{ event.enabled ? '启用' : '停用' }}</strong> · 配置版本 {{ event.version }}
          <p>{{ event.created_at }} · {{ event.actor_id }}</p>
        </li>
      </ul>
      <p v-else>{{ modelEvents ? '暂无审计记录。' : '审计数据尚未加载。' }}</p>
      <button v-if="modelEvents && modelEvents.next_before_version !== null" class="button secondary"
        type="button" :disabled="busy" @click="moreModel(modelEvents.next_before_version)">加载更早的模型审计</button>
    </section>
  </div>
</template>
