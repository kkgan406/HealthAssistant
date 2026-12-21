import type { components } from './api-schema'
import { citationPath } from './consultation'
import type { Citation } from './consultation'
import { MESSAGE_EVENT_MEDIA_TYPE, MessageEventError, readMessageEvents } from './messageEvents'

type Schemas = components['schemas']
type RequestOptions = {
  signal: AbortSignal
  token?: string
  method?: 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  body?: object
  onHeaders?: () => void
  accept?: string
}

const conversations = '/api/v1/conversations'
const orderConsent = '/api/v1/consents/order_personalization'
const profileConsent = '/api/v1/consents/long_term_profile'
const profile = '/api/v1/profile'

export class ApiError extends Error {
  constructor(readonly status: number) {
    super(`HTTP ${status}`)
  }
}

async function fetchResponse(path: string, options: RequestOptions): Promise<Response> {
  const headers = new Headers({ Accept: options.accept ?? 'application/json' })
  if (options.token) headers.set('Authorization', `Bearer ${options.token}`)
  if (options.body) headers.set('Content-Type', 'application/json')
  const response = await fetch(path, {
    method: options.method ?? 'GET',
    body: options.body ? JSON.stringify(options.body) : undefined,
    headers,
    signal: AbortSignal.any([options.signal, AbortSignal.timeout(15_000)]),
    cache: 'no-store',
    credentials: 'omit',
  })
  if (!response.ok) throw new ApiError(response.status)
  options.onHeaders?.()
  return response
}

export async function request<T>(path: string, options: RequestOptions): Promise<T> {
  const response = await fetchResponse(path, options)
  return response.json() as Promise<T>
}

export function openConversation(token: string, signal: AbortSignal) {
  return request<Schemas['ConversationResponse']>(conversations, { token, signal, method: 'POST' })
}

export function loadOrderConsent(token: string, signal: AbortSignal) {
  return request<Schemas['ConsentResponse']>(orderConsent, { token, signal })
}

export function updateOrderConsent(
  token: string, body: Schemas['ConsentUpdate'], signal: AbortSignal,
) {
  return request<Schemas['ConsentResponse']>(orderConsent, { token, method: 'PUT', body, signal })
}

export function loadProfileConsent(token: string, signal: AbortSignal) {
  return request<Schemas['ConsentResponse']>(profileConsent, { token, signal })
}

export function updateProfileConsent(token: string, body: Schemas['ConsentUpdate'], signal: AbortSignal) {
  return request<Schemas['ConsentResponse']>(profileConsent, { token, method: 'PUT', body, signal })
}

export function loadProfile(token: string, signal: AbortSignal) {
  return request<Schemas['ProfileResponse']>(profile, { token, signal })
}

export function updateProfile(token: string, body: Schemas['ProfileUpdate'], signal: AbortSignal) {
  return request<Schemas['ProfileResponse']>(profile, { token, method: 'PATCH', body, signal })
}

export function deleteProfile(token: string, version: number, signal: AbortSignal) {
  const query = new URLSearchParams({ expected_version: String(version) })
  return request<Schemas['ProfileDeletion']>(`${profile}?${query}`, { token, method: 'DELETE', signal })
}

export function askPublic(body: Schemas['KnowledgeSearchRequest'], signal: AbortSignal, onHeaders?: () => void) {
  return request<Schemas['GroundedAnswer']>('/api/v1/knowledge/answer', { method: 'POST', body, signal, onHeaders })
}

export async function sendMessage(
  token: string, threadId: string, body: Schemas['MessageRequest'], signal: AbortSignal, onHeaders?: () => void,
  onLookup?: () => void,
): Promise<Schemas['MessageResponse']> {
  const path = `${conversations}/${encodeURIComponent(threadId)}/messages`
  const options = { token, method: 'POST', body, signal, onHeaders } as const
  if (!onLookup || !body.request_id) return request<Schemas['MessageResponse']>(path, options)

  const response = await fetchResponse(path, {
    ...options, accept: `${MESSAGE_EVENT_MEDIA_TYPE}, application/json`,
  })
  if (response.headers.get('content-type')?.split(';', 1)[0] !== MESSAGE_EVENT_MEDIA_TYPE) {
    return response.json() as Promise<Schemas['MessageResponse']>
  }
  if (!response.body) throw new Error('Missing message stream')
  try {
    return await readMessageEvents(response.body, threadId, body.request_id, onLookup)
  } catch (error) {
    if (error instanceof MessageEventError) throw new ApiError(error.status)
    throw error
  }
}

export function saveTurnRating(
  token: string, threadId: string, requestId: string,
  body: Schemas['TurnRating'], signal: AbortSignal,
) {
  const path = `${conversations}/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(requestId)}/rating`
  return request<Schemas['TurnRating']>(path, { token, method: 'PUT', body, signal })
}

export function saveTurnIssue(
  token: string, threadId: string, requestId: string,
  body: Schemas['TurnIssue'], signal: AbortSignal,
) {
  const path = `${conversations}/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(requestId)}/issue`
  return request<Schemas['TurnIssue']>(path, { token, method: 'PUT', body, signal })
}

function handoffPath(threadId: string, requestId: string) {
  return `${conversations}/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(requestId)}/handoff`
}

export function loadHandoffPreview(token: string, threadId: string, requestId: string, signal: AbortSignal) {
  return request<Schemas['HandoffPreview']>(handoffPath(threadId, requestId), { token, signal })
}

export function sendHandoff(
  token: string, threadId: string, requestId: string, body: Schemas['HandoffConfirmation'], signal: AbortSignal,
) {
  return request<Schemas['HandoffReceipt']>(handoffPath(threadId, requestId), { token, method: 'POST', body, signal })
}

export async function loadCitation(citation: Citation, signal: AbortSignal) {
  const path = citationPath(citation.evidence_id, citation.audience)
  if (!path) throw new ApiError(404)
  const result = await request<Schemas['Evidence']>(path, { signal })
  if (result.evidence_id !== citation.evidence_id || result.audience !== citation.audience) {
    throw new ApiError(404)
  }
  return result
}
