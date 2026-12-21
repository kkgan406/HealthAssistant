import { computed, ref, shallowRef } from 'vue'
import type { components } from './api-schema'
import {
  ApiError, askPublic, loadOrderConsent, openConversation, saveTurnIssue, saveTurnRating, sendMessage, updateOrderConsent,
} from './api'
import {
  conversationReply, MESSAGE_LIMIT, prepareMessage, PUBLIC_QUERY_LIMIT, publicReply, removeOrders,
  REPLY_WAIT_HINT_MS, waitingReplyProgress,
} from './consultation'
import type { Reply, ReplyProgress } from './consultation'
import type { IssueCategory } from './turnIssue'

type Consent = components['schemas']['ConsentResponse']
type Session = { token: string; threadId: string }
type Operation = 'connect' | 'message' | 'consent' | 'rating' | 'issue'
type Pending = { text: string; requestId: string; useProfile: boolean }
type Rating = components['schemas']['TurnRating']['rating']
type Feedback = { rating?: Rating; ratingError?: string; issue?: IssueCategory; issueError?: string }
type Exchange = Pending & Feedback & { reply: Reply }

function errorText(error: unknown, fallback: string): string {
  const status = error instanceof ApiError ? error.status : null
  if (status === 401) return '访问令牌无效或已过期。'
  if (status === 403) return '当前账号无权执行此操作。'
  if (status === 409) return '服务端状态已变化，请重试或重新连接会话。'
  if (status === 429) return '请求过于频繁，请稍后再试。'
  if (status === 504) return '本轮请求等待超时，可以重试发送。'
  return fallback
}

