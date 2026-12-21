<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import { applyPublication, importVersion, previewVersion, versions } from './adminApi'
import { publicationRequest } from './adminPolicy'
import type { PublicationAction } from './adminPolicy'
import type { components } from './api-schema'
import { useAdminRequest } from './useAdminRequest'

type Schemas = components['schemas']
type Version = Schemas['KnowledgeVersion']
type Preview = { document: Schemas['KnowledgePreview']; active: Version | null }

const props = defineProps<{ token: string; initial: Version[] }>()
const emit = defineEmits<{ denied: [message: string] }>()
const { busy, error, run } = useAdminRequest((message) => emit('denied', message))
const pageSize = 40
const items = shallowRef(props.initial)
const sourceInput = ref('')
const sourceFilter = ref('')
const offset = ref(0)
const selected = shallowRef<Preview | null>(null)
const pending = shallowRef<{ id: string; body: Schemas['PublicationRequest'] } | null>(null)
const draftText = ref('')
const notice = ref('')
const statusLabels = { draft: '草稿', reviewed: '已审核', published: '已发布', withdrawn: '已撤回' }
const actionLabels = { review: '审核通过', publish: '发布版本', withdraw: '撤回版本', rollback: '回滚至此版本' }
const actions = Object.keys(actionLabels) as PublicationAction[]
const allowedActions = computed(() => actions.filter((action) => requestFor(action) !== null))

function requestFor(action: PublicationAction) {
  const preview = selected.value
  if (!preview) return null
  return publicationRequest(preview.document, action, preview.active?.document_id ?? null,
    preview.document.blocked_for_public_use || !preview.document.index.ready)
}

async function loadList(signal: AbortSignal, source: string, start: number) {
  const page = await versions(props.token, signal, source, start, pageSize)
  items.value = page.items
  sourceFilter.value = source
  offset.value = start
}

function browse(source: string, start: number) {
  notice.value = ''
  return run((signal) => loadList(signal, source, start))
}

async function loadPreview(id: string, signal: AbortSignal) {
  const document = await previewVersion(props.token, id, signal)
  const lookupPageSize = 100
  for (let start = 0; start <= 1_000_000; start += lookupPageSize) {
    const page = await versions(props.token, signal, document.source_key, start, lookupPageSize)
    const active = page.items.find((item) => item.status === 'published' && item.source_key === document.source_key)
    if (active || page.items.length < lookupPageSize) {
      selected.value = { document, active: active ?? null }
      return
    }
  }
  throw new Error('Active version lookup exceeded the supported pagination range')
}

function openPreview(id: string) {
  pending.value = null
  selected.value = null
  notice.value = ''
  return run((signal) => loadPreview(id, signal))
}

function stage(action: PublicationAction) {
  const body = requestFor(action)
  if (body && selected.value) pending.value = { id: selected.value.document.document_id, body }
  notice.value = ''
}

function confirmAction() {
  const action = pending.value
  if (!action) return
  return run(async (signal) => {
    pending.value = null
    selected.value = null
    await applyPublication(props.token, action.id, action.body, signal)
    notice.value = '操作已完成。'
    await loadPreview(action.id, signal)
    await loadList(signal, sourceFilter.value, offset.value)
  })
}

function submitDraft() {
  notice.value = ''
  error.value = ''
  let value: unknown
  try {
    value = JSON.parse(draftText.value)
  } catch {
    error.value = '请输入有效的 JSON。'
    return
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    error.value = '草稿须为 JSON 对象。'
    return
  }
  return run(async (signal) => {
    const result = await importVersion(props.token, value as Schemas['KnowledgeDraft'], signal)
    draftText.value = ''
    pending.value = null
    selected.value = null
    sourceInput.value = ''
    notice.value = '草稿已导入。'
    await loadPreview(result.document_id, signal)
    await loadList(signal, '', 0)
  })
}
</script>

