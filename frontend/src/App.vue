<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import EvidenceCard from './EvidenceCard.vue'
import HandoffPanel from './HandoffPanel.vue'
import ProfilePanel from './ProfilePanel.vue'
import TurnIssueForm from './TurnIssueForm.vue'
import { branchNotices, REPLY_PROGRESS_TEXT } from './consultation'
import type { ReplyStatus } from './consultation'
import { useConsultation } from './useConsultation'

const {
  busy, connected, consent, draft, exchanges, notice, replyProgress, retryAvailable, messageLimit, preparedDraft,
  connect, disconnect, submit, toggleConsent, rateReply, submitIssue,
  profileAvailable, profileToken, useProfile, setProfileAvailability, handoffSession,
} = useConsultation()
const showConnection = ref(false)
const token = ref('')
const timeline = ref<HTMLElement | null>(null)
const input = ref<HTMLTextAreaElement | null>(null)
const characterCount = computed(() => Array.from(draft.value.trim()).length)
const labels: Partial<Record<ReplyStatus, string>> = {
  urgent_navigation: '紧急导航',
  medication_consultation: '用药咨询',
  safety_refusal: '安全规则提示',
  needs_clarification: '需要补充',
  insufficient_evidence: '证据不足',
  unavailable: '暂不可用',
}
const orderLabels: Record<string, string> = {
  completed: '已完成', pending: '处理中', cancelled: '已取消', refunded: '已退款',
}
const purchaseDate = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

function formatDate(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '时间未提供' : purchaseDate.format(date)
}

function showLogin() {
  notice.value = ''
  showConnection.value = true
}

async function verifyToken() {
  if (await connect(token.value)) {
    token.value = ''
    showConnection.value = false
    input.value?.focus()
  }
}

function endSession() {
  disconnect()
  token.value = ''
  showConnection.value = false
  input.value?.focus()
}

function closeLogin() {
  token.value = ''
  notice.value = ''
  showConnection.value = false
}

function fillQuestion(text: string) {
  draft.value = text
  input.value?.focus()
}

watch(() => exchanges.value.length, () => {
  if (timeline.value) timeline.value.scrollTop = timeline.value.scrollHeight
}, { flush: 'post' })
</script>