export function useConsultation() {
  const session = shallowRef<Session | null>(null)
  const consent = shallowRef<Consent | null>(null)
  const profileAvailable = ref(false)
  const useProfile = ref(false)
  const draft = ref('')
  const notice = ref('')
  const busy = ref<Operation | null>(null)
  const replyProgress = ref<ReplyProgress | null>(null)
  const exchanges = shallowRef<Exchange[]>([])
  const retry = shallowRef<Pending | null>(null)
  const connected = computed(() => session.value !== null)
  const handoffSession = computed(() => session.value)
  const profileToken = computed(() => session.value?.token)
  const messageLimit = computed(() => connected.value ? MESSAGE_LIMIT : PUBLIC_QUERY_LIMIT)
  const preparedDraft = computed(() => prepareMessage(draft.value, messageLimit.value))
  const profileRequested = computed(() => profileAvailable.value && useProfile.value)
  const retryAvailable = computed(() =>
    retry.value?.text === preparedDraft.value && retry.value?.useProfile === profileRequested.value,
  )
  let controller: AbortController | null = null
  let replyWaitTimer: ReturnType<typeof setTimeout> | undefined

  function clearReplyWaitTimer() {
    clearTimeout(replyWaitTimer)
    replyWaitTimer = undefined
  }

  function start(action: Operation) {
    if (controller) return null
    controller = new AbortController()
    busy.value = action
    notice.value = ''
    return controller
  }

  function isCurrent(operation: AbortController) {
    return controller === operation
  }

  function finish(operation: AbortController) {
    if (!isCurrent(operation)) return
    controller = null
    busy.value = null
    clearReplyWaitTimer()
    replyProgress.value = null
  }

  function dropOrderResults() {
    exchanges.value = exchanges.value.map((entry) => ({ ...entry, reply: removeOrders(entry.reply) }))
  }

  function setProfileAvailability(available: boolean) {
    profileAvailable.value = available
    if (available) return
    useProfile.value = false
    if (retry.value?.useProfile) retry.value = null
    exchanges.value = exchanges.value.map((entry) => entry.useProfile ? {
      ...entry,
      reply: { ...entry.reply, citations: entry.reply.citations.filter((item) => item.audience === 'general') },
    } : entry)
  }

  async function readConsent(active: Session, operation: AbortController) {
    const updated = await loadOrderConsent(active.token, operation.signal)
    if (!isCurrent(operation)) return
    if (!updated.granted || consent.value?.version !== updated.version) dropOrderResults()
    consent.value = updated
  }

  async function connect(rawToken: string) {
    const token = rawToken.trim()
    if (!token) return false
    const operation = start('connect')
    if (!operation) return false
    try {
      const opened = await openConversation(token, operation.signal)
      if (!isCurrent(operation)) return false
      exchanges.value = []
      draft.value = ''
      retry.value = null
      consent.value = null
      const active = { token, threadId: opened.thread_id }
      session.value = active
      try {
        await readConsent(active, operation)
      } catch (error) {
        if (isCurrent(operation)) notice.value = errorText(error, '暂时无法读取订单授权。')
      }
      return isCurrent(operation)
    } catch (error) {
      if (isCurrent(operation)) notice.value = errorText(error, '暂时无法连接，请稍后重试。')
      return false
    } finally {
      finish(operation)
    }
  }

  function disconnect() {
    controller?.abort()
    controller = null
    busy.value = null
    clearReplyWaitTimer()
    replyProgress.value = null
    session.value = null
    setProfileAvailability(false)
    consent.value = null
    exchanges.value = []
    retry.value = null
    draft.value = ''
    notice.value = ''
  }

  async function submit() {
    const text = preparedDraft.value
    if (!text) {
      notice.value = `请输入 1 至 ${messageLimit.value} 个字符。`
      return
    }
    const operation = start('message')
    if (!operation) return

    const savedRequest = retryAvailable.value ? retry.value : null
    const retrying = savedRequest !== null
    const pending = savedRequest ?? {
      text, requestId: crypto.randomUUID(), useProfile: profileRequested.value,
    }
    const active = session.value
    try {
      replyProgress.value = waitingReplyProgress(0, retrying)
      replyWaitTimer = setTimeout(() => {
        if (isCurrent(operation)) replyProgress.value = waitingReplyProgress(REPLY_WAIT_HINT_MS, retrying)
      }, REPLY_WAIT_HINT_MS)
      const onHeaders = () => {
        if (!isCurrent(operation)) return
        clearReplyWaitTimer()
        replyProgress.value = 'reading'
      }
      const onLookup = () => {
        if (isCurrent(operation)) replyProgress.value = 'lookup'
      }
      const reply = active
        ? conversationReply(await sendMessage(active.token, active.threadId, {
          message: text, request_id: pending.requestId, use_profile: pending.useProfile,
        }, operation.signal, onHeaders, onLookup), consent.value?.granted === true)
        : publicReply(await askPublic({ query: text, audience: 'general' }, operation.signal, onHeaders))
      if (!isCurrent(operation)) return
      if (reply.orderStatus === 'denied' && consent.value?.granted) {
        dropOrderResults()
        consent.value = null
      }
      exchanges.value = [...exchanges.value, { ...pending, reply }]
      retry.value = null
      useProfile.value = false
      draft.value = ''
    } catch (error) {
      if (!isCurrent(operation)) return
      retry.value = !(error instanceof ApiError) || error.status >= 500 ? pending : null
      notice.value = error instanceof DOMException && error.name === 'TimeoutError'
        ? '本轮请求等待超时，可以重试发送。'
        : errorText(error, '暂时无法取得回复，请稍后重试。')
    } finally {
      finish(operation)
    }
  }

  async function toggleConsent() {
    const active = session.value
    if (!active) return
    const operation = start('consent')
    if (!operation) return
    const previous = consent.value
    try {
      if (!previous) {
        await readConsent(active, operation)
        return
      }
      // Retire old order detail even if a withdrawal succeeds but its response is lost.
      dropOrderResults()
      consent.value = null
      const updated = await updateOrderConsent(active.token, {
        granted: !previous.granted, expected_version: previous.version,
      }, operation.signal)
      if (isCurrent(operation)) consent.value = updated
    } catch (error) {
      if (isCurrent(operation)) notice.value = errorText(error, '暂时无法确认授权，请刷新授权状态。')
    } finally {
      finish(operation)
    }
  }

  async function rateReply(requestId: string, rating: Rating) {
    const active = session.value
    const target = exchanges.value.find((entry) => entry.requestId === requestId)
    if (!active || !target?.reply.ratingAvailable) return
    const operation = start('rating')
    if (!operation) return
    updateFeedback(requestId, { ratingError: undefined })
    try {
      const saved = await saveTurnRating(active.token, active.threadId, requestId, { rating }, operation.signal)
      if (isCurrent(operation)) updateFeedback(requestId, { rating: saved.rating })
    } catch {
      if (isCurrent(operation)) updateFeedback(requestId, { ratingError: '评价暂未保存，请重试。' })
    } finally {
      finish(operation)
    }
  }

  function updateFeedback(requestId: string, update: Feedback) {
    exchanges.value = exchanges.value.map((entry) =>
      entry.requestId === requestId ? { ...entry, ...update } : entry,
    )
  }

  async function submitIssue(requestId: string, category: IssueCategory) {
    const active = session.value
    const target = exchanges.value.find((entry) => entry.requestId === requestId)
    if (!active || !target?.reply.ratingAvailable) return
    const operation = start('issue')
    if (!operation) return
    updateFeedback(requestId, { issueError: undefined })
    try {
      const saved = await saveTurnIssue(active.token, active.threadId, requestId, { category }, operation.signal)
      if (isCurrent(operation)) updateFeedback(requestId, { issue: saved.category })
    } catch {
      if (isCurrent(operation)) updateFeedback(requestId, { issueError: '反馈暂未保存，请重试。' })
    } finally {
      finish(operation)
    }
  }

  return {
    busy, connected, consent, draft, exchanges, notice, replyProgress, retryAvailable, messageLimit,
    preparedDraft, connect, disconnect, submit, toggleConsent, rateReply, submitIssue,
    profileAvailable, profileToken, useProfile, setProfileAvailability, handoffSession,
  }
}