<template>
  <div class="admin-grid">
    <section class="side-card">
      <h2>知识版本</h2>
      <form class="admin-form" @submit.prevent="browse(sourceInput.trim(), 0)">
        <label for="source-filter">来源标识</label>
        <input id="source-filter" v-model="sourceInput" maxlength="64" :disabled="busy">
        <button class="button secondary" type="submit" :disabled="busy">查询版本</button>
      </form>
      <ul v-if="items.length" class="admin-list">
        <li v-for="item in items" :key="item.document_id">
          <button type="button" class="admin-list-choice" :disabled="busy"
            :aria-pressed="selected?.document.document_id === item.document_id"
            @click="openPreview(item.document_id)">
            {{ item.title }}
            <span>{{ item.version }} · {{ statusLabels[item.status] }}</span>
          </button>
        </li>
      </ul>
      <p v-else>当前页没有知识版本。</p>
      <div v-if="offset || items.length === pageSize" class="admin-actions">
        <button type="button" class="button secondary" :disabled="busy || offset === 0"
          @click="browse(sourceFilter, offset - pageSize)">上一页</button>
        <button type="button" class="button secondary" :disabled="busy || items.length < pageSize || offset >= 1_000_000"
          @click="browse(sourceFilter, offset + pageSize)">下一页</button>
      </div>
      <details class="admin-import">
        <summary>导入知识资料</summary>
        <form class="admin-form" @submit.prevent="submitDraft">
          <label for="knowledge-draft">草稿 JSON</label>
          <textarea id="knowledge-draft" v-model="draftText" rows="7" spellcheck="false" :disabled="busy"></textarea>
          <p>字段包括 source_key、version、title、source、audience、effective_at 和 chunks。每个片段包含 section 与 content。</p>
          <button type="submit" class="button primary" :disabled="busy || !draftText.trim()">导入草稿</button>
        </form>
      </details>
    </section>
    <section class="side-card admin-detail">
      <h2>版本预览</h2>
      <p v-if="error" class="notice" role="alert">{{ error }}</p>
      <p v-if="notice" role="status">{{ notice }}</p>
      <template v-if="selected">
        <h3>{{ selected.document.title }} · {{ selected.document.version }}</h3>
        <dl class="admin-fields">
          <dt>来源</dt><dd>{{ selected.document.source }} · {{ selected.document.source_key }}</dd>
          <dt v-if="selected.document.source_url">来源地址</dt>
          <dd v-if="selected.document.source_url">{{ selected.document.source_url }}</dd>
          <dt>状态</dt><dd>{{ statusLabels[selected.document.status] }}</dd>
          <dt>受众</dt><dd>{{ selected.document.audience }}</dd>
          <dt v-if="selected.document.effective_at">生效时间</dt>
          <dd v-if="selected.document.effective_at">{{ selected.document.effective_at }}</dd>
          <dt>索引</dt>
          <dd>{{ selected.document.index.ready ? '就绪' : '未就绪' }}
            <template v-if="selected.document.index.model_id">
              · 语义索引 {{ selected.document.index.indexed_chunks }}/{{ selected.document.index.total_chunks }}
            </template>
            <template v-else> · 字面检索（{{ selected.document.index.total_chunks }} 个片段）</template>
          </dd>
        </dl>
        <p v-if="selected.document.blocked_for_public_use" class="notice">该版本未通过公开证据规则。</p>
        <ul class="admin-list admin-chunks">
          <li v-for="chunk in selected.document.chunks" :key="chunk.chunk_id">
            <h4>{{ chunk.section }}</h4>
            <p v-if="chunk.blocked_for_public_use" class="notice">该片段禁止公开引用。</p>
            <p class="admin-original">{{ chunk.content }}</p>
          </li>
        </ul>
        <div class="admin-actions">
          <button v-for="action in allowedActions" :key="action" type="button" class="button secondary"
            :disabled="busy || !!pending" @click="stage(action)">{{ actionLabels[action] }}</button>
        </div>
        <div v-if="pending" class="admin-confirm" role="group" aria-label="确认知识操作">
          <p>将对 {{ selected.document.version }} 执行「{{ actionLabels[pending.body.action] }}」。</p>
          <p>{{ selected.active ? '当前在用版本 ' + selected.active.version : '当前无在用版本' }}</p>
          <div class="admin-actions">
            <button type="button" class="button primary" :disabled="busy" @click="confirmAction">确认操作</button>
            <button type="button" class="button secondary" :disabled="busy" @click="pending = null">取消</button>
          </div>
        </div>
      </template>
      <p v-else-if="busy" role="status">正在读取后台数据。</p>
      <p v-else>选择知识版本后查看原文及可执行操作。</p>
    </section>
  </div>
</template>
