import type { components } from './api-schema'

type Schemas = components['schemas']
type MessageResponse = Schemas['MessageResponse']
type GroundedAnswer = Schemas['GroundedAnswer']
type LookupResult = Schemas['LookupResult']

export type Citation = Pick<Schemas['EvidenceHit'], 'evidence_id' | 'title' | 'source' | 'version' | 'audience'>
export type Purchase = Schemas['PurchaseItem']
export type ReplyStatus = MessageResponse['status'] | GroundedAnswer['status']

export interface Reply {
  status: ReplyStatus
  message: string
  citations: Citation[]
  orders: Purchase[]
  compound?: boolean
  knowledgeStatus?: LookupResult['status']
  orderStatus?: LookupResult['status']
  ratingAvailable?: boolean
}

export const MESSAGE_LIMIT = 2000
export const PUBLIC_QUERY_LIMIT = 500
export const REPLY_WAIT_HINT_MS = 3000
export type ReplyProgress = 'waiting' | 'retrying' | 'slow' | 'reading' | 'lookup'
export const REPLY_PROGRESS_TEXT: Record<ReplyProgress, string> = {
  waiting: '正在等待回复…',
  retrying: '正在重试，等待回复…',
  slow: '仍在等待回复，请稍候。',
  reading: '正在读取回复…',
  lookup: '服务端正在查询资料…',
}
const audiences = new Set(['general', 'adult', 'child', 'pregnancy'])
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i

export function prepareMessage(text: string, limit = MESSAGE_LIMIT): string | null {
  const prepared = text.trim()
  return prepared && Array.from(prepared).length <= limit ? prepared : null
}

export function waitingReplyProgress(elapsedMs: number, retrying: boolean): ReplyProgress {
  if (elapsedMs >= REPLY_WAIT_HINT_MS) return 'slow'
  return retrying ? 'retrying' : 'waiting'
}

export function citationPath(id: string, audience: string): string | null {
  if (id.length !== 36 || !uuid.test(id) || !audiences.has(audience)) return null
  return `/api/v1/evidence/${id}?audience=${audience}`
}

function summarizeCitations(hits: Schemas['EvidenceHit'][] = []): Citation[] {
  return hits.map(({ evidence_id, title, source, version, audience }) => ({
    evidence_id, title, source, version, audience,
  }))
}

export function publicReply(value: GroundedAnswer): Reply {
  return {
    status: value.status,
    message: value.message || '当前资料不足以提供有来源的回答。',
    citations: summarizeCitations(value.evidence),
    orders: [],
  }
}

export function conversationReply(value: MessageResponse, ordersGranted: boolean): Reply {
  const lookup = value.lookup
  const branches = lookup?.kind === 'compound' ? lookup.branches.map(({ result }) => result)
    : lookup ? [lookup] : []
  const knowledge = branches.find(({ kind }) => kind === 'knowledge')
  const orders = branches.find(({ kind }) => kind === 'orders')
  return {
    status: value.status,
    message: value.message,
    citations: summarizeCitations(knowledge?.evidence),
    orders: ordersGranted ? orders?.orders ?? [] : [],
    compound: lookup?.kind === 'compound',
    knowledgeStatus: knowledge?.status,
    orderStatus: orders && (ordersGranted ? orders.status : 'denied'),
    ratingAvailable: value.rating_available === true,
  }
}

const knowledgeNotices: Partial<Record<LookupResult['status'], string>> = {
  insufficient_evidence: '知识查询未找到足以支持回答的资料。',
  unavailable: '知识查询暂不可用。',
  degraded: '部分知识资料不可用。',
  timeout: '知识查询超时。',
}

const orderNotices: Partial<Record<LookupResult['status'], string>> = {
  empty: '未查询到符合条件的本人订单。',
  unavailable: '订单查询暂不可用。',
  degraded: '部分订单查询结果不可用。',
  timeout: '订单查询超时。',
  needs_clarification: '请补充购买日期或商品名称。',
  unsupported: '订单分支仅支持查询本人的历史订单。',
}

export function branchNotices(reply: Reply): string[] {
  const notices: string[] = []
  if (reply.compound && reply.knowledgeStatus) {
    const notice = knowledgeNotices[reply.knowledgeStatus]
    if (notice) notices.push(notice)
  }
  if (reply.orderStatus === 'denied') {
    notices.push('当前授权不可用，购买记录已隐藏。')
  } else if (reply.compound && reply.orderStatus) {
    const notice = orderNotices[reply.orderStatus]
    if (notice) notices.push(notice)
  }
  return notices
}

export function removeOrders(reply: Reply): Reply {
  return reply.orderStatus === undefined ? reply : { ...reply, orders: [], orderStatus: 'denied' }
}