<template>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true">+</span>
        <span>智康助手</span>
        <span class="environment">内部演示</span>
      </div>
      <div class="site-actions">
        <span class="session-status" :class="{ online: connected }">
          <span class="status-dot" aria-hidden="true"></span>
          {{ connected ? '会话已连接' : '游客模式' }}
        </span>
        <a class="site-link" href="/admin">运营后台</a>
      </div>
    </div>
  </header>

  <main class="layout">
    <section class="consultation" aria-labelledby="consultation-heading">
      <header class="consultation-heading">
        <div>
          <h1 id="consultation-heading">健康咨询</h1>
          <p>{{ connected ? '补充情况，继续本次咨询。' : '提问后查看公开资料与就医指引。' }}</p>
        </div>
      </header>

      <div ref="timeline" class="timeline" aria-label="对话内容" aria-live="polite">
        <div v-if="exchanges.length === 0" class="welcome">
          <h2>你想了解什么？</h2>
          <p>可以描述不适和持续时间，也可以直接询问健康知识。</p>
          <button
            class="example" type="button" :disabled="busy !== null"
            @click="fillQuestion('最近咳嗽，想了解如何记录症状。')"
          >
            填入症状描述示例 <span aria-hidden="true">↗</span>
          </button>
        </div>

        <article v-for="entry in exchanges" :key="entry.requestId" class="exchange">
          <p class="question"><span class="sr-only">你的提问</span>{{ entry.text }}</p>
          <div
            class="reply"
            :class="{ urgent: entry.reply.status === 'urgent_navigation' }"
            :role="entry.reply.status === 'urgent_navigation' ? 'alert' : undefined"
          >
            <p v-if="labels[entry.reply.status]" class="reply-label">{{ labels[entry.reply.status] }}</p>
            <p class="reply-message">{{ entry.reply.message }}</p>
            <div v-if="entry.reply.citations.length" class="references">
              <h3>资料引用</h3>
              <EvidenceCard
                v-for="item in entry.reply.citations"
                :key="item.evidence_id"
                :panel-id="`citation-${entry.requestId}-${item.evidence_id}`"
                :citation="item"
              />
            </div>
            <div v-if="entry.reply.orders.length && consent?.granted" class="order-results">
              <h3>本人购买记录</h3>
              <ul>
                <li v-for="(order, index) in entry.reply.orders" :key="`${order.order_id}-${index}`">
                  <div><strong>{{ order.product_name }}</strong> <span>{{ order.specification }}</span></div>
                  <small>{{ formatDate(order.purchased_at) }} · {{ orderLabels[order.status] || '状态待确认' }}</small>
                </li>
              </ul>
            </div>
            <p v-for="branchNotice in branchNotices(entry.reply)" :key="branchNotice" class="muted-note">{{ branchNotice }}</p>
            <div v-if="entry.reply.ratingAvailable" class="turn-rating" role="group" aria-label="评价本轮回复">
              <button
                class="button secondary" type="button" :disabled="busy !== null"
                :aria-pressed="entry.rating === 'helpful'" @click="rateReply(entry.requestId, 'helpful')"
              >有帮助</button>
              <button
                class="button secondary" type="button" :disabled="busy !== null"
                :aria-pressed="entry.rating === 'not_helpful'" @click="rateReply(entry.requestId, 'not_helpful')"
              >没帮助</button>
              <p v-if="entry.ratingError" class="notice" role="alert">{{ entry.ratingError }}</p>
            </div>
            <TurnIssueForm
              v-if="entry.reply.ratingAvailable" :disabled="busy !== null" :saved="entry.issue"
              :error="entry.issueError" @submit-issue="submitIssue(entry.requestId, $event)"
            />
            <HandoffPanel
              v-if="entry.reply.ratingAvailable && handoffSession"
              :token="handoffSession.token" :thread-id="handoffSession.threadId"
              :request-id="entry.requestId" :disabled="busy !== null"
            />
          </div>
        </article>
      </div>

      <form class="composer" @submit.prevent="submit">
        <p class="waiting" role="status" aria-label="回复进度">{{ replyProgress ? REPLY_PROGRESS_TEXT[replyProgress] : '' }}</p>
        <label for="question">描述问题</label>
        <textarea
          id="question" ref="input" v-model="draft" rows="3"
          placeholder="写下你想咨询的问题" :disabled="busy !== null" autocomplete="off"
          aria-describedby="question-limit"
        ></textarea>
        <p v-if="notice && !showConnection" class="notice" role="alert">{{ notice }}</p>
        <label v-if="profileAvailable" class="checkbox-label">
          <input v-model="useProfile" type="checkbox" :disabled="busy !== null">
          本轮使用画像
        </label>
        <div class="composer-actions">
          <small id="question-limit" :class="{ 'count-error': characterCount > messageLimit }">
            {{ characterCount }} / {{ messageLimit }}
          </small>
          <button
            v-if="retryAvailable" class="button secondary" type="button"
            :disabled="busy !== null" @click="submit"
          >重试发送</button>
          <button class="button primary" type="submit" :disabled="busy !== null || !preparedDraft">
            {{ busy === 'message' ? '发送中' : '发送' }}
          </button>
        </div>
      </form>
    </section>

    <aside class="sidebar" aria-label="会话设置和紧急求助">
      <section class="side-card">
        <h2>会话设置</h2>
        <template v-if="connected">
          <p>当前咨询仅在此页面显示。</p>
          <button class="button secondary" type="button" @click="endSession">结束会话</button>
          <div class="consent">
            <h3>订单查询</h3>
            <p>{{ consent ? (consent.granted ? '已授权查询本人购买记录。' : '尚未授权查询购买记录。') : '授权状态待确认。' }}</p>
            <button class="button secondary" type="button" :disabled="busy !== null" @click="toggleConsent">
              {{ consent ? (consent.granted ? '撤回订单授权' : '授权订单查询') : '刷新授权状态' }}
            </button>
          </div>
        </template>
        <template v-else>
          <p>连接本人会话后，可以多轮追问并管理订单授权。</p>
          <button v-if="!showConnection" class="button secondary" type="button" :disabled="busy !== null" @click="showLogin">连接会话</button>
          <form v-else class="connection-form" @submit.prevent="verifyToken">
            <label for="access-token">访问令牌</label>
            <input
              id="access-token" v-model="token" type="password" autocomplete="off"
              placeholder="输入访问令牌" :disabled="busy === 'connect'"
            >
            <p v-if="notice" class="notice" role="alert">{{ notice }}</p>
            <div class="connection-actions">
              <button class="button primary" type="submit" :disabled="busy !== null || !token.trim()">验证并连接</button>
              <button class="button secondary" type="button" :disabled="busy === 'connect'" @click="closeLogin">取消</button>
            </div>
          </form>
        </template>
      </section>
      <section class="side-card emergency-card">
        <h2>紧急求助</h2>
        <p>如遇紧急情况，请立即联系当地急救服务。</p>
      </section>
      <ProfilePanel
        v-if="profileToken" :token="profileToken" :disabled="busy !== null"
        @availability="setProfileAvailability"
      />
    </aside>
  </main>
</template>
